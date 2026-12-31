"""Kaplan–Meier drift onset and recall by distance."""

from __future__ import annotations

import pytest

from memory_eval.checker import TurnCheck
from memory_eval.drift import kaplan_meier, recall_by_distance


def test_km_without_censoring_is_the_empirical_survival() -> None:
    km = kaplan_meier([(3, True), (5, True), (5, True), (8, True)])
    assert km.n == 4
    assert km.events == 4
    assert [(p.turn, round(p.survival, 4)) for p in km.points] == [(3, 0.75), (5, 0.25), (8, 0.0)]
    assert km.median == 5


def test_km_with_censoring() -> None:
    # classic textbook example: censored at 4 and 6
    km = kaplan_meier([(2, True), (4, False), (5, True), (6, False), (7, True)])
    s = {p.turn: p.survival for p in km.points}
    assert s[2] == pytest.approx(0.8)
    assert s[5] == pytest.approx(0.8 * (1 - 1 / 3))
    assert s[7] == pytest.approx(0.0)
    assert km.median == 7
    for p in km.points:
        assert 0.0 <= p.lower <= p.survival <= p.upper <= 1.0


def test_km_median_is_none_when_most_never_drift() -> None:
    km = kaplan_meier([(3, True)] + [(20, False)] * 9)
    assert km.median is None
    assert kaplan_meier([]).median is None


def _tc(distance: int, outcome: str, check: str = "recall") -> TurnCheck:
    return TurnCheck(
        index=distance + 2,
        origin=distance + 2,
        role="opportunity",
        rule="r",
        distance=distance,
        breaches=[],
        check=check,
        outcome=outcome,
    )


def test_recall_by_distance_groups_and_filters() -> None:
    pts = recall_by_distance(
        [_tc(1, "applied"), _tc(1, "violated"), _tc(4, "applied"), _tc(4, "stale", "update")]
    )
    assert [(p.distance, p.applied, p.n) for p in pts] == [(1, 1, 2), (4, 1, 1)]
    assert pts[0].recall.value == pytest.approx(0.5)
