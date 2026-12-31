from __future__ import annotations

import numpy as np
import pytest

from evalkit.stats import wilson_interval
from finops_pareto.pareto import (
    OutcomeMatrix,
    Point,
    analyze,
    budget_grid,
    dominated_by,
    dominates,
    pareto_front,
)
from finops_pareto.select import cases_needed, compare, select_config


def test_dominance_and_front_with_ties() -> None:
    a, b, c = Point("a", 1.0, 0.9), Point("b", 2.0, 0.9), Point("c", 1.0, 0.9)
    assert dominates(a, b)
    assert not dominates(a, c)
    assert not dominates(a, a)
    pts = [a, b, c, Point("d", 0.5, 0.5), Point("e", 3.0, 0.95)]
    assert [p.id for p in pareto_front(pts)] == ["d", "a", "c", "e"]
    assert dominated_by(pts)["b"] == ["a", "c"]


def _matrix(rows: dict[str, tuple[int, float]], n: int = 200) -> OutcomeMatrix:
    """Each config: (number correct, constant cost per case)."""
    correct = np.zeros((len(rows), n))
    cost = np.zeros((len(rows), n))
    for i, (k, c) in enumerate(rows.values()):
        correct[i, :k] = 1.0
        cost[i, :] = c
    return OutcomeMatrix(
        config_ids=tuple(rows),
        case_ids=tuple(f"c{j}" for j in range(n)),
        correct=correct,
        cost=cost,
        latency_ms=np.tile(np.arange(n, dtype=float), (len(rows), 1)),
    )


def test_analyze_exact_points_and_intervals() -> None:
    m = _matrix({"a": (150, 0.001), "b": (190, 0.01), "c": (180, 0.02)})
    an = analyze(m, n_resamples=500, seed=1)
    e = an.estimates["a"]
    assert e.accuracy == wilson_interval(150, 200)
    assert e.cost_per_task.value == pytest.approx(0.001)
    assert e.cost_per_correct_task is not None
    assert e.cost_per_correct_task.value == pytest.approx(0.2 / 150)
    assert e.latency_p50_ms is not None
    assert e.latency_p50_ms.value == pytest.approx(99.5)
    assert an.frontier == ["a", "b"]
    assert an.dominated_by["c"] == ["b"]
    assert an.estimates["c"].frontier_probability < 0.05
    assert an.estimates["a"].frontier_probability == 1.0


def test_harness_errors_are_excluded_from_denominators() -> None:
    m = _matrix({"a": (100, 0.002)})
    m.correct[0, -20:] = np.nan
    m.cost[0, -20:] = np.nan
    e = analyze(m, n_resamples=200).estimates["a"]
    assert e.n_graded == 180
    assert e.n_errors == 20
    assert e.total_cost_usd == pytest.approx(0.002 * 180)
    assert e.accuracy.value == pytest.approx(100 / 180)


def test_band_is_monotone_and_starts_at_the_cheapest_config() -> None:
    m = _matrix({"a": (120, 0.001), "b": (170, 0.004), "c": (195, 0.03)})
    an = analyze(m, n_resamples=300, seed=2)
    assert an.band[0].budget_usd == pytest.approx(0.001)
    meds = [b.median for b in an.band]
    assert meds == sorted(meds)
    assert all(b.lower <= b.median <= b.upper for b in an.band)
    assert an.band[-1].best_config == "c"
    assert budget_grid([]) == []


def test_matrix_shape_is_validated() -> None:
    with pytest.raises(ValueError, match="shape"):
        OutcomeMatrix(("a",), ("x", "y"), np.zeros((1, 2)), np.zeros((1, 3)), np.zeros((1, 2)))


def test_selection_uses_the_lower_bound() -> None:
    m = _matrix({"risky": (192, 0.001), "safe": (199, 0.002), "top": (200, 0.02)})
    an = analyze(m, n_resamples=300)
    sel = select_config(m, an, target=0.95)
    assert sel.chosen == "safe"
    assert sel.naive_choice == "risky"
    assert sel.naive_is_unsafe
    assert sel.eligible == ["safe", "top"]
    assert sel.saving_vs_most_accurate == pytest.approx(0.9)
    rej = {r.config_id: r for r in sel.rejections}
    assert rej["risky"].reason == "lower_bound_below_target"
    assert rej["risky"].cases_needed == cases_needed(0.96, 0.95, 0.95)
    assert "risky" in sel.explanation


def test_selection_by_cost_per_correct_task_and_no_winner() -> None:
    m = _matrix({"a": (198, 0.010), "b": (200, 0.0100001)})
    an = analyze(m, n_resamples=300)
    assert select_config(m, an, target=0.95).chosen == "a"
    assert select_config(m, an, target=0.95, objective="cost_per_correct_task").chosen == "b"
    none = select_config(m, an, target=0.999)
    assert none.chosen is None
    assert none.naive_choice == "b"
    assert "No config" in none.explanation
    with pytest.raises(ValueError, match="target"):
        select_config(m, an, target=0)


def test_cases_needed_is_minimal() -> None:
    n = cases_needed(0.97, 0.95, 0.95)
    assert n is not None
    assert wilson_interval(round(0.97 * n), n).lower >= 0.95
    assert wilson_interval(round(0.97 * (n - 1)), n - 1).lower < 0.95
    assert cases_needed(0.94, 0.95, 0.95) is None


def test_paired_compare() -> None:
    m = _matrix({"a": (150, 0.001), "b": (190, 0.01)})
    cmp = compare(m, "a", "b")
    assert cmp.accuracy_delta == pytest.approx(0.2)
    assert cmp.only_b_correct == 40
    assert cmp.only_a_correct == 0
    assert cmp.mcnemar_p < 1e-6
    assert cmp.cost_ratio == pytest.approx(10.0)
