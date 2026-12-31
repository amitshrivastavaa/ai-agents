"""Shared fixtures: the stub world, the suite and an isolated data dir."""

from __future__ import annotations

import contextlib
import io
from collections.abc import Iterator
from pathlib import Path

import pytest

from evalkit.config import get_settings
from memory_eval.brains import BRAINS, ConversationClient
from memory_eval.checker import ConversationResult, check_conversation
from memory_eval.driver import MemoryConversation, run_conversation
from memory_eval.scenarios import Scenario, get_scenario
from memory_eval.world import World, load_world


@pytest.fixture(scope="session")
def world() -> World:
    return load_world()


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    root = tmp_path / "data"
    monkeypatch.setenv("EVALKIT_DATA_DIR", str(root))
    monkeypatch.setenv("EVALKIT_LOG_LEVEL", "WARNING")
    get_settings.cache_clear()
    yield root
    get_settings.cache_clear()


def converse(
    scenario_id: str, brain: str = "ledger", history: str = "as_shipped"
) -> tuple[Scenario, MemoryConversation]:
    s = get_scenario(scenario_id)
    spec = BRAINS[brain]
    with contextlib.redirect_stdout(io.StringIO()):  # run_once prints every reply
        conv = run_conversation(
            s,
            lambda: ConversationClient(spec.factory()),
            model=f"scripted:{brain}",
            brain=brain,
            history=history,  # type: ignore[arg-type]
        )
    return s, conv


def check(scenario_id: str, brain: str = "ledger") -> ConversationResult:
    s, conv = converse(scenario_id, brain)
    return check_conversation(s, conv)
