"""Eval cases and datasets — the unit of measurement.

An :class:`EvalCase` is one graded question: the input the agent receives,
what "correct" means (``expected``), and the metadata used for stratified
sampling and slice reporting (``strata``). A :class:`Dataset` is a versioned,
content-addressed collection of cases.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import Field, field_validator, model_validator

from evalkit._version import SCHEMA_VERSION
from evalkit.hashing import stable_hash
from evalkit.schemas._base import Contract, utcnow
from evalkit.schemas.trajectory import ExpectedToolCall


class Split(StrEnum):
    TRAIN = "train"
    DEV = "dev"
    TEST = "test"
    HOLDOUT = "holdout"
    """Never shown to prompt engineers; used only for final baseline scoring."""


class Difficulty(StrEnum):
    EASY = "easy"
    MEDIUM = "medium"
    HARD = "hard"
    ADVERSARIAL = "adversarial"


class AnswerType(StrEnum):
    EXACT = "exact"
    """Normalised string equality."""
    NUMERIC = "numeric"
    """Numeric equality within ``tolerance``."""
    CHOICE = "choice"
    """One of a fixed set of labels."""
    SET = "set"
    """Unordered collection equality."""
    STRUCTURED = "structured"
    """JSON object; compared field by field."""
    FREEFORM = "freeform"
    """Needs a rubric / judge; no programmatic oracle."""


class Provenance(Contract):
    source: str = Field(description="Where the case came from, e.g. 'synthetic:v1', 'prod-log'.")
    author: str | None = None
    created_at: datetime = Field(default_factory=utcnow)
    pii_scrubbed: bool = False
    contamination_checked: bool = False
    notes: str | None = None


class Expected(Contract):
    """The oracle for a case."""

    answer_type: AnswerType
    answer: Any = None
    tolerance: float | None = Field(default=None, ge=0)
    acceptable: list[Any] = Field(
        default_factory=list, description="Alternative answers also graded correct."
    )
    tool_calls: list[ExpectedToolCall] = Field(
        default_factory=list,
        description="Reference trajectory (ordered) for step-level grading.",
    )
    rubric: str | None = Field(default=None, description="Grading rubric for freeform answers.")

    @model_validator(mode="after")
    def _check_oracle(self) -> Expected:
        if self.answer_type is AnswerType.FREEFORM:
            if not self.rubric:
                raise ValueError("freeform cases require a rubric")
        elif self.answer is None:
            raise ValueError(f"{self.answer_type} cases require an answer")
        if self.answer_type is AnswerType.NUMERIC and self.tolerance is None:
            raise ValueError("numeric cases require an explicit tolerance (use 0 for exact)")
        return self


class Strata(Contract):
    """Dimensions used for stratified sampling and per-slice reporting."""

    category: str
    difficulty: Difficulty = Difficulty.MEDIUM
    tags: tuple[str, ...] = ()

    @field_validator("tags", mode="before")
    @classmethod
    def _sort_tags(cls, v: Any) -> tuple[str, ...]:
        return tuple(sorted(set(v or ())))

    @property
    def key(self) -> str:
        return f"{self.category}/{self.difficulty.value}"


class EvalCase(Contract):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_\-:.]{2,127}$")
    input: str = Field(min_length=1, description="The user-facing prompt given to the agent.")
    context: dict[str, Any] = Field(
        default_factory=dict,
        description="Structured side inputs (tenant context, fixtures, documents). Keys "
        "starting with '_' are harness metadata (canaries, grader notes) and must never be "
        "shown to the agent; use `agent_context`.",
    )
    expected: Expected
    strata: Strata
    split: Split = Split.TEST
    provenance: Provenance
    schema_version: str = SCHEMA_VERSION

    @property
    def agent_context(self) -> dict[str, Any]:
        """The context an agent may see: every key except ``_``-prefixed harness metadata."""
        return {k: v for k, v in self.context.items() if not k.startswith("_")}

    @property
    def content_hash(self) -> str:
        """Hash of the semantically meaningful parts (excludes provenance timestamps)."""
        return stable_hash(
            {"input": self.input, "context": self.context, "expected": self.expected}
        )


class Dataset(Contract):
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9_\-]{1,63}$")
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    description: str = ""
    cases: tuple[EvalCase, ...]
    created_at: datetime = Field(default_factory=utcnow)
    schema_version: str = SCHEMA_VERSION

    @model_validator(mode="after")
    def _unique_ids(self) -> Dataset:
        seen: set[str] = set()
        dupes = {c.id for c in self.cases if c.id in seen or seen.add(c.id)}  # type: ignore[func-returns-value]
        if dupes:
            raise ValueError(f"duplicate case ids: {sorted(dupes)[:10]}")
        return self

    @property
    def fingerprint(self) -> str:
        """Content address of the dataset: order-independent hash of case hashes."""
        return stable_hash(sorted(c.content_hash for c in self.cases))

    def by_split(self, split: Split) -> tuple[EvalCase, ...]:
        return tuple(c for c in self.cases if c.split is split)
