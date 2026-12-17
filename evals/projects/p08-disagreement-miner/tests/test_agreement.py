"""Agreement statistics against published worked examples and invariants."""

from __future__ import annotations

import pytest

from disagreement_miner.agreement import (
    alpha_estimate,
    cohen_kappa,
    confusion,
    fleiss_kappa,
    kappa_estimate,
    krippendorff_alpha,
    paired_kappa_delta,
    pairwise_agreement,
)
from disagreement_miner.selftest import textbook


def test_published_values() -> None:
    ok, detail = textbook()
    assert ok, detail


def test_cohen_perfect_and_chance() -> None:
    a = [0, 1, 2, 2, 1, 0, 2, 1]
    assert cohen_kappa(a, a) == pytest.approx(1.0)
    assert cohen_kappa(a, a, weights="none") == pytest.approx(1.0)
    # Constant ratings on both sides: no information, defined as agreement.
    assert cohen_kappa([2, 2, 2], [2, 2, 2]) == pytest.approx(1.0)


def test_quadratic_penalises_distance_more_than_unweighted() -> None:
    ref = [0, 0, 1, 1, 2, 2] * 5
    near = [1, 0, 1, 1, 1, 2] * 5  # two cells off by one
    far = [2, 0, 1, 1, 0, 2] * 5  # the same two cells off by two
    assert cohen_kappa(ref, near) > cohen_kappa(ref, far)
    assert cohen_kappa(ref, near, weights="linear") > cohen_kappa(ref, far, weights="linear")


def test_confusion_counts() -> None:
    m = confusion([0, 1, 2, 2], [0, 2, 2, 1])
    assert m.sum() == 4
    assert m[0, 0] == 1
    assert m[1, 2] == 1
    assert m[2, 2] == 1
    assert m[2, 1] == 1


def test_kappa_estimate_interval_brackets_point() -> None:
    ref = [0, 1, 2] * 40
    pred = [0, 1, 2] * 30 + [1, 2, 0] * 10
    est = kappa_estimate(ref, pred, seed=3)
    assert est.lower <= est.value <= est.upper
    assert est.n == len(ref)
    assert kappa_estimate(ref, pred, seed=3) == est


def test_paired_delta_sign_and_significance() -> None:
    ref = [0, 1, 2] * 50
    before = [2, 2, 2] * 50
    after = ref
    d = paired_kappa_delta(ref, before, after, seed=1)
    assert d.after > d.before
    assert d.delta.lower > 0
    assert d.p_value < 0.01
    same = paired_kappa_delta(ref, after, after, seed=1)
    assert same.delta.value == pytest.approx(0.0)


def test_fleiss_perfect() -> None:
    assert fleiss_kappa([[3, 0, 0], [0, 3, 0], [0, 0, 3]]) == pytest.approx(1.0)


def test_alpha_levels_order_and_missing() -> None:
    units = [[0, 0, None], [1, 2, 1], [2, 2, 2], [0, 1, 0], [None, 2, 2]]
    nominal = krippendorff_alpha(units, "nominal", 3)
    ordinal = krippendorff_alpha(units, "ordinal", 3)
    assert -1 <= nominal <= 1
    assert -1 <= ordinal <= 1
    assert krippendorff_alpha([[0, 0], [1, 1], [2, 2]], "ordinal", 3) == pytest.approx(1.0)
    # A unit with a single value is not pairable and does not change α.
    assert krippendorff_alpha([*units, [1, None, None]], "ordinal", 3) == pytest.approx(ordinal)


def test_alpha_estimate_none_without_pairs() -> None:
    assert alpha_estimate([[1], [2]]) is None
    est = alpha_estimate([[0, 0], [1, 1], [2, 1]] * 10, seed=2)
    assert est is not None
    assert est.lower <= est.value <= est.upper


def test_pairwise_agreement() -> None:
    assert pairwise_agreement([[1, 1, 1]]) == pytest.approx(1.0)
    assert pairwise_agreement([[0, 1]]) == pytest.approx(0.0)
    assert pairwise_agreement([[1, 1, 0]]) == pytest.approx(1 / 3)
    assert pairwise_agreement([[1]]) is None
