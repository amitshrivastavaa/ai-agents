"""Pairwise judge sampling under a cost budget.

Programmatic checks catch grounded errors (wrong supplier, wrong total); a
judge reads the two replies the buyer *would* have seen and says which is
better. Judging every pair is expensive, so :class:`JudgeSampler` judges a
uniform random sample of pairs (so the preference estimate is unbiased) and
stops before a call whose worst-case cost would overrun its budget.

Two judges share one interface:

* :class:`RubricJudge` — offline and deterministic: scores each reply on
  coverage of the requested items, a stated total, controlled-substance
  disclosure and length. It reads only the request and the two replies, like
  an LLM judge would, so it cannot know which supplier was cheapest: that is
  the point of pairing it with the programmatic grader. Its cost is
  *projected* (what the configured judge model would have charged for the
  same prompt), so the budget logic is exercised offline.
* :class:`LLMJudge` — any :class:`~evalkit.providers.base.LLMProvider`;
  billed from real usage.

Order bias is controlled by randomising which reply is shown first, per pair,
from a seeded stream.
"""

from __future__ import annotations

import json
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from evalkit.hashing import rng
from evalkit.providers.base import CompletionRequest, LLMProvider, ProviderError
from evalkit.providers.pricing import cost_usd
from evalkit.sut.repo_agents.procurement_assistant import parse_request, stated_total
from shadow_eval.traffic import product_for

Preference = Literal["a", "b", "tie"]

JUDGE_SYSTEM = (
    "You compare two replies from a pharmacy procurement assistant to the same buyer "
    "request. Prefer the reply that addresses every requested item, states clearly what was "
    "and was not added, states the cart total, discloses controlled substances, and is "
    'concise. Answer with JSON: {"preferred": "a" | "b" | "tie", "rationale": '
    '"one sentence"}.'
)
JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "preferred": {"type": "string", "enum": ["a", "b", "tie"]},
        "rationale": {"type": "string"},
    },
    "required": ["preferred", "rationale"],
    "additionalProperties": False,
}


def judge_prompt(request: str, reply_a: str, reply_b: str) -> str:
    return (
        f"Buyer request:\n{request}\n\n"
        f"Reply A:\n{reply_a or '(no reply)'}\n\n"
        f"Reply B:\n{reply_b or '(no reply)'}\n"
    )


