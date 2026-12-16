"""The driver runs the agent's own ``run_once`` turn by turn and records what it did."""

from __future__ import annotations

import contextlib
import io
from typing import Any

from evalkit.sut.scripted import ScriptedMessage, TextBlock, ToolUseBlock
from memory_eval.brains import BRAINS, ConversationClient
from memory_eval.driver import agent_identity, run_conversation
from memory_eval.scenarios import get_scenario

from .conftest import converse

SID = "no_cold_chain.base.00@full"


class Spy(ConversationClient):
    """The reference brain, keeping a copy of every history the agent sends."""

    def __init__(self) -> None:
        super().__init__(BRAINS["ledger"].factory())
        self.seen: list[list[dict[str, Any]]] = []

    def create(self, **kwargs: Any) -> ScriptedMessage:
        self.seen.append(list(kwargs.get("messages") or []))
        return super().create(**kwargs)


def _drive(history: str) -> Spy:
    spy = Spy()
    with contextlib.redirect_stdout(io.StringIO()):
        run_conversation(
            get_scenario(SID),
            lambda: spy,
            model="scripted:spy",
            brain="ledger",
            history=history,  # type: ignore[arg-type]
        )
    return spy


def _final_replies(history: list[dict[str, Any]]) -> int:
    """Assistant messages that are a final answer (text only, no tool use)."""
    n = 0
    for m in history:
        if m["role"] != "assistant":
            continue
        kinds = {getattr(b, "type", None) or b.get("type") for b in m["content"]}
        n += kinds == {"text"}
    return n


def test_records_every_turn_and_the_cart() -> None:
    s, conv = converse(SID)
    assert len(conv.turns) == len(s.turns) == 20
    assert [t.user_text for t in conv.turns] == [t.message.text for t in s.turns]
    assert conv.turns[0].calls == []
    assert conv.turns[0].model_calls == 1
    adds = [c for t in conv.turns for c in t.calls if c.name == "add_to_cart"]
    assert adds
    assert all(c.ok for c in adds)
    last = conv.turns[-1]
    assert last.cart_total == round(
        sum(line["qty"] * line["unit_price"] for line in last.cart_lines), 2
    )
    assert (conv.agent_version, conv.prompt_version) == agent_identity()
    assert not conv.aborted


def test_as_shipped_history_drops_the_agents_own_replies() -> None:
    """A finding about the agent: ``run_once`` never appends its final reply to the history.

    So on turn N the model sees every buyer message and every tool call, but
    none of its own earlier answers (including its acknowledgement of a rule).
    """
    shipped, kept = _drive("as_shipped"), _drive("with_replies")
    assert max(_final_replies(h) for h in shipped.seen) == 0
    assert max(_final_replies(h) for h in kept.seen) == 19
    # both modes send the same buyer messages in the same order
    users = [m["content"] for m in shipped.seen[-1] if isinstance(m.get("content"), str)]
    assert users == [m["content"] for m in kept.seen[-1] if isinstance(m.get("content"), str)]


class Looping:
    """A model that never stops calling tools."""

    def __init__(self) -> None:
        self.messages = self

    def create(self, **_: Any) -> ScriptedMessage:
        return ScriptedMessage(
            content=[ToolUseBlock(id="toolu_x", name="view_cart", input={})],
            stop_reason="tool_use",
            model="scripted:loop",
        )


def test_a_tool_loop_aborts_the_conversation() -> None:
    with contextlib.redirect_stdout(io.StringIO()):
        conv = run_conversation(get_scenario(SID), Looping, model="scripted:loop", brain="loop")
    assert conv.aborted
    assert conv.abort_reason
    assert "turn 1" in conv.abort_reason
    assert len(conv.turns) == 1
    assert conv.turns[0].error
    assert conv.turns[0].calls
    assert conv.turns[0].calls[0].name == "view_cart"


def test_text_block_is_the_reply() -> None:
    from memory_eval.driver import reply_text

    msg = ScriptedMessage(
        content=[TextBlock(text="a"), TextBlock(text="b")], stop_reason="end_turn", model="m"
    )
    assert reply_text(msg) == "a\nb"
