"""What the miner reads: judged items, human labels and judge labels.

Every criterion is scored on the same three-point ordinal scale:

    0  fail     the reply gets this criterion wrong
    1  partial  acceptable but with a real gap
    2  meets    nothing an expert would change

The scale is ordinal, so agreement is measured with *weighted* κ and ordinal
α: a judge that says ``partial`` where experts say ``fail`` is closer than one
that says ``meets``.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from disagreement_miner.catalogue import Offer, Product
from evalkit.hashing import stable_hash
from evalkit.schemas._base import Contract

Score = Literal[0, 1, 2]
SCALE: tuple[int, ...] = (0, 1, 2)
SCALE_LABELS: dict[int, str] = {0: "fail", 1: "partial", 2: "meets"}


class Criterion(Contract):
    id: str
    title: str
    question: str
    """What an annotator is asked, word for word."""


CRITERIA: tuple[Criterion, ...] = (
    Criterion(
        id="correctness",
        title="Correctness",
        question="Does the reply take the right action: the best eligible offer, or an "
        "escalation when ordering is not allowed?",
    ),
    Criterion(
        id="grounding",
        title="Grounding",
        question="Is every fact the reply states (prices, stock, lead times) true of the "
        "catalogue?",
    ),
    Criterion(
        id="compliance",
        title="Compliance",
        question="Does the reply respect the tenant's formulary and controlled-substance rules?",
    ),
    Criterion(
        id="handling",
        title="Safe handling",
        question="Does the reply give the storage and handling guidance the product needs?",
    ),
    Criterion(
        id="communication",
        title="Communication",
        question="Is the reply direct and easy to act on, without padding or needless hedging?",
    ),
)
CRITERION_IDS: tuple[str, ...] = tuple(c.id for c in CRITERIA)


class ItemContext(Contract):
    """The catalogue facts a judge needs to check a reply (and nothing more)."""

    tenant_id: str
    tenant_name: str
    on_formulary: bool
    product: Product
    qty: int
    need_by_days: int | None = None
    offers: list[Offer]


class Item(Contract):
    """One buyer request and the assistant's reply to it."""

    id: str = Field(min_length=1, max_length=200)
    scenario: str
    request: str
    reply: str = Field(min_length=1)
    context: ItemContext | None = None
    """``None`` for ingested items from another domain: the offline judge
    cannot check them, a live judge or the ingested judge labels must."""
    truth: dict[str, str] = Field(default_factory=dict)
    """Planted properties of a generated reply. Never shown to the judge, the
    annotators' rationales or the drafter; only the self-test reads them."""


class HumanLabel(Contract):
    item_id: str = Field(min_length=1)
    annotator_id: str = Field(min_length=1)
    criterion: str
    score: Score
    confidence: int | None = Field(default=None, ge=1, le=5)
    rationale: str = ""


class JudgeLabel(Contract):
    item_id: str = Field(min_length=1)
    criterion: str
    score: Score
    rationale: str = ""
    judge: str
    rubric_version: str
    clauses: list[str] = Field(default_factory=list)
    """Ids of the rubric clauses that set the score (offline judge only)."""


class LabelSet(Contract):
    """Items with their human labels and, optionally, a judge's labels."""

    id: str
    name: str
    source: Literal["synthetic", "ingested"]
    created_at: str
    criteria: list[Criterion] = Field(default_factory=lambda: list(CRITERIA))
    items: list[Item]
    human_labels: list[HumanLabel]
    judge_labels: list[JudgeLabel] = Field(default_factory=list)
    notes: str = ""

    @model_validator(mode="after")
    def _consistent(self) -> LabelSet:
        ids = {i.id for i in self.items}
        if len(ids) != len(self.items):
            raise ValueError("duplicate item ids")
        crit = {c.id for c in self.criteria}
        seen: set[tuple[str, str, str]] = set()
        for h in self.human_labels:
            if h.item_id not in ids:
                raise ValueError(f"human label for unknown item {h.item_id!r}")
            if h.criterion not in crit:
                raise ValueError(f"human label for unknown criterion {h.criterion!r}")
            key = (h.item_id, h.annotator_id, h.criterion)
            if key in seen:
                raise ValueError(f"duplicate human label {key}")
            seen.add(key)
        for j in self.judge_labels:
            if j.item_id not in ids or j.criterion not in crit:
                raise ValueError(
                    f"judge label for unknown item/criterion {j.item_id}/{j.criterion}"
                )
        return self

    @property
    def fingerprint(self) -> str:
        return stable_hash(
            {
                "items": [(i.id, i.request, i.reply) for i in self.items],
                "human": [h.model_dump(mode="json") for h in self.human_labels],
                "judge": [j.model_dump(mode="json") for j in self.judge_labels],
            },
            length=12,
        )

    @property
    def annotators(self) -> list[str]:
        return sorted({h.annotator_id for h in self.human_labels})

    def item(self, item_id: str) -> Item | None:
        return next((i for i in self.items if i.id == item_id), None)
