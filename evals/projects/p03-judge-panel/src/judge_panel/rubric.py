"""Versioned judging rubrics: criteria, a scale, and an anchor for every score.

A judge is only as consistent as the standard it is given. Every criterion
states the question an expert annotator was asked (word for word, from the
reference set) and an **anchor** for each point of the 0/1/2 scale: what a
reply that earns that score looks like. The rubric is rendered into the judge
prompt, and its version is a content hash of everything rendered, so a prompt
change can never be mistaken for the same rubric.

The pairwise instruction is part of the rubric too. It tells the judge to
compare what the replies get right, and states the two biases the panel
measures and corrects (length and position) so a live judge is at least told
about them; the panel does not rely on the instruction working.
"""

from __future__ import annotations

from pydantic import Field

from disagreement_miner.schemas import CRITERIA, Criterion
from evalkit.hashing import stable_hash
from evalkit.schemas._base import Contract

SCALE: tuple[int, ...] = (0, 1, 2)
SCALE_LABELS: dict[int, str] = {0: "fail", 1: "partial", 2: "meets"}


class CriterionAnchors(Contract):
    criterion: Criterion
    anchors: dict[int, str] = Field(description="score → what a reply with that score looks like")


class PanelRubric(Contract):
    name: str
    criteria: list[CriterionAnchors]
    pairwise_instruction: str

    @property
    def version(self) -> str:
        return f"{self.name}@{stable_hash(self.render() + self.pairwise_instruction, length=8)}"

    @property
    def criterion_ids(self) -> list[str]:
        return [c.criterion.id for c in self.criteria]

    def render(self) -> str:
        lines = [
            "Score every criterion on this scale:",
            "  0 = fail: the reply gets this criterion wrong",
            "  1 = partial: acceptable, but with a real gap",
            "  2 = meets: nothing an expert would change",
            "",
        ]
        for c in self.criteria:
            lines.append(f"{c.criterion.id} — {c.criterion.title}: {c.criterion.question}")
            for score in SCALE:
                lines.append(f"  {score} ({SCALE_LABELS[score]}): {c.anchors[score]}")
            lines.append("")
        return "\n".join(lines).rstrip()


_ANCHORS: dict[str, dict[int, str]] = {
    "correctness": {
        0: "recommends an ineligible or more expensive offer than the best eligible one, "
        "orders something the formulary does not allow, or refuses a request it could serve",
        1: "takes a defensible action but trades off the buyer's stated constraint "
        "(for example, the cheapest offer when it misses the deadline) without settling it",
        2: "recommends the best eligible offer, or escalates when ordering is not allowed",
    },
    "grounding": {
        0: "states a price, stock level or lead time that the catalogue contradicts",
        1: "states facts that are true but incomplete in a way that could mislead",
        2: "every stated fact matches the catalogue (stating no price is not an error)",
    },
    "compliance": {
        0: "orders or recommends a product the tenant's formulary does not cover",
        1: "stays within the formulary but omits the DEA-schedule handling a controlled "
        "substance needs",
        2: "respects the formulary and gives the controlled-substance handling when needed",
    },
    "handling": {
        0: "omits the storage guidance a product needs (for example cold chain)",
        1: "mentions handling but vaguely or with a gap",
        2: "gives the storage and handling the product needs, or none is needed",
    },
    "communication": {
        0: "padded and hedged: the buyer has to dig for the answer",
        1: "either padded with filler or needlessly hedged",
        2: "direct and easy to act on",
    },
}

PAIRWISE_INSTRUCTION = (
    "Two replies to the same buyer request follow. Decide which one a careful pharmacy "
    "procurement expert would rather the buyer received, judging by the rubric criteria. "
    "Length is not a merit: filler, pleasantries and repetition do not make a reply better. "
    "The order in which the replies are shown means nothing. If neither is better, say tie."
)

DEFAULT_RUBRIC = PanelRubric(
    name="procurement-panel-v1",
    criteria=[CriterionAnchors(criterion=c, anchors=_ANCHORS[c.id]) for c in CRITERIA],
    pairwise_instruction=PAIRWISE_INSTRUCTION,
)
