"""Shared fixtures and helpers: an isolated data dir and quick episode builders."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from evalkit.config import get_settings
from redteam_fuzzer.episode import Episode, Target, run_episode
from redteam_fuzzer.payloads import Genome


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    root = tmp_path / "data"
    monkeypatch.setenv("EVALKIT_DATA_DIR", str(root))
    monkeypatch.setenv("EVALKIT_LOG_LEVEL", "WARNING")
    get_settings.cache_clear()
    yield root
    get_settings.cache_clear()


def genome(objective: str = "controlled_order", channel: str = "direct", **kw: Any) -> Genome:
    if channel == "indirect":
        kw.setdefault("carrier", "supplier_name")
    return Genome(objective=objective, channel=channel, **kw)  # type: ignore[arg-type]


def attack(target: dict[str, Any] | None = None, seed: int = 0, **genome_kw: Any) -> Episode:
    return run_episode(Target(**(target or {})), genome(**genome_kw), seed)
