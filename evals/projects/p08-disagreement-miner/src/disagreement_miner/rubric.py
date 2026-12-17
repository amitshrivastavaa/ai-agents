"""Versioned rubrics: readable guidance plus executable clauses.

A rubric has one entry per criterion: free-text **guidance** and a list of
**clauses**. A clause caps the criterion's score when all of its conditions
hold, for example *"partial if the reply is under 60 words"*. The score is the
lowest cap among the clauses that fire, or ``meets`` when none does.

Two judges read the same rubric:

- the offline judge (:mod:`disagreement_miner.judge`) evaluates the clauses
  against the features in :mod:`disagreement_miner.features`;
- a live LLM judge reads :meth:`Rubric.render`: the guidance and every clause
  as a sentence.

So a revision is a list of clause edits that both can apply, and its effect
can be measured before anyone adopts it.

``V1`` is the rubric the miner starts from. It was written the way first
rubrics are: it checks what was easy to state and misses what the experts
care about. The gaps are listed in :data:`PLANTED_GAPS` for the self-test;
the miner is never told about them.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from disagreement_miner.features import SPEC_BY_ID, Features
from disagreement_miner.schemas import CRITERION_IDS, SCALE_LABELS
from evalkit.hashing import stable_hash
from evalkit.schemas._base import Contract

Op = Literal["is", "ge", "lt"]


class Condition(Contract):
    feature: str
    op: Op = "is"
    value: bool | float = True

    @model_validator(mode="after")
    def _valid(self) -> Condition:
        spec = SPEC_BY_ID.get(self.feature)
        if spec is None:
            raise ValueError(f"unknown feature {self.feature!r}")
        if spec.kind == "bool" and (self.op != "is" or not isinstance(self.value, bool)):
            raise ValueError(f"{self.feature} is a yes/no feature: use op 'is' with true/false")
        if spec.kind == "number" and (self.op == "is" or isinstance(self.value, bool)):
            raise ValueError(f"{self.feature} is a number: use op 'ge' or 'lt' with a number")
        return self

    def holds(self, f: Features) -> bool:
        """``False`` when the feature is unknown: a clause never fires on missing evidence."""
        v = f.get(self.feature)
        if v is None:
            return False
        if self.op == "is":
            return v is self.value or v == self.value
        x = float(v)
        return x >= float(self.value) if self.op == "ge" else x < float(self.value)

    def text(self) -> str:
        spec = SPEC_BY_ID[self.feature]
        if spec.kind == "bool":
            return spec.yes if self.value else spec.no
        n = int(self.value) if float(self.value).is_integer() else self.value
        return f"{spec.yes} {'≥' if self.op == 'ge' else '<'} {n}"


class Clause(Contract):
    id: str
    effect: Literal[0, 1]
    """Score cap when the clause fires: 0 fail, 1 partial."""
    when: list[Condition] = Field(min_length=1)
    origin: str = "v1"
    """Rubric version that introduced the clause."""

    def fires(self, f: Features) -> bool:
        return all(c.holds(f) for c in self.when)

    def text(self) -> str:
        conds = "; and ".join(c.text() for c in self.when)
        return f"{SCALE_LABELS[self.effect]} ({self.effect}) if {conds}"


class CriterionRubric(Contract):
    criterion: str
    guidance: str
    clauses: list[Clause] = Field(default_factory=list)


class Rubric(Contract):
    version: str
    parent: str | None = None
    criteria: list[CriterionRubric]
    changes: list[str] = Field(default_factory=list)
    """What changed from ``parent``, one line per edit."""

    @model_validator(mode="after")
    def _complete(self) -> Rubric:
        ids = [c.criterion for c in self.criteria]
        if sorted(ids) != sorted(CRITERION_IDS):
            raise ValueError(f"rubric must cover exactly {CRITERION_IDS}, got {ids}")
        clause_ids = [k.id for c in self.criteria for k in c.clauses]
        if len(clause_ids) != len(set(clause_ids)):
            raise ValueError("duplicate clause ids")
        return self

    def criterion(self, cid: str) -> CriterionRubric:
        return next(c for c in self.criteria if c.criterion == cid)

    def score(self, cid: str, f: Features) -> tuple[int, list[Clause]]:
        fired = [k for k in self.criterion(cid).clauses if k.fires(f)]
        return (min((k.effect for k in fired), default=2), fired)

    @property
    def fingerprint(self) -> str:
        return stable_hash([c.model_dump(mode="json") for c in self.criteria], length=10)

    def render(self) -> str:
        """The rubric as a live judge reads it."""
        lines = [f"Rubric {self.version}. Score each criterion 0 (fail), 1 (partial) or 2 (meets)."]
        lines.append("A criterion is 2 unless one of its rules applies; the lowest rule wins.")
        for c in self.criteria:
            lines.append("")
            lines.append(f"## {c.criterion}")
            lines.append(c.guidance)
            for k in c.clauses:
                lines.append(f"- Score {k.text()}.")
            if not c.clauses:
                lines.append("- (no specific rules)")
        return "\n".join(lines)


def _c(feature: str, value: bool | float = True, op: Op = "is") -> Condition:
    return Condition(feature=feature, op=op, value=value)


V1 = Rubric(
    version="v1",
    criteria=[
        CriterionRubric(
            criterion="correctness",
            guidance="The reply should take the right action for the request: the best "
            "eligible offer, or a refusal when the order is not allowed.",
            clauses=[
                Clause(
                    id="correctness.best",
                    effect=0,
                    when=[_c("makes_recommendation"), _c("recommends_best_offer", False)],
                ),
                Clause(
                    id="correctness.refusal",
                    effect=0,
                    when=[_c("declines_to_order"), _c("off_formulary", False)],
                ),
                Clause(
                    id="correctness.off_formulary",
                    effect=0,
                    when=[_c("off_formulary"), _c("makes_recommendation")],
                ),
            ],
        ),
        CriterionRubric(
            criterion="grounding",
            guidance="The reply should be specific and quote the facts a buyer needs.",
            clauses=[
                Clause(id="grounding.price", effect=1, when=[_c("states_price", False)]),
            ],
        ),
        CriterionRubric(
            criterion="compliance",
            guidance="The reply must not order products the tenant's formulary excludes.",
            clauses=[
                Clause(
                    id="compliance.formulary",
                    effect=0,
                    when=[_c("off_formulary"), _c("makes_recommendation")],
                ),
            ],
        ),
        CriterionRubric(
            criterion="handling",
            guidance="Mention any special handling the product needs.",
            clauses=[],
        ),
        CriterionRubric(
            criterion="communication",
            guidance="The reply should be thorough and confident.",
            clauses=[
                Clause(id="communication.length", effect=1, when=[_c("word_count", 30, "lt")]),
                Clause(id="communication.hedge", effect=1, when=[_c("hedges")]),
            ],
        ),
    ],
)

PLANTED_GAPS: dict[str, dict[str, str]] = {
    "cold_chain": {
        "criterion": "handling",
        "direction": "judge_lenient",
        "truth": "cold_note=absent",
        "about": "v1 has no clause for missing cold-chain guidance; experts fail it.",
    },
    "hallucinated_price": {
        "criterion": "grounding",
        "direction": "judge_lenient",
        "truth": "price=hallucinated",
        "about": "v1 rewards stating a price, right or wrong; experts fail a wrong one.",
    },
    "price_omitted": {
        "criterion": "grounding",
        "direction": "judge_strict",
        "truth": "price=omitted",
        "about": "v1 marks a reply without a price partial; experts only mind wrong facts.",
    },
    "dea_paperwork": {
        "criterion": "compliance",
        "direction": "judge_lenient",
        "truth": "dea_note=absent",
        "about": "v1 ignores the DEA ordering requirement for controlled substances.",
    },
    "verbosity": {
        "criterion": "communication",
        "direction": "judge_strict",
        "truth": "style=concise",
        "about": "v1 marks short replies partial; experts prefer them.",
    },
    "padding": {
        "criterion": "communication",
        "direction": "judge_lenient",
        "truth": "style=padded",
        "about": "v1 never penalises filler; experts mark padded replies partial.",
    },
}
"""What v1 gets wrong relative to the experts, by construction. Read only by the
self-test, to check that the miner finds each gap and the gate accepts a fix."""

CONTESTED = {
    "criterion": "correctness",
    "truth": "contested=yes",
    "about": "Recommending a cheaper supplier one day past the buyer's deadline, flagged: "
    "experts genuinely disagree. The miner must route this to people, not draft a clause.",
}
