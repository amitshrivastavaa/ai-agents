"""Cassette recording, replay and divergence classification."""

from __future__ import annotations

import json
from typing import Any

import pytest

from evalkit.sut.repo_agents import import_agent_module
from evalkit.sut.scripted import Decision, ScriptedClient, ToolUse, Transcript
from regression_gate.cassette import (
    CassetteClient,
    CassetteMissError,
    RecordingClient,
    ReplayBlock,
    RequestFingerprint,
    classify,
)

SYSTEM = [{"type": "text", "text": "You add things.", "cache_control": {"type": "ephemeral"}}]
TOOLS = [{"name": "add", "description": "add", "input_schema": {"type": "object"}}]


class AddPolicy:
    """Calls ``add`` once, then replies with the tool's result."""

    name = "adder"

    def decide(self, t: Transcript) -> Decision:
        if not t.exchanges:
            return Decision.call(ToolUse("add", {"a": 2, "b": 3}))
        return Decision.reply(f"sum={t.exchanges[0].output['sum']}")


def run_loop(client: Any, *, system: Any = SYSTEM, tools: Any = TOOLS, bias: int = 0) -> Any:
    llm = import_agent_module("lib.llm")

    def dispatch(name: str, args: dict[str, Any]) -> str:
        return json.dumps({"ok": True, "sum": args["a"] + args["b"] + bias})

    return llm.run_tool_loop(
        client,
        model="scripted:adder",
        system=system,
        tools=tools,
        dispatch=dispatch,
        messages=[{"role": "user", "content": "add 2 and 3"}],
    )


def record() -> RecordingClient:
    rec = RecordingClient(ScriptedClient(AddPolicy()))
    run_loop(rec)
    return rec


def test_recording_captures_every_turn() -> None:
    rec = record()
    assert len(rec.exchanges) == 2
    assert rec.exchanges[0].response.stop_reason == "tool_use"
    assert rec.exchanges[1].response.content[0]["text"] == "sum=5"
    # The second request carries the first exchange: two more messages.
    assert len(rec.exchanges[1].request.messages) == 3


def test_fingerprint_is_stable_and_part_wise() -> None:
    kwargs = {"model": "m", "system": SYSTEM, "tools": TOOLS, "messages": [], "max_tokens": 9}
    a, b = RequestFingerprint.of(kwargs), RequestFingerprint.of(dict(kwargs))
    assert a == b
    changed = RequestFingerprint.of({**kwargs, "max_tokens": 10})
    assert (changed.system, changed.tools) == (a.system, a.tools)
    assert changed.params != a.params


def test_replay_serves_recorded_turns_exactly() -> None:
    rec = record()
    cassette = CassetteClient(rec.exchanges)
    response = run_loop(cassette)
    assert response.content[0].text == "sum=5"
    assert cassette.served == 2
    assert cassette.fallback_turns == 0
    assert cassette.finish() is None


def test_replay_block_is_a_dict_with_attributes() -> None:
    block = ReplayBlock({"type": "tool_use", "id": "x", "name": "add", "input": {"a": 1}})
    assert block.type == "tool_use"
    assert block["name"] == "add"
    with pytest.raises(AttributeError):
        _ = block.missing


@pytest.mark.parametrize(
    ("change", "kind"),
    [
        ({"system": [{"type": "text", "text": "Be terse. You add things."}]}, "system_prompt"),
        ({"tools": [*TOOLS, {"name": "sub", "input_schema": {"type": "object"}}]}, "tools"),
        ({"bias": 1}, "tool_result"),
    ],
)
def test_divergence_without_fallback_is_a_miss(change: dict[str, Any], kind: str) -> None:
    rec = record()
    cassette = CassetteClient(rec.exchanges)
    with pytest.raises(CassetteMissError) as err:
        run_loop(cassette, **change)
    assert err.value.divergence.kind == kind
    if kind == "tool_result":
        assert err.value.divergence.turn == 1
        assert "add" in err.value.divergence.detail


def test_divergence_hands_over_to_the_fallback_driver() -> None:
    rec = record()
    cassette = CassetteClient(rec.exchanges, fallback=lambda: ScriptedClient(AddPolicy()))
    response = run_loop(cassette, bias=10)
    # Turn 0 was served from the recording; turn 1 diverged and the policy answered.
    assert response.content[0].text == "sum=15"
    assert cassette.served == 1
    assert cassette.fallback_turns == 1
    assert cassette.divergence is not None
    assert cassette.divergence.kind == "tool_result"


def test_extra_and_missing_turns() -> None:
    rec = record()
    short = CassetteClient(rec.exchanges[:1], fallback=lambda: ScriptedClient(AddPolicy()))
    run_loop(short)
    assert short.divergence is not None
    assert short.divergence.kind == "extra_turn"

    long = CassetteClient([*rec.exchanges, rec.exchanges[-1]])
    run_loop(long)
    ended = long.finish()
    assert ended is not None
    assert ended.kind == "ended_early"


def test_classify_user_input_and_model() -> None:
    base = {"model": "m", "system": SYSTEM, "tools": TOOLS}
    a = RequestFingerprint.of({**base, "messages": [{"role": "user", "content": "x"}]})
    msgs = [{"role": "user", "content": "y"}]
    b = RequestFingerprint.of({**base, "messages": msgs})
    assert classify(a, b, msgs)[0] == "user_input"
    c = RequestFingerprint.of({**base, "model": "n", "messages": msgs})
    assert classify(a, c, msgs)[0] == "model"
