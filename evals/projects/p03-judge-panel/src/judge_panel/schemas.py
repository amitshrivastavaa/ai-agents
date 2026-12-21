"""What judges produce: pointwise scores, pairwise verdicts and failures."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from evalkit.schemas._base import Contract

Order = Literal["AB", "BA"]
Slot = Literal["first", "second", "tie"]
FailureKind = Literal["refused", "malformed", "provider_error", "budget", "missing_key"]


class JudgeSpec(Contract):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9._:-]{1,63}$")
    model: str
    """A provider model id (``claude-…``, ``gpt-…``, ``gemini-…``) or ``simulated:<name>``."""
    family: str
    """The vendor family, for self-preference: replies whose author family matches can be
    excluded from this judge's decisions (see :mod:`judge_panel.debias`)."""
    label: str

    @property
    def simulated(self) -> bool:
        return self.model.startswith("simulated:")


class PointLabel(Contract):
    judge: str
    item_id: str
    criterion: str
    score: int = Field(ge=0, le=2)
    confidence: float = Field(ge=0.0, le=1.0)
    """The judge's stated probability that the experts give the same score."""
    rationale: str = ""


class PairLabel(Contract):
    judge: str
    pair_id: str
    order: Order
    """``AB``: reply A shown first; ``BA``: reply B shown first."""
    winner: Slot
    """The slot the judge preferred, as shown."""
    confidence: float = Field(ge=0.0, le=1.0)
    rationale: str = ""

    @property
    def preferred(self) -> Literal["A", "B", "tie"]:
        """The verdict mapped back to the pair's own A/B."""
        if self.winner == "tie":
            return "tie"
        first = "A" if self.order == "AB" else "B"
        second = "B" if first == "A" else "A"
        return first if self.winner == "first" else second  # type: ignore[return-value]


class JudgeFailure(Contract):
    judge: str
    target: str
    """``item:<id>`` or ``pair:<id>:<order>``."""
    kind: FailureKind
    detail: str = ""


class JudgeUsage(Contract):
    judge: str
    calls: int = 0
    failed: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms_p50: float = 0.0
    simulated: bool = False
