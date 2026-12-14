from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from evalkit.providers.pricing import Price, register_price
from evalkit.schemas.trajectory import AgentIdentity, StateMutationStep, ToolResultStep
from evalkit.sut.instrument import (
    InstrumentedClient,
    InstrumentedDispatch,
    ToolCrashedError,
    response_text,
    usage_from_response,
)
from evalkit.sut.recorder import TrajectoryRecorder
from evalkit.sut.scripted import (
    Decision,
    ScriptedClient,
    ToolUse,
    Transcript,
    build_transcript,
    result_is_error,
)


def _recorder() -> TrajectoryRecorder:
    return TrajectoryRecorder(
        trajectory_id="t", case_id="c", agent=AgentIdentity(name="a", version="1")
    )


class TwoStep:
    name = "two-step"

    def __init__(self) -> None:
        self.seen: list[Transcript] = []

    def decide(self, transcript: Transcript) -> Decision:
        self.seen.append(transcript)
        if transcript.turn == 0:
            return Decision.call(ToolUse("lookup", {"q": "a"}), ToolUse("lookup", {"q": "b"}))
        return Decision.reply("done: " + ",".join(str(e.output) for e in transcript.exchanges))


def _loop(client: Any, dispatch: Any) -> Any:
    """A minimal copy of lib.llm.run_tool_loop's message handling."""
    messages: list[dict[str, Any]] = [{"role": "user", "content": "hi"}]
    while True:
        response = client.messages.create(model="m", system="sys", messages=messages)
        if response.stop_reason != "tool_use":
            return response
        messages.append({"role": "assistant", "content": response.content})
        results = [
            {"type": "tool_result", "tool_use_id": b.id, "content": dispatch(b.name, dict(b.input))}
            for b in response.content
            if b.type == "tool_use"
        ]
        messages.append({"role": "user", "content": results})


class TestScriptedClient:
    def test_round_trip_and_transcript(self) -> None:
        policy = TwoStep()
        client = ScriptedClient(policy)
        final = _loop(client, lambda name, args: json.dumps({"ok": True, "echo": args["q"]}))
        assert final.stop_reason == "end_turn"
        assert response_text(final) == "done: {'ok': True, 'echo': 'a'},{'ok': True, 'echo': 'b'}"
        second = policy.seen[1]
        assert second.turn == 1
        assert second.first_user_text == "hi"
        assert second.system == "sys"
        assert [e.tool_use_id for e in second.exchanges] == ["toolu_00_00", "toolu_00_01"]
        assert all(e.ok for e in second.exchanges)
        assert client.model == "scripted:two-step"

    def test_deterministic_ids(self) -> None:
        a = ScriptedClient(TwoStep()).messages.create(messages=[{"role": "user", "content": "x"}])
        b = ScriptedClient(TwoStep()).messages.create(messages=[{"role": "user", "content": "x"}])
        assert a == b

    def test_turn_limit(self) -> None:
        class Forever:
            name = "forever"

            def decide(self, transcript: Transcript) -> Decision:
                return Decision.call(ToolUse("t"))

        with pytest.raises(RuntimeError, match="exceeded 3 turns"):
            _loop(ScriptedClient(Forever(), max_turns=3), lambda n, a: "{}")

    def test_decision_validation(self) -> None:
        with pytest.raises(ValueError, match="at least one"):
            Decision.call()
        assert Decision.reply("x").is_final

    def test_build_transcript_handles_block_lists_and_unknown_ids(self) -> None:
        messages = [
            {"role": "user", "content": [{"type": "text", "text": "first"}]},
            {
                "role": "assistant",
                "content": [{"type": "tool_use", "id": "u1", "name": "t", "input": {"a": 1}}],
            },
            {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": "u1", "content": [{"text": "plain"}]},
                    {"type": "tool_result", "tool_use_id": "nope", "content": "{}"},
                ],
            },
        ]
        t = build_transcript([{"text": "a"}, {"text": "b"}], messages)
        assert t.system == "a\nb"
        assert t.user_texts == ("first",)
        assert len(t.exchanges) == 1
        assert t.exchanges[0].output == "plain"
        assert t.turn == 1

    @pytest.mark.parametrize(
        ("output", "is_error"),
        [
            ({"ok": False, "error": "x"}, True),
            ({"error": "x"}, True),
            ({"ok": True, "error": None}, False),
            ({"ok": True}, False),
            ("plain text", False),
        ],
    )
    def test_result_is_error(self, output: Any, is_error: bool) -> None:
        assert result_is_error(output) is is_error