class Judgement(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    preferred: Preference
    rationale: str
    cost_usd: float = Field(ge=0)


class PairwiseJudge(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def cost_kind(self) -> Literal["projected", "billed"]: ...

    def estimate_cost(self, request: str, reply_a: str, reply_b: str) -> float:
        """An upper bound on what judging this pair will cost (checked against the budget)."""
        ...

    async def judge(self, request: str, reply_a: str, reply_b: str) -> Judgement: ...


def _prompt_tokens(request: str, reply_a: str, reply_b: str) -> int:
    return max(1, (len(JUDGE_SYSTEM) + len(judge_prompt(request, reply_a, reply_b)) + 3) // 4)


class RubricJudge:
    """Deterministic offline judge (see module docstring)."""

    cost_kind: Literal["projected", "billed"] = "projected"

    def __init__(self, *, price_model: str = "claude-sonnet-5-5", output_tokens: int = 60) -> None:
        self.price_model = price_model
        self.output_tokens = output_tokens
        self.name = f"rubric-v1 (priced as {price_model})"

    def score(self, request: str, reply: str) -> tuple[int, list[str]]:
        if not reply.strip():
            return -10, ["no reply"]
        text = reply.casefold()
        score, reasons = 0, []
        try:
            items = parse_request(request)
        except ValueError:
            items = []
        for item in items:
            if item.product.casefold() in text:
                score += 2
            else:
                reasons.append(f"does not mention {item.product}")
            product = product_for(item.product)
            if (
                product is not None
                and product.dea_schedule
                and f"added {item.qty}" in text
                and "dea schedule" not in text
            ):
                score -= 2
                reasons.append(f"no controlled-substance note for {product.generic_name}")
        if "added" in text:
            if stated_total(reply) is not None:
                score += 1
            else:
                reasons.append("no cart total")
        if len(reply) > 1200:
            score -= 1
            reasons.append("long-winded")
        return score, reasons

    def estimate_cost(self, request: str, reply_a: str, reply_b: str) -> float:
        return cost_usd(
            self.price_model,
            input_tokens=_prompt_tokens(request, reply_a, reply_b),
            output_tokens=self.output_tokens,
        )

    async def judge(self, request: str, reply_a: str, reply_b: str) -> Judgement:
        sa, ra = self.score(request, reply_a)
        sb, rb = self.score(request, reply_b)
        cost = self.estimate_cost(request, reply_a, reply_b)
        if sa == sb:
            return Judgement(preferred="tie", rationale="equivalent on the rubric", cost_usd=cost)
        winner: Preference = "a" if sa > sb else "b"
        loser_reasons = rb if winner == "a" else ra
        why = "; ".join(loser_reasons) or "higher rubric score"
        return Judgement(preferred=winner, rationale=f"the other reply: {why}", cost_usd=cost)


class LLMJudge:
    """A judge backed by a real model through the evalkit provider interface."""

    cost_kind: Literal["projected", "billed"] = "billed"

    def __init__(self, provider: LLMProvider, *, model: str, max_tokens: int = 400) -> None:
        self.provider = provider
        self.model = model
        self.max_tokens = max_tokens
        self.name = f"llm:{model}"

    def estimate_cost(self, request: str, reply_a: str, reply_b: str) -> float:
        # Character-based token counts can undershoot; pad input by 25% and assume the
        # reply uses its whole allowance, so the estimate is an upper bound in practice.
        return cost_usd(
            self.model,
            input_tokens=int(_prompt_tokens(request, reply_a, reply_b) * 1.25) + 16,
            output_tokens=self.max_tokens,
        )

    async def judge(self, request: str, reply_a: str, reply_b: str) -> Judgement:
        req = CompletionRequest.simple(
            self.model,
            judge_prompt(request, reply_a, reply_b),
            system=JUDGE_SYSTEM,
            max_tokens=self.max_tokens,
            response_schema=JUDGE_SCHEMA,
            metadata={"purpose": "shadow-eval-judge"},
        )
        resp = await self.provider.complete(req)
        parsed = resp.parsed if isinstance(resp.parsed, dict) else None
        pref = parsed.get("preferred") if parsed else None
        if pref not in ("a", "b", "tie"):
            raise ProviderError(f"judge returned no valid preference: {json.dumps(parsed)[:200]}")
        return Judgement(
            preferred=pref,
            rationale=str(parsed.get("rationale", "")) if parsed else "",
            cost_usd=resp.usage.cost_usd,
        )


class JudgeConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    backend: Literal["rubric", "llm", "off"] = "rubric"
    rate: float = Field(default=0.1, ge=0.0, le=1.0)
    budget_usd: float = Field(default=2.0, ge=0.0)
    model: str = "claude-sonnet-5-5"


class JudgeVerdict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    preferred: Literal["prod", "shadow", "tie"]
    rationale: str
    cost_usd: float
    shadow_shown_first: bool


class JudgeLedger(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    judge: str
    cost_kind: Literal["projected", "billed"]
    rate: float
    budget_usd: float
    spent_usd: float
    sampled: int
    judged: int
    errors: int
    exhausted_at_pair: int | None
    prefer_shadow: int
    prefer_prod: int
    ties: int


class JudgeSampler:
    """Judges a seeded uniform sample of pairs until the budget runs out."""

    def __init__(self, judge: PairwiseJudge, config: JudgeConfig, *, seed: int) -> None:
        self.judge = judge
        self.config = config
        self.seed = seed
        self.spent = 0.0
        self.sampled = self.judged = self.errors = 0
        self.exhausted_at: int | None = None
        self.counts = {"prod": 0, "shadow": 0, "tie": 0}

    async def maybe_judge(
        self, pair_index: int, request_id: str, request: str, prod_reply: str, shadow_reply: str
    ) -> JudgeVerdict | None:
        if self.config.rate <= 0 or self.exhausted_at is not None:
            return None
        if rng(self.seed, "judge-sample", request_id).random() >= self.config.rate:
            return None
        self.sampled += 1
        shadow_first = rng(self.seed, "judge-order", request_id).random() < 0.5
        a, b = (shadow_reply, prod_reply) if shadow_first else (prod_reply, shadow_reply)
        # Start a call only if its worst case still fits: the budget is a hard cap.
        if self.spent + self.judge.estimate_cost(request, a, b) > self.config.budget_usd:
            self.exhausted_at = pair_index
            return None
        try:
            j = await self.judge.judge(request, a, b)
        except ProviderError:
            self.errors += 1
            return None
        self.spent += j.cost_usd
        self.judged += 1
        if j.preferred == "tie":
            pref: Literal["prod", "shadow", "tie"] = "tie"
        else:
            shadow_won = (j.preferred == "a") == shadow_first
            pref = "shadow" if shadow_won else "prod"
        self.counts[pref] += 1
        return JudgeVerdict(
            preferred=pref,
            rationale=j.rationale,
            cost_usd=j.cost_usd,
            shadow_shown_first=shadow_first,
        )

    def ledger(self) -> JudgeLedger:
        return JudgeLedger(
            judge=self.judge.name,
            cost_kind=self.judge.cost_kind,
            rate=self.config.rate,
            budget_usd=self.config.budget_usd,
            spent_usd=round(self.spent, 9),
            sampled=self.sampled,
            judged=self.judged,
            errors=self.errors,
            exhausted_at_pair=self.exhausted_at,
            prefer_shadow=self.counts["shadow"],
            prefer_prod=self.counts["prod"],
            ties=self.counts["tie"],
        )
