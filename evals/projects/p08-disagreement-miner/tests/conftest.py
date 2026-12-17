"""Shared fixtures: an isolated data dir, one synthetic label set and one study."""

from __future__ import annotations

from collections.abc import Iterator
from functools import cache
from pathlib import Path

import pytest

from disagreement_miner import labels as label_store
from disagreement_miner.schemas import LabelSet
from disagreement_miner.study import Study, StudyConfig, run_study
from evalkit.config import get_settings


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    root = tmp_path / "data"
    monkeypatch.setenv("EVALKIT_DATA_DIR", str(root))
    monkeypatch.setenv("EVALKIT_LOG_LEVEL", "WARNING")
    get_settings.cache_clear()
    yield root
    get_settings.cache_clear()


@cache
def labelset() -> LabelSet:
    return label_store.synthetic(600, 7, 3)


@cache
def study() -> Study:
    return run_study(StudyConfig(), labelset=labelset())