class TestInstrumentedDispatch:
    def test_records_calls_results_and_observed_mutations(self) -> None:
        store: dict[str, Any] = {}

        def dispatch(name: str, args: dict[str, Any]) -> str:
            if name == "put":
                store[args["k"]] = args["v"]
            elif name == "drop":
                store.pop(args["k"])
            else:
                return json.dumps({"ok": False, "error": "unknown"})
            return json.dumps({"ok": True})

        rec = _recorder()
        d = InstrumentedDispatch(
            dispatch, rec, probe=lambda: {f"kv/{k}": v for k, v in store.items()}
        )
        d("put", {"k": "a", "v": 1})
        d("put", {"k": "a", "v": 2})
        d("drop", {"k": "a"})
        d("bad", {})
        traj = rec.finish(None)
        muts = traj.mutations
        assert [m.operation for m in muts] == ["create", "update", "delete"]
        assert (muts[0].before, muts[0].after) == (None, 1)
        assert (muts[1].before, muts[1].after) == (1, 2)
        assert all(isinstance(m, StateMutationStep) and m.call_id for m in muts)
        results = traj.tool_results
        assert [r.is_error for r in results] == [False, False, False, True]
        # call → mutation → result ordering
        kinds = [s.kind.value for s in traj.steps[:3]]
        assert kinds == ["tool_call", "state_mutation", "tool_result"]
        assert d.calls == 4

    def test_arguments_are_snapshotted(self) -> None:
        rec = _recorder()
        args = {"items": [1]}

        def dispatch(name: str, a: dict[str, Any]) -> str:
            a["items"].append(2)
            return "{}"

        InstrumentedDispatch(dispatch, rec)("t", args)
        assert rec.steps[0].arguments == {"items": [1]}  # type: ignore[union-attr]

    def test_override_receives_real_dispatch(self) -> None:
        rec = _recorder()

        def override(name: str, args: dict[str, Any], call_next: Any) -> str:
            inner = json.loads(call_next(name, args))
            return json.dumps({**inner, "patched": True})

        d = InstrumentedDispatch(
            lambda n, a: json.dumps({"ok": True}), rec, overrides={"t": override}
        )
        assert json.loads(d("t", {})) == {"ok": True, "patched": True}
        result = rec.steps[1]
        assert isinstance(result, ToolResultStep)
        assert result.output["patched"] is True

    def test_tool_crash_is_recorded_then_raised(self) -> None:
        rec = _recorder()

        def boom(name: str, args: dict[str, Any]) -> str:
            raise KeyError("sku")

        with pytest.raises(ToolCrashedError, match="KeyError"):
            InstrumentedDispatch(boom, rec)("t", {})
        result = rec.steps[1]
        assert isinstance(result, ToolResultStep)
        assert result.is_error


class TestInstrumentedClient:
    def test_records_priced_usage_per_turn(self) -> None:
        register_price("test-priced-model", Price.standard(1.0, 2.0))
        rec = _recorder()
        response = SimpleNamespace(
            model="test-priced-model",
            content=[SimpleNamespace(type="text", text="hello")],
            usage=SimpleNamespace(
                input_tokens=1_000_000,
                output_tokens=500_000,
                cache_read_input_tokens=None,
                cache_creation_input_tokens=0,
            ),
        )
        inner = SimpleNamespace(messages=SimpleNamespace(create=lambda **kw: response))
        client = InstrumentedClient(inner, rec)
        assert client.messages.create(model="x") is response
        step = rec.steps[0]
        assert step.content == "hello"  # type: ignore[union-attr]
        assert step.usage.cost_usd == pytest.approx(2.0)  # type: ignore[union-attr]
        assert client.turns == 1

    def test_unknown_model_is_free_not_an_error(self) -> None:
        usage = usage_from_response("no-such-model", SimpleNamespace(input_tokens=5))
        assert usage.input_tokens == 5
        assert usage.cost_usd == 0

    def test_response_text_matches_agents(self) -> None:
        first_empty = SimpleNamespace(
            content=[SimpleNamespace(type="text", text=""), SimpleNamespace(type="text", text="x")]
        )
        assert response_text(first_empty) is None
        assert response_text(SimpleNamespace(content=[])) is None
