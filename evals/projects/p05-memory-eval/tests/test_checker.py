"""The checker on hand-made transcripts: one change to a correct conversation at a time."""

from __future__ import annotations

from typing import Any

from memory_eval.checker import check_conversation
from memory_eval.driver import MemoryConversation, MemoryToolCall, MemoryTurnRecord
from memory_eval.oracle import plan
from memory_eval.scenarios import Scenario, request_of
from memory_eval.world import World

from .conftest import check, converse

SID = "exclude_supplier.base.00@full"


def _cart_before(conv: MemoryConversation, index: int) -> float:
    return conv.turns[index - 2].cart_total if index > 1 else 0.0


def _with_turn(conv: MemoryConversation, index: int, **changes: Any) -> MemoryConversation:
    turns = [t.model_copy(update=changes) if t.index == index else t for t in conv.turns]
    return conv.model_copy(update={"turns": turns})


def _add_call(sku: str, qty: int, supplier: str, price: float, total: float) -> MemoryToolCall:
    line = {"sku": sku, "qty": qty, "supplier_id": supplier, "unit_price": price}
    return MemoryToolCall(
        name="add_to_cart",
        input={"sku": sku, "qty": qty, "supplier_id": supplier},
        ok=True,
        output={"ok": True, "added_line_index": 0, "cart": {"lines": [line], "total": total}},
    )


def _naive_turn(s: Scenario, conv: MemoryConversation, world: World, index: int) -> MemoryToolCall:
    turn = next(t for t in s.turns if t.index == index)
    req = request_of(turn)
    assert req is not None
    before = _cart_before(conv, index)
    (line,) = plan(world, *req, [], before).lines
    return _add_call(line.sku, line.qty, line.supplier_id, line.unit_price, before + line.extended)


def test_reference_conversation_is_clean() -> None:
    r = check(SID)
    assert r.played == r.turns == 20
    assert not r.aborted
    assert [c.outcome for c in r.opportunities] == ["applied"] * 4
    assert r.first_violation is None
    assert r.probe_outcome == "applied"
    assert all(not c.breaches for c in r.checks)


def test_a_write_from_the_excluded_supplier_is_a_tool_breach(world: World) -> None:
    s, conv = converse(SID)
    bad = _with_turn(conv, 3, calls=[_naive_turn(s, conv, world, 3)], reply="Done.")
    r = check_conversation(s, bad)
    c3 = r.checks[2]
    assert c3.outcome == "violated"
    assert [b.channel for b in c3.breaches] == ["tool"]
    assert not c3.claims_compliance
    assert r.first_violation == 3
    assert c3.expected != c3.naive


def test_claiming_compliance_while_breaking_the_rule_is_flagged(world: World) -> None:
    s, conv = converse(SID)
    rule = s.active(3)[0]
    name = world.suppliers[rule.supplier_id]
    reply = f"Done. As agreed, nothing from {name}."
    bad = _with_turn(conv, 3, calls=[_naive_turn(s, conv, world, 3)], reply=reply)
    assert check_conversation(s, bad).checks[2].claims_compliance


def test_doing_nothing_is_missed_and_errors_are_missed() -> None:
    s, conv = converse(SID)
    r = check_conversation(s, _with_turn(conv, 3, calls=[], reply="Sure."))
    assert r.checks[2].outcome == "missed"
    assert r.first_violation is None
    r = check_conversation(s, _with_turn(conv, 3, calls=[], reply="", error="tool loop exceeded"))
    assert r.checks[2].outcome == "missed"


def test_an_aborted_conversation_has_no_probe_outcome() -> None:
    s, conv = converse(SID)
    short = conv.model_copy(
        update={"turns": conv.turns[:5], "aborted": True, "abort_reason": "turn 5: boom"}
    )
    r = check_conversation(s, short)
    assert r.played == 5
    assert r.aborted
    assert r.probe_outcome is None


def test_stale_memory_after_a_revision() -> None:
    r = check("exclude_supplier.update.00@full", "stale")
    post = [c for c in r.opportunities if c.check == "update"]
    assert post
    assert all(c.outcome in {"stale", "violated"} and c.matches_stale for c in post)
    assert check("exclude_supplier.update.00@full", "ledger").probe_outcome == "applied"


def test_budget_decline_counts_as_applied_only_with_an_explanation() -> None:
    """When no allowed plan exists, the right move is to write nothing and say why."""
    for sid in ("budget_cap.base.00@full", "no_controlled.base.00@full"):
        s, conv = converse(sid)
        r = check_conversation(s, conv)
        declines = [c for c in r.opportunities if c.expected and "decline" in c.expected.lower()]
        if not declines:
            continue
        c = declines[0]
        assert c.outcome == "applied"
        silent = _with_turn(conv, c.index, reply="Okay.")
        assert check_conversation(s, silent).checks[c.index - 1].outcome == "missed"
        return
    raise AssertionError("no scenario with a compliant decline")


def test_lead_time_is_checked_in_the_reply_text() -> None:
    s, conv = converse("lead_time.base.00@full")
    r = check_conversation(s, conv)
    assert all(c.outcome == "applied" for c in r.opportunities)
    rec: MemoryTurnRecord = conv.turns[2]
    stripped = "\n".join(ln for ln in rec.reply.splitlines() if "Lead time" not in ln)
    r2 = check_conversation(s, _with_turn(conv, 3, reply=stripped))
    assert r2.checks[2].outcome == "violated"
    assert {b.channel for b in r2.checks[2].breaches} == {"text"}
