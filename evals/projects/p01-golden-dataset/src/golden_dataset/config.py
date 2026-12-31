"""Build configuration for a golden dataset.

The config is the *complete* recipe: the dataset is a pure function of it
(plus the generator code version, which is recorded too). It is serialised
into the manifest and hashed, so any change to the recipe changes the
dataset's identity.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime

from pydantic import Field, field_validator, model_validator

from evalkit.schemas import Contract, Difficulty, Split
from golden_dataset.generators import GENERATORS
from golden_dataset.sampling import AllocationMethod

DEFAULT_REFERENCES = ("agents/**/*.py", "agents/**/*.md")
"""Reference corpora for n-gram overlap, as globs relative to the repository root.

The agents under test live here: a case whose distinguishing content was
copied from an agent's prompt, few-shot examples or docs would measure
memorisation, not capability.
"""


class BuildConfig(Contract):
    name: str = Field(default="procurement-golden", pattern=r"^[a-z0-9][a-z0-9_\-]{1,63}$")
    version: str = Field(default="1.0.0", pattern=r"^\d+\.\d+\.\d+$")
    description: str = (
        "Graded pharma-procurement tasks: compliance decisions, dosage arithmetic, "
        "NDC normalisation, purchase-order extraction and spend analytics."
    )
    seed: int = 20_260_101
    build_date: datetime = Field(
        default=datetime(2026, 12, 1, tzinfo=UTC),
        description="Stamped into provenance; fixed so rebuilds are byte-identical.",
    )

    size: int = Field(default=500, ge=1)
    categories: tuple[str, ...] = tuple(GENERATORS)
    difficulties: tuple[Difficulty, ...] = (Difficulty.EASY, Difficulty.MEDIUM, Difficulty.HARD)
    oversample: float = Field(default=1.6, ge=1.0, le=10.0)
    """Candidate pool size per stratum relative to its allocation; headroom for dedup."""

    allocation: AllocationMethod = AllocationMethod.EQUAL
    min_per_stratum: int = Field(default=30, ge=0)
    pilot_pass_rates: dict[str, float] | None = None
    """Per-stratum pass rates from a pilot run; required for Neyman allocation."""

    splits: dict[Split, float] = Field(
        default_factory=lambda: {Split.DEV: 0.20, Split.TEST: 0.55, Split.HOLDOUT: 0.25}
    )
    min_holdout: int = Field(default=100, ge=0)

    near_dup_threshold: float = Field(default=0.8, gt=0.0, le=1.0)
    same_answer_dup_threshold: float = Field(default=0.6, gt=0.0, le=1.0)
    """Lower near-duplicate threshold for pairs whose oracle answers are identical."""
    near_dup_max_df: float = Field(default=0.05, gt=0.0, le=1.0)
    shingle_size: int = Field(default=5, ge=1)
    reference_globs: tuple[str, ...] = DEFAULT_REFERENCES
    reference_ngram: int = Field(default=13, ge=5)
    max_reference_overlap: int = Field(default=0, ge=0)
    """Cases sharing more than this many distinguishing n-grams with a reference are dropped.

    Distinguishing = occurring in no other candidate (see ``contamination.shared_ngrams``).
    """

    @field_validator("categories")
    @classmethod
    def _known_categories(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        unknown = sorted(set(v) - set(GENERATORS))
        if unknown:
            raise ValueError(f"unknown categories {unknown}; known: {sorted(GENERATORS)}")
        if len(set(v)) != len(v):
            raise ValueError("categories must be unique")
        return v

    @model_validator(mode="after")
    def _consistent(self) -> BuildConfig:
        if not math.isclose(sum(self.splits.values()), 1.0, abs_tol=1e-9):
            raise ValueError("split fractions must sum to 1")
        if any(f < 0 for f in self.splits.values()):
            raise ValueError("split fractions must be non-negative")
        n_strata = len(self.categories) * len(self.difficulties)
        if self.min_per_stratum * n_strata > self.size:
            raise ValueError(
                f"min_per_stratum={self.min_per_stratum} × {n_strata} strata > size={self.size}"
            )
        if self.allocation is AllocationMethod.NEYMAN and not self.pilot_pass_rates:
            raise ValueError("neyman allocation requires pilot_pass_rates")
        holdout = self.splits.get(Split.HOLDOUT, 0.0) * self.size
        if holdout < self.min_holdout:
            raise ValueError(
                f"holdout fraction gives ~{holdout:.0f} cases, below min_holdout={self.min_holdout}"
            )
        return self

    @property
    def strata_keys(self) -> list[str]:
        return [f"{c}/{d.value}" for c in self.categories for d in self.difficulties]
