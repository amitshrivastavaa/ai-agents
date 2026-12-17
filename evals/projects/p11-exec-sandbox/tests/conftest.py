"""Shared fixtures: an isolated data dir and the backends usable on this machine."""

from __future__ import annotations

from collections.abc import Iterator
from functools import cache
from pathlib import Path

import pytest

from evalkit.config import get_settings
from exec_sandbox.sandbox import Backend, BackendName, get_backend


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    root = tmp_path / "data"
    monkeypatch.setenv("EVALKIT_DATA_DIR", str(root))
    monkeypatch.setenv("EVALKIT_LOG_LEVEL", "WARNING")
    get_settings.cache_clear()
    yield root
    get_settings.cache_clear()


@cache
def available(name: BackendName) -> str | None:
    """None when the backend works here, else why not."""
    status = get_backend(name).probe()
    return None if status.available else status.reason


def backend_or_skip(name: BackendName) -> Backend:
    reason = available(name)
    if reason is not None:
        pytest.skip(f"{name} backend unavailable: {reason}")
    return get_backend(name)


def isolating_or_skip() -> Backend:
    for name in ("namespace", "docker"):
        if available(name) is None:  # type: ignore[arg-type]
            return get_backend(name)  # type: ignore[arg-type]
    pytest.skip("no isolating backend (namespace or docker) here")
