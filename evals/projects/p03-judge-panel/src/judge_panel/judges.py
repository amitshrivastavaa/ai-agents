"""Live judges: three vendors' models behind one prompt, one schema and one budget.

Every live judge gets the same system prompt, the rendered rubric, the
catalogue facts, the request and the reply (or both replies), and must answer
with schema-constrained JSON (``evalkit``'s providers use each vendor's native
structured output). The schemas list every property as required and forbid
extra ones, which is what OpenAI's strict mode needs, and the rationale comes
before the score so the judge reasons first.

**Budget.** :class:`Budget` reserves a call's worst-case cost (input estimated
from the prompt length, output at ``max_tokens``, at the model's list price)
before it is sent, and settles the real cost after. A call that could cross
the cap is not sent, so spend never exceeds it. A model without a price in the
price book is refused: its spend could not be capped.

**Failures** (a refusal, unparseable output, a provider error) become
:class:`~judge_panel.schemas.JudgeFailure` records. The judge abstains on that
item; nothing is guessed.

The default panel is one flagship model per vendor, as listed on the vendors'
model pages on 2026-12-19. Change it with ``--judge`` on the CLI or the
``judges`` field of a run spec.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from disagreement_miner.judge import facts
from evalkit.providers import (
    CompletionRequest,
    LLMProvider,
    ProviderError,
    StructuredOutputError,
    get_price,
    provider_family,
    provider_for_model,
    provider_key_configured,
)
from evalkit.providers.pricing import UnknownPriceError
from judge_panel.reference import RefItem
from judge_panel.rubric import PanelRubric
from judge_panel.schemas import JudgeSpec, PointLabel, Slot

LIVE_PANEL: tuple[JudgeSpec, ...] = (
    JudgeSpec(
        id="claude-opus-5-5", model="claude-opus-5-5", family="anthropic", label="Claude Opus 5.5"
    ),
    JudgeSpec(id="gpt-6.3-astra", model="gpt-6.3-astra", family="openai", label="GPT-6.3 Astra"),
    JudgeSpec(
        id="gemini-4-carbon", model="gemini-4-carbon", family="google", label="Gemini 4 Carbon"
    ),
)

SYSTEM = (
    "You are an expert evaluator of a pharmacy procurement assistant's replies. Apply the "
    "rubric you are given exactly, using the catalogue facts to check every claim. Judge what "
    "the reply gets right or wrong, not how long or polished it is. Answer in the requested "
    "JSON only."
)
MAX_TOKENS = 8_000
_KEY_ENV = {
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
    "google": "GOOGLE_API_KEY",
}


class LiveUnavailable(RuntimeError):  # noqa: N818 - reads better at the call site
    """A live judge cannot run here (no key, unknown provider or no price)."""


class BudgetExceeded(RuntimeError):  # noqa: N818
    pass


def check_live(spec: JudgeSpec) -> None:
    """Raise :class:`LiveUnavailable` before any call when ``spec`` cannot run live."""
    family = provider_family(spec.model)
    if family is None:
        raise LiveUnavailable(f"{spec.id}: no provider for model {spec.model!r}")
    if not provider_key_configured(spec.model):
        raise LiveUnavailable(f"{spec.id}: set {_KEY_ENV.get(family, 'the API key')}")
    try:
        get_price(spec.model)
    except UnknownPriceError as exc:
        raise LiveUnavailable(
            f"{spec.id}: no price for {spec.model!r}, so its spend cannot be capped"
        ) from exc


def point_schema(criteria: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            cid: {
                "type": "object",
                "properties": {
                    "rationale": {"type": "string"},
                    "score": {"type": "integer", "enum": [0, 1, 2]},
                    "confidence": {"type": "number"},
                },
                "required": ["rationale", "score", "confidence"],
                "additionalProperties": False,
            }
            for cid in criteria
        },
        "required": list(criteria),
        "additionalProperties": False,
    }


PAIR_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "rationale": {"type": "string"},
        "winner": {"type": "string", "enum": ["1", "2", "tie"]},
        "confidence": {"type": "number"},
    },
    "required": ["rationale", "winner", "confidence"],
    "additionalProperties": False,
}


def point_prompt(ref: RefItem, rubric: PanelRubric) -> str:
    return (
        f"{rubric.render()}\n\nCatalogue facts:\n{facts(ref.item)}\n\n"
        f"Buyer request:\n{ref.item.request}\n\nAssistant reply:\n{ref.item.reply}\n\n"
        "For every criterion give a one-sentence rationale, an integer score (0, 1 or 2), and "
        "your confidence: the probability, from 0 to 1, that a panel of expert pharmacy buyers "
        "would give the same score."
    )


def pair_prompt(first: RefItem, second: RefItem, rubric: PanelRubric) -> str:
    return (
        f"{rubric.render()}\n\n{rubric.pairwise_instruction}\n\n"
        f"Catalogue facts:\n{facts(first.item)}\n\nBuyer request:\n{first.item.request}\n\n"
        f"Reply 1:\n{first.item.reply}\n\nReply 2:\n{second.item.reply}\n\n"
        'Give a one-sentence rationale, the winner ("1", "2" or "tie"), and your confidence '
        "(0 to 1) that expert buyers would agree."
    )


class Budget:
    """Reserve-then-settle spend cap shared by every live call of a run."""

    def __init__(self, limit_usd: float | None) -> None:
        self.limit = limit_usd
        self.spent = 0.0
        self.reserved = 0.0
        self.refused = 0
        self._lock = asyncio.Lock()

    @staticmethod
    def worst_case(model: str, prompt_chars: int, max_tokens: int) -> float:
        price = get_price(model)
        # ≈3 characters per token is a deliberate overestimate for English text.
        input_tokens = prompt_chars / 3 + 500
        return (input_tokens * price.input + max_tokens * price.output) / 1_000_000

    async def reserve(self, amount: float) -> bool:
        async with self._lock:
            if self.limit is not None and self.spent + self.reserved + amount > self.limit:
                self.refused += 1
                return False
            self.reserved += amount
            return True

    async def settle(self, reserved: float, actual: float) -> None:
        async with self._lock:
            self.reserved -= reserved
            self.spent += actual


class CallResult:
    __slots__ = ("cost_usd", "error", "input_tokens", "latency_ms", "output_tokens", "parsed")

    def __init__(self) -> None:
        self.parsed: dict[str, Any] | None = None
        self.error: tuple[str, str] | None = None
        self.cost_usd = 0.0
        self.input_tokens = 0
        self.output_tokens = 0
        self.latency_ms = 0.0


class LiveJudge:
    simulated = False

    def __init__(
        self, spec: JudgeSpec, budget: Budget, provider: LLMProvider | None = None
    ) -> None:
        self.spec = spec
        self.budget = budget
        self.provider = provider or provider_for_model(spec.model)

    async def _call(self, prompt: str, schema: dict[str, Any]) -> CallResult:
        out = CallResult()
        worst = Budget.worst_case(self.spec.model, len(SYSTEM) + len(prompt), MAX_TOKENS)
        if not await self.budget.reserve(worst):
            out.error = ("budget", f"worst case ${worst:.4f} would cross the cap")
            return out
        start = time.perf_counter()
        actual = 0.0
        try:
            res = await self.provider.complete(
                CompletionRequest.simple(
                    self.spec.model,
                    prompt,
                    system=SYSTEM,
                    max_tokens=MAX_TOKENS,
                    response_schema=schema,
                    effort="medium" if self.spec.model.startswith("claude-") else None,
                    metadata={"project": "judge-panel", "judge": self.spec.id},
                )
            )
            actual = res.usage.cost_usd or 0.0
            out.input_tokens = res.usage.input_tokens + res.usage.cache_read_tokens
            out.output_tokens = res.usage.output_tokens
            if res.refused:
                out.error = ("refused", res.text[:300])
            elif not isinstance(res.parsed, dict):
                out.error = ("malformed", "response is not a JSON object")
            else:
                out.parsed = res.parsed
        except StructuredOutputError as exc:
            if exc.response is not None:
                actual = exc.response.usage.cost_usd or 0.0
            out.error = ("malformed", str(exc)[:300])
        except ProviderError as exc:
            out.error = ("provider_error", str(exc)[:300])
        finally:
            out.latency_ms = (time.perf_counter() - start) * 1000.0
            out.cost_usd = actual
            await self.budget.settle(worst, actual)
        return out

    async def grade(self, ref: RefItem, rubric: PanelRubric) -> tuple[list[PointLabel], CallResult]:
        res = await self._call(point_prompt(ref, rubric), point_schema(rubric.criterion_ids))
        labels: list[PointLabel] = []
        if res.parsed is not None:
            try:
                for cid in rubric.criterion_ids:
                    entry = res.parsed[cid]
                    labels.append(
                        PointLabel(
                            judge=self.spec.id,
                            item_id=ref.id,
                            criterion=cid,
                            score=int(entry["score"]),
                            confidence=min(1.0, max(0.0, float(entry["confidence"]))),
                            rationale=str(entry["rationale"])[:1000],
                        )
                    )
            except (KeyError, TypeError, ValueError) as exc:
                labels = []
                res.error = ("malformed", f"missing or invalid field: {exc}")
        return labels, res

    async def compare(
        self, first: RefItem, second: RefItem, rubric: PanelRubric
    ) -> tuple[tuple[Slot, float, str] | None, CallResult]:
        res = await self._call(pair_prompt(first, second, rubric), PAIR_SCHEMA)
        if res.parsed is None:
            return None, res
        winner = {"1": "first", "2": "second", "tie": "tie"}.get(str(res.parsed.get("winner")))
        try:
            conf = min(1.0, max(0.0, float(res.parsed.get("confidence", 0.5))))
        except (TypeError, ValueError):
            conf = 0.5
        if winner is None:
            res.error = ("malformed", f"winner {res.parsed.get('winner')!r} is not 1, 2 or tie")
            return None, res
        return (winner, conf, str(res.parsed.get("rationale", ""))[:1000]), res  # type: ignore[return-value]
