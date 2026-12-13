from __future__ import annotations

from pathlib import Path

import pytest

from evalkit.config import _WORKSPACE_ROOT, Settings


def test_workspace_root_is_detected() -> None:
    assert (_WORKSPACE_ROOT / "packages" / "evalkit").is_dir()


def test_defaults_and_env_overrides(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("EVALKIT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.resolved_database_url == f"sqlite:///{tmp_path / 'evalkit.db'}"
    assert s.anthropic_api_key is not None
    assert "sk-test" not in repr(s)  # secrets never leak into logs/reprs
    assert s.default_model == "claude-opus-5-5"
