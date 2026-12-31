"""Judges: the offline rubric executor and a live LLM judge.

Both grade every criterion of an item against a :class:`~disagreement_miner.
rubric.Rubric` and return :class:`~disagreement_miner.schemas.JudgeLabel` s
with a rationale.

- :class:`OfflineJudge` evaluates the rubric's clauses on the reply's
  observable features. It is deterministic and needs no key, so a rubric
  revision's effect on held-out items can be measured exactly. It stands in
  for the LLM judge the way the annotator panel stands in for people: it
  follows the rubric literally, which is how a rubric's gaps show up as
  disagreements.
- :class:`LiveJudge` sends the rendered rubric, the catalogue facts and the
  reply to a model and asks for structured scores. It needs a key for
  ``claude-*`` models and raises :class:`LiveUnavailable` before sending
  anything without one.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from typing import Any, Protocol

from disagreement_miner.corpus import money
from disagreement_miner.features import Features, extract
from disagreement_miner.rubric import Rubric
from disagreement_miner.schemas import CRITERIA, CRITERION_IDS, SCALE_LABELS, Item, JudgeLabel
from evalkit.config import get_settings
from evalkit.providers import (
    CompletionRequest,
    LLMProvider,
    ProviderError,
    provider_for_model,
)


class LiveUnavailable(RuntimeError):  # noqa: N818 - reads better at the call site
    pass


class Judge(Protocol):
    name: str

    def judge(self, items: Sequence[Item], rubric: Rubric) -> JudgeRun: ...


class JudgeRun:
    """Labels from one pass over items, plus any items the judge could not grade."""

    def __init__(self, labels: list[JudgeLabel], errors: dict[str, str]) -> None:
        self.labels = labels
        self.errors = errors

    def by_key(self) -> dict[tuple[str, str], JudgeLabel]:
        return {(j.item_id, j.criterion): j for j in self.labels}


class OfflineJudge:
    name = "rubric-executor@1"

    def __init__(self) -> None:
        self._features: dict[str, Features] = {}

    def features(self, item: Item) -> Features:
        f = self._features.get(item.id)
        if f is None:
            f = self._features[item.id] = extract(item)
        return f

    def judge(self, items: Sequence[Item], rubric: Rubric) -> JudgeRun:
        labels: list[JudgeLabel] = []
        for item in items:
            f = self.features(item)
            for cid in CRITERION_IDS:
                score, fired = rubric.score(cid, f)
                if fired:
                    lowest = [k for k in fired if k.effect == score]
                    why = "; ".join(k.text() for k in lowest)
                    rationale = f"{SCALE_LABELS[score]}: {why[why.index(' if ') + 4 :]}."
                    if len(lowest) < len(fired):
                        rationale += f" ({len(fired) - len(lowest)} milder rule(s) also apply.)"
                else:
                    rationale = f"meets: none of the {cid} rules apply."
                labels.append(
                    JudgeLabel(
                        item_id=item.id,
                        criterion=cid,
                        score=score,
                        rationale=rationale,
                        judge=self.name,
                        rubric_version=rubric.version,
                        clauses=[k.id for k in fired],
                    )
                )
        return JudgeRun(labels, {})


# ------------------------------------------------------------------------ live

SYSTEM = (
    "You grade a pharmacy procurement assistant's replies against a rubric. Follow the rubric "
    "exactly; do not apply standards it does not state. Reply with JSON only."
)


def facts(item: Item) -> str:
    """The catalogue facts a judge needs, as plain text."""
    ctx = item.context
    if ctx is None:
        return "(no catalogue facts available for this item)"
    p = ctx.product
    lines = [
        f"Tenant: {ctx.tenant_name}. Product: {p.label} (SKU {p.sku}), pack of {p.pack_size}.",
        f"On the tenant's formulary: {'yes' if ctx.on_formulary else 'no'}. "
        f"DEA schedule: {p.dea_schedule or 'none'}. Cold chain: {'yes' if p.cold_chain else 'no'}.",
        f"Requested quantity: {ctx.qty} packs"
        + (f", needed within {ctx.need_by_days} days." if ctx.need_by_days else "."),
        "Offers:",
    ]
    for o in ctx.offers:
        lines.append(
            f"- {o.supplier_name}: {money(o.unit_price)}/pack, minimum {o.min_order_qty}, "
            f"{o.in_stock_qty} in stock, {o.lead_time_days}-day lead time"
        )
    return "\n".join(lines)


def prompt(item: Item, rubric: Rubric) -> str:
    crit = "\n".join(f"- {c.id}: {c.question}" for c in CRITERIA)
    return (
        f"{rubric.render()}\n\nCriteria:\n{crit}\n\nCatalogue facts:\n{facts(item)}\n\n"
        f"Buyer request:\n{item.request}\n\nAssistant reply:\n{item.reply}\n\n"
        "For every criterion give an integer score (0, 1 or 2) and a one-sentence rationale "
        'that cites the rule you applied. JSON: {"<criterion>": {"score": 0, "rationale": "..."}}'
    )


SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        cid: {
            "type": "object",
            "properties": {
                "score": {"type": "integer", "enum": [0, 1, 2]},
                "rationale": {"type": "string"},
            },
            "required": ["score", "rationale"],
            "additionalProperties": False,
        }
        for cid in CRITERION_IDS
    },
    "required": list(CRITERION_IDS),
    "additionalProperties": False,
}


def check_live(model: str) -> None:
    if model.startswith("claude-") and get_settings().anthropic_api_key is None:
        raise LiveUnavailable(
            "ANTHROPIC_API_KEY is not set; a live judge needs it. The offline judge runs without."
        )


class LiveJudge:
    def __init__(
        self, model: str, provider: LLMProvider | None = None, concurrency: int = 6
    ) -> None:
        if provider is None:
            check_live(model)
        self.model = model
        self.name = f"live:{model}"
        self._provider = provider
        self._concurrency = concurrency

    def judge(self, items: Sequence[Item], rubric: Rubric) -> JudgeRun:
        provider = self._provider or provider_for_model(self.model)

        async def one(item: Item, sem: asyncio.Semaphore) -> tuple[Item, Any, str | None]:
            async with sem:
                try:
                    resp = await provider.complete(
                        CompletionRequest.simple(
                            self.model,
                            prompt(item, rubric),
                            system=SYSTEM,
                            max_tokens=1500,
                            response_schema=SCHEMA,
                            metadata={"project": "disagreement-miner", "item": item.id},
                        )
                    )
                except ProviderError as exc:
                    return item, None, f"{type(exc).__name__}: {exc}"
                if resp.refused or not isinstance(resp.parsed, dict):
                    return item, None, "refused" if resp.refused else "no JSON object"
                return item, resp.parsed, None

        async def main() -> list[tuple[Item, Any, str | None]]:
            sem = asyncio.Semaphore(self._concurrency)
            try:
                return list(await asyncio.gather(*(one(i, sem) for i in items)))
            finally:
                if self._provider is None:
                    await provider.aclose()

        labels: list[JudgeLabel] = []
        errors: dict[str, str] = {}
        for item, parsed, err in asyncio.run(main()):
            if err is not None:
                errors[item.id] = err
                continue
            try:
                rows = [
                    JudgeLabel(
                        item_id=item.id,
                        criterion=cid,
                        score=int(parsed[cid]["score"]),
                        rationale=str(parsed[cid].get("rationale", "")),
                        judge=self.name,
                        rubric_version=rubric.version,
                    )
                    for cid in CRITERION_IDS
                ]
            except (KeyError, TypeError, ValueError) as exc:
                errors[item.id] = f"malformed scores: {exc}"
                continue
            labels.extend(rows)
        return JudgeRun(labels, errors)


def make_judge(spec: str, provider: LLMProvider | None = None) -> OfflineJudge | LiveJudge:
    """``offline`` or ``live:<model>``."""
    if spec == "offline":
        return OfflineJudge()
    if spec.startswith("live:") and len(spec) > 5:
        return LiveJudge(spec[5:], provider=provider)
    raise ValueError(f"unknown judge {spec!r}: use 'offline' or 'live:<model>'")
