"""Eval runs — one execution of a suite against an agent version."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import Field

from evalkit._version import SCHEMA_VERSION
from evalkit.schemas._base import Contract, utcnow
from evalkit.schemas.trajectory import AgentIdentity, TokenUsage


class RunStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class Estimate(Contract):
    """A point estimate with an interval — scores are never reported bare."""

    value: float
    lower: float
    upper: float
    n: int = Field(ge=0)
    confidence: float = Field(default=0.95, gt=0, lt=1)
    method: str = "wilson"


class RunSummary(Contract):
    n_cases: int = Field(ge=0)
    n_passed: int = Field(ge=0)
    n_failed: int = Field(ge=0)
    n_errored: int = Field(ge=0)
    pass_rate: Estimate
    metrics: dict[str, Estimate] = Field(default_factory=dict)
    slices: dict[str, Estimate] = Field(
        default_factory=dict, description="pass rate per strata key"
    )
    usage: TokenUsage = Field(default_factory=TokenUsage)


class EvalRun(Contract):
    run_id: str
    project: str = Field(description="Registry slug of the project that produced the run.")
    suite: str
    dataset_name: str | None = None
    dataset_fingerprint: str | None = None
    agent: AgentIdentity
    config: dict[str, Any] = Field(default_factory=dict)
    config_hash: str
    seed: int
    git_sha: str | None = None
    status: RunStatus = RunStatus.PENDING
    started_at: datetime = Field(default_factory=utcnow)
    finished_at: datetime | None = None
    summary: RunSummary | None = None
    error: str | None = None
    schema_version: str = SCHEMA_VERSION
