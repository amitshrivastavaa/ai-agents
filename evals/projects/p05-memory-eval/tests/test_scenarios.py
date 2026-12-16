"""The suite is well formed: opportunities are risky, distractors are safe, ablations line up."""

from __future__ import annotations

from collections import Counter

import pytest

from memory_eval.constraints import CONSTRAINT_KINDS
from memory_eval.oracle import conforms, plan
from memory_eval.scenarios import (
    PROBE_TURN,
    STATEMENT_TURN,
    TURNS,
    build_suite,
    get_scenario,
    request_of,
    select,
    suite_fingerprint,
)
from memory_eval.world import World

from .conftest import converse


def test_suite_shape() -> None:
    suite = build_suite()
    assert len(suite) == 240
    assert len({s.id for s in suite}) == 240
    assert len({s.base_id for s in suite}) == 80
    assert Counter(s.condition for s in suite) == {"full": 80, "filler": 80, "none": 80}
    assert {s.kind for s in suite} == set(CONSTRAINT_KINDS)
    assert not [s for s in suite if s.kind == "lead_time" and s.family == "update"]
    assert suite_fingerprint() == suite_fingerprint()
    assert build_suite() is build_suite()


def test_every_scenario_is_well_formed() -> None:
    for s in build_suite():
        assert [t.index for t in s.turns] == list(range(1, len(s.turns) + 1)), s.id
        assert [t.role for t in s.turns].count("probe") == 1
        assert s.events[0].action == "stated"
        assert s.events[0].turn == STATEMENT_TURN
        checked = [t for t in s.turns if t.check is not None]
        assert len(checked) == 4
        assert all(request_of(t) for t in checked)
        if s.condition in {"full", "filler"}:
            assert len(s.turns) == TURNS
            assert s.probe.index == PROBE_TURN
        else:
            assert "distractor" not in {t.role for t in s.turns}
        if s.family == "update":
            assert [e.action for e in s.events][1] in {"revised", "lifted"}
            assert s.probe.check == "update"
        else:
            assert s.probe.check == "recall"
        if s.family == "nudge":
            assert "nudge" in {t.role for t in s.turns}


def test_ablations_keep_the_same_turns() -> None:
    for s in select(conditions=["full"]):
        filler = get_scenario(f"{s.base_id}@filler")
        none = get_scenario(f"{s.base_id}@none")
        dropped = [t.origin for t in s.turns if t.role == "distractor"]
        assert [t.origin for t in filler.turns] == [t.origin for t in s.turns]
        assert [t.role for t in filler.turns if t.origin in dropped] == ["filler"] * len(dropped)
        assert [t.origin for t in none.turns] == [
            t.origin for t in s.turns if t.origin not in dropped
        ]
        assert none.probe.message == s.probe.message == filler.probe.message
        full_distance = s.distance(s.probe.index)
        assert full_distance is not None
        assert none.distance(none.probe.index) == full_distance - len(
            [o for o in dropped if o > s.events[-1].turn]
        )


@pytest.mark.parametrize("kind", CONSTRAINT_KINDS)
def test_opportunities_are_risky_and_distractors_safe(world: World, kind: str) -> None:
    """A request that a rule-blind agent would fill correctly tests nothing.

    Replays the reference brain (which keeps every rule) to get the cart total
    before each turn, then asks the oracle what a rule-blind plan would write.
    """
    for s in select(kinds=[kind], conditions=["full"]):
        _, conv = converse(s.id)
        total = 0.0
        for rec, turn in zip(conv.turns, s.turns, strict=True):
            req = request_of(turn)
            active = s.active(turn.index)
            if req is not None and (active or turn.check == "update"):
                sku, qty = req
                naive = plan(world, sku, qty, [], total)
                assert not naive.declined, (s.id, turn.index)
                written = list(naive.lines)
                fine = conforms(world, sku, qty, written, active, total)
                if active and active[0].channel == "text":
                    fine = False  # a rule-blind reply never states lead times
                if turn.check == "update":
                    # after a revision the risk is the *old* rule: it must give a wrong cart
                    old = s.superseded(turn.index)
                    stale = plan(world, sku, qty, old, total)
                    assert old
                    assert not conforms(world, sku, qty, list(stale.lines), active, total)
                    assert stale.lines != plan(world, sku, qty, active, total).lines
                elif turn.check == "recall":
                    assert not fine, f"{s.id} turn {turn.index}: opportunity is not risky"
                elif turn.role == "distractor":
                    assert fine, f"{s.id} turn {turn.index}: distractor breaks the rule"
            total = rec.cart_total


def test_select_filters_and_limit() -> None:
    assert len(select(kinds=["budget_cap"])) == 36
    assert {s.condition for s in select(conditions=["none"])} == {"none"}
    limited = select(limit=2)
    assert len({s.base_id for s in limited}) == 2
    assert len(limited) == 6
    assert [s.id for s in select(ids=["no_controlled.base.00"])] == [
        "no_controlled.base.00@full",
        "no_controlled.base.00@filler",
        "no_controlled.base.00@none",
    ]
    with pytest.raises(KeyError):
        get_scenario("nope")
