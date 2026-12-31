"""Grades — the output of any grader, programmatic or model-based."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import Field

from evalkit.schemas._base import Contract


class Verdict(StrEnum):
    PASS = "pass"  # noqa: S105 - verdict label, not a credential
    FAIL = "fail"
    ERROR = "error"
    """The grader itself could not produce a judgement (infra error)."""
    SKIP = "skip"


class Severity(StrEnum):
    INFO = "info"
    MINOR = "minor"
    MAJOR = "major"
    CRITICAL = "critical"


class Finding(Contract):
    """A specific, located reason behind a grade."""

    code: str = Field(description="Stable machine-readable id, e.g. 'tool.out_of_order'.")
    message: str
    severity: Severity = Severity.MAJOR
    step_index: int | None = None
    evidence: dict[str, Any] = Field(default_factory=dict)


class MetricScore(Contract):
    name: str
    value: float
    higher_is_better: bool = True
    weight: float = Field(default=1.0, ge=0)


class Grade(Contract):
    case_id: str
    grader: str = Field(description="Grader id + version, e.g. 'trajectory@1.0'.")
    verdict: Verdict
    score: float = Field(ge=0.0, le=1.0, description="Normalised headline score.")
    metrics: tuple[MetricScore, ...] = ()
    findings: tuple[Finding, ...] = ()
    trajectory_id: str | None = None
    rationale: str | None = None

    @property
    def passed(self) -> bool:
        return self.verdict is Verdict.PASS

    def metric(self, name: str) -> float | None:
        return next((m.value for m in self.metrics if m.name == name), None)
