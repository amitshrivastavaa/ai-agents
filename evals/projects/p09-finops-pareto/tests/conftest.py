"""Shared fixtures: an isolated data dir, the golden dataset and one small simulated sweep."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from functools import cache
from pathlib import Path

import pytest

from evalkit.config import get_settings
from finops_pareto.sweep import ParetoSweep, ParetoSweepSpec, run_sweep
from golden_dataset.repository import DatasetRepository, LoadedDataset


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
def dataset() -> LoadedDataset:
    return DatasetRepository(None).load("procurement-golden")


SMALL_SPEC = ParetoSweepSpec(n_cases=120, n_resamples=400)


@cache
def small_sweep() -> ParetoSweep:
    return asyncio.run(run_sweep(SMALL_SPEC, dataset()))
