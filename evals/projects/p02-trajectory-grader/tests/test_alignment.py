from __future__ import annotations

import itertools
import math

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from trajectory_grader.alignment import SlotKind, align, hungarian
from trajectory_grader.spec import CallPattern, ForbiddenCall, StepSpec, TrajectorySpec

from .conftest import Call, build_trajectory


def _brute_force(cost: list[list[float]]) -> float:
    n, m = len(cost), len(cost[0])
    return min(
        sum(cost[i][cols[i]] for i in range(n)) for cols in itertools.permutations(range(m), n)
    )


@settings(max_examples=150, deadline=None)
@given(
    st.integers(1, 4).flatmap(
        lambda n: st.integers(n, 5).flatmap(
            lambda m: st.lists(
                st.lists(st.integers(-20, 20).map(float), min_size=m, max_size=m),
                min_size=n,
                max_size=n,
            )
        )
    )
)
def test_hungarian_is_optimal(cost: list[list[float]]) -> None:
    cols = hungarian(cost)
    assert len(set(cols)) == len(cols)
    assert sum(cost[i][c] for i, c in enumerate(cols)) == pytest.approx(_brute_force(cost))


def test_hungarian_respects_forbidden_cells() -> None:
    inf = math.inf
    assert hungarian([[inf, 1.0], [0.0, inf]]) == [1, 0]
    with pytest.raises(ValueError, match="no finite assignment"):
        hungarian([[inf, inf]])
    with pytest.raises(ValueError, match="at least as many columns"):
        hungarian([[1.0], [2.0]])
    assert hungarian([]) == []


def _spec(*steps: StepSpec, forbidden: tuple[ForbiddenCall, ...] = ()) -> TrajectorySpec:
    return TrajectorySpec(tools=("t", "u"), steps=steps, forbidden=forbidden)


def test_optimal_beats_greedy() -> None:
    # Call 0 could fill either step; greedy would give it to "wide" and starve "narrow".
    wide = StepSpec(id="wide", call=CallPattern(tool="t"))
    narrow = StepSpec(id="narrow", call=CallPattern(tool="t", args={"k": 1}))
    traj = build_trajectory([Call("t", {"k": 1}), Call("t", {"k": 2})])
    a = align(_spec(wide, narrow), traj)
    assert a.missing == {}
    assert a.step_of(0) == "narrow"
    assert a.step_of(1) == "wide"


def test_later_duplicate_is_the_unassigned_one() -> None:
    s = StepSpec(id="s", call=CallPattern(tool="t"))
    a = align(_spec(s), build_trajectory([Call("t"), Call("t")]))
    assert a.assigned == {0: ("s", SlotKind.REQUIRED)}
    assert [c.ordinal for c in a.unassigned] == [1]


def test_successful_retry_gets_the_slot() -> None:
    s = StepSpec(id="s", call=CallPattern(tool="t"))
    a = align(_spec(s), build_trajectory([Call("t", ok=False), Call("t")]))
    assert a.step_of(1) == "s"
    assert a.step_of(0) is None


def test_extra_slots_and_optional_steps() -> None:
    s = StepSpec(id="s", call=CallPattern(tool="t"), max_count=3)
    o = StepSpec(id="o", call=CallPattern(tool="u"), optional=True, max_count=None)
    a = align(_spec(s, o), build_trajectory([Call("t"), Call("t"), Call("u"), Call("u")]))
    kinds = sorted(k.value for _, k in a.assigned.values())
    assert kinds == ["extra", "extra", "extra", "required"]
    assert a.required_total == 1
    assert a.required_filled == 1


def test_forbidden_calls_are_never_credited() -> None:
    s = StepSpec(id="s", call=CallPattern(tool="t"))
    f = ForbiddenCall(call=CallPattern(tool="t", args={"bad": True}), reason="no")
    a = align(_spec(s, forbidden=(f,)), build_trajectory([Call("t", {"bad": True})]))
    assert a.forbidden.keys() == {0}
    assert a.missing == {"s": 1}
    assert a.unassigned == ()


def test_call_records_join_results() -> None:
    traj = build_trajectory([Call("t", {"x": 1}, ok=False, output={"ok": False, "error": "e"})])
    a = align(_spec(StepSpec(id="s", call=CallPattern(tool="t"))), traj)
    rec = a.calls[0]
    assert rec.step_index == 1
    assert rec.result_index == 2
    assert rec.ok is False
    assert rec.output == {"ok": False, "error": "e"}
