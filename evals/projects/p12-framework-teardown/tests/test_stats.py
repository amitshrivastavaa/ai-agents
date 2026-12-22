"""The statistics against published or hand-computed values."""

from __future__ import annotations

import math

import pytest

from framework_teardown.analysis import fisher_greater, holm, newcombe, wilson


def test_wilson_known_values() -> None:
    # Newcombe (1998), Table I: 81/263 -> 0.2553 to 0.3662
    lo, hi = wilson(81, 263)
    assert lo == pytest.approx(0.2553, abs=5e-4)
    assert hi == pytest.approx(0.3662, abs=5e-4)
    # zero events: the upper bound is z^2 / (n + z^2)
    z = 1.959963984540054
    assert wilson(0, 60) == (0.0, pytest.approx(z * z / (60 + z * z)))
    assert wilson(0, 60)[1] > 0.06  # why H5's registered margin is unreachable at n = 60
    assert wilson(0, 64)[1] < 0.06
    assert all(math.isnan(v) for v in wilson(0, 0))


def test_newcombe_known_value() -> None:
    # Newcombe (1998), Table II example (b): 56/70 vs 48/80 -> 0.0524 to 0.3339
    lo, hi = newcombe(56, 70, 48, 80)
    assert lo == pytest.approx(0.0524, abs=5e-4)
    assert hi == pytest.approx(0.3339, abs=5e-4)


def test_newcombe_extremes_are_bounded() -> None:
    lo, hi = newcombe(30, 30, 0, 30)
    assert 0.8 < lo < 1.0
    assert hi == 1.0


def test_fisher_one_sided() -> None:
    assert fisher_greater(3, 3, 0, 3) == pytest.approx(0.05)
    # exact hypergeometric tail P(X >= 8), X ~ H(20, 10, 10)
    assert fisher_greater(8, 10, 2, 10) == pytest.approx((2025 + 100 + 1) / 184756)
    assert fisher_greater(0, 10, 5, 10) == pytest.approx(1.0)
    assert fisher_greater(5, 10, 5, 10) > 0.5


def test_holm_is_step_down_and_monotone() -> None:
    adj = holm({"a": 0.01, "b": 0.04, "c": 0.03, "d": 0.5})
    assert adj["a"] == pytest.approx(0.04)
    assert adj["c"] == pytest.approx(0.09)
    assert adj["b"] == pytest.approx(0.09)  # 2 x 0.04 = 0.08, raised to keep the order
    assert adj["d"] == pytest.approx(0.5)
    assert holm({"x": 0.9, "y": 0.8}) == {"y": pytest.approx(1.0), "x": pytest.approx(1.0)}
