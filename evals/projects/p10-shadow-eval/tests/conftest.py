"""Shared fixtures: an isolated data dir and small cached experiments over one traffic log."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from functools import cache
from pathlib import Path

import pytest

from evalkit.config import get_settings
from shadow_eval.experiment import ExperimentResult, ExperimentSpec, TrafficSpec, run_experiment
from shadow_eval.judge import JudgeConfig
from shadow_eval.router import RouterConfig
from shadow_eval.traffic import RequestLog, ShadowRequest, generate_traffic

N_REQUESTS = 6000


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    root = tmp_path / "data"
    monkeypatch.setenv("EVALKIT_DATA_DIR", str(root))
    monkeypatch.setenv("EVALKIT_LOG_LEVEL", "WARNING")
    monkeypatch.delenv("EVALKIT_ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    get_settings.cache_clear()
    yield root
    get_settings.cache_clear()


@cache
def requests() -> tuple[ShadowRequest, ...]:
    return tuple(generate_traffic(N_REQUESTS, seed=7))


def log() -> RequestLog:
    return RequestLog.from_requests(requests())


def spec(candidate: str, **kw: object) -> ExperimentSpec:
    base: dict[str, object] = {
        "name": f"test: {candidate}",
        "candidate_version": candidate,
        "traffic": TrafficSpec(n_requests=N_REQUESTS, seed=7),
        "router": RouterConfig(rate=0.3),
        "judge": JudgeConfig(rate=0.2),
        "keep_examples": 10,
    }
    base.update(kw)
    return ExperimentSpec(**base)  # type: ignore[arg-type]


@cache
def experiment(candidate: str) -> ExperimentResult:
    return asyncio.run(run_experiment(spec(candidate), log=log(), sinks=[]))
