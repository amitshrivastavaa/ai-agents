"""Shared fixtures: an isolated data dir and a cached reference-only study.

The framework environments are not built in unit tests (that needs PyPI and about a
minute). ``test_worker.py`` runs against a real environment only when one is given.
"""

from __future__ import annotations

from collections.abc import Iterator
from functools import cache
from pathlib import Path

import pytest

from evalkit.config import get_settings
from framework_teardown.harness import EpisodeResult, jobs_for, run_reference_job


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    root = tmp_path / "data"
    monkeypatch.setenv("EVALKIT_DATA_DIR", str(root))
    monkeypatch.setenv("EVALKIT_LOG_LEVEL", "WARNING")
    get_settings.cache_clear()
    yield root
    get_settings.cache_clear()


@cache
def _reference_results(scale: float) -> tuple[EpisodeResult, ...]:
    probes = ["leak", "duplicate", "outage", "resume", "inflight"]
    return tuple(run_reference_job(j) for j in jobs_for(probes, "reference", scale))


@pytest.fixture
def reference_results() -> tuple[EpisodeResult, ...]:
    """Reference-loop episodes of every probe but drift (the slow one), at 10% scale."""
    return _reference_results(0.1)
