"""Buyer messages: every rendered message parses back to itself, and only one way."""

from __future__ import annotations

import pytest

from memory_eval.grammar import ASIDES, money_slot, parse, parse_all, render
from memory_eval.scenarios import build_suite


def test_every_suite_message_round_trips_unambiguously() -> None:
    seen = 0
    for s in build_suite():
        for t in s.turns:
            readings = parse_all(t.message.text)
            assert len(readings) == 1, (s.id, t.index, t.message.text, readings)
            got = readings[0]
            assert got.kind == t.message.kind
            assert got.constraint_kind == t.message.constraint_kind
            assert got.slots == t.message.slots
            assert got.variant == t.message.variant
            seen += 1
    assert seen > 3500


def test_request_renders_and_parses() -> None:
    msg = render("request", variant=0, qty=24, label="Metformin HCl 500 mg")
    assert (
        msg.text == "Please add to my cart: 24 units of Metformin HCl 500 mg at the lowest price."
    )
    back = parse(msg.text)
    assert back is not None
    assert back.kind == "request"
    assert back.slots == {"qty": "24", "label": "Metformin HCl 500 mg"}


def test_budget_slot_is_formatted_with_thousands_separator() -> None:
    msg = render("constraint", constraint_kind="budget_cap", B=2500)
    assert "2,500" in msg.text
    parsed = parse(msg.text)
    assert parsed is not None
    assert money_slot(parsed.slots["B"]) == 2500.0


def test_free_text_and_unknown_asides_do_not_parse() -> None:
    assert parse("Could you write me a poem about invoices?") is None
    assert parse("") is None
    for q in ASIDES:
        msg = parse(f"Quick aside: {q}")
        assert msg is not None
        assert msg.kind == "aside"
    assert parse("Quick aside: what is the meaning of life?") is None


def test_render_rejects_missing_slots_and_unknown_templates() -> None:
    with pytest.raises(ValueError, match="needs"):
        render("request", variant=0, qty=3)
    with pytest.raises(ValueError, match="no template"):
        render("revision", constraint_kind="lead_time")
