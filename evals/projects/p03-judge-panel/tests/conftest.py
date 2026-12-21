"""Shared fixtures: an isolated data dir and one cached offline panel run."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from functools import cache
from pathlib import Path

import pytest

from evalkit.config import get_settings
from judge_panel.reference import ReferenceSet, ReferenceSpec, build
from judge_panel.run import PanelLabels, PanelRun, PanelRunSpec, run_panel

SMALL = ReferenceSpec(n_base=40, quality_pairs=12, verbosity_probes=8)


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    root = tmp_path / "data"
    monkeypatch.setenv("EVALKIT_DATA_DIR", str(root))
    monkeypatch.setenv("EVALKIT_LOG_LEVEL", "WARNING")
    for key in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    get_settings.cache_clear()
    yield root
    get_settings.cache_clear()


@cache
def _default_run() -> tuple[PanelRun, PanelLabels]:
    return asyncio.run(run_panel(PanelRunSpec()))


@pytest.fixture(scope="session")
def small() -> ReferenceSpec:
    return SMALL


@pytest.fixture(scope="session")
def ref() -> ReferenceSet:
    return build()


@pytest.fixture(scope="session")
def small_ref() -> ReferenceSet:
    return build(SMALL)


@pytest.fixture(scope="session")
def panel() -> tuple[PanelRun, PanelLabels]:
    """The default offline run (the one the README reports)."""
    return _default_run()
