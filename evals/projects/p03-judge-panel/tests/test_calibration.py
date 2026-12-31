from __future__ import annotations

import numpy as np
import pytest

from judge_panel.calibration import (
    ConfidenceMap,
    Isotonic,
    Platt,
    ece,
    log_loss,
    reliability,
    round_score,
)


class TestIsotonic:
    def test_pool_adjacent_violators(self) -> None:
        iso = Isotonic.fit([0, 1, 2, 3, 4], [0.0, 2.0, 1.0, 3.0, 4.0])
        assert iso.y == pytest.approx([0.0, 1.5, 1.5, 3.0, 4.0])

    def test_ties_in_x_are_merged_with_their_mean(self) -> None:
        iso = Isotonic.fit([1, 1, 2, 2], [0.0, 1.0, 2.0, 2.0])
        assert iso.x == [1.0, 2.0]
        assert iso.y == pytest.approx([0.5, 2.0])

    def test_weights(self) -> None:
        iso = Isotonic.fit([0, 1], [2.0, 0.0], w=[3.0, 1.0])
        assert iso.y == pytest.approx([1.5, 1.5])

    def test_output_is_monotone_on_noisy_data(self) -> None:
        gen = np.random.default_rng(1)
        x = gen.uniform(0, 1, 500)
        y = x + gen.normal(0, 0.3, 500)
        iso = Isotonic.fit(x.tolist(), y.tolist())
        assert np.all(np.diff(iso.y) >= -1e-12)
        grid = iso.predict(np.linspace(-1, 2, 50).tolist())
        assert np.all(np.diff(grid) >= -1e-12)

    def test_rejects_bad_input(self) -> None:
        with pytest.raises(ValueError, match="non-empty"):
            Isotonic.fit([], [])
        with pytest.raises(ValueError, match="equal-length"):
            Isotonic.fit([1, 2], [1])


class TestPlatt:
    def test_recovers_a_calibrated_map(self) -> None:
        gen = np.random.default_rng(0)
        conf = gen.uniform(0.55, 0.99, 5000)
        correct = gen.random(5000) < conf - 0.2
        platt = Platt.fit(conf.tolist(), correct.tolist())
        after = platt.predict(conf.tolist())
        assert ece(after.tolist(), correct.tolist()) < 0.03
        assert ece(conf.tolist(), correct.tolist()) > 0.15

    def test_separable_data_does_not_overflow(self) -> None:
        conf = [0.6] * 20 + [0.99] * 20
        correct = [False] * 20 + [True] * 20
        p = Platt.fit(conf, correct).predict(conf)
        assert np.all(np.isfinite(p))
        assert p[0] < 0.2 < 0.8 < p[-1]

    def test_bunched_overconfidence_does_not_diverge(self) -> None:
        # Confidences bunched near 1 with coin-flip accuracy make the Hessian nearly
        # singular; undamped Newton steps overshoot to a log loss near 7. A fit can
        # always do as well as predicting the base rate.
        gen = np.random.default_rng(1)
        conf = gen.uniform(0.95, 0.999, 200).tolist()
        correct = (gen.random(200) < 0.45).tolist()
        p = Platt.fit(conf, correct).predict(conf).tolist()
        base = log_loss([float(np.mean(correct))] * len(correct), correct)
        assert log_loss(p, correct) <= base + 1e-6


class TestReliability:
    def test_bins_and_ece(self) -> None:
        conf = [0.95] * 10 + [0.55] * 10
        correct = [True] * 5 + [False] * 5 + [True] * 5 + [False] * 5
        bins = reliability(conf, correct)
        assert [(b.n, b.accuracy) for b in bins] == [(10, 0.5), (10, 0.5)]
        assert ece(conf, correct) == pytest.approx(0.5 * 0.45 + 0.5 * 0.05)

    def test_confidence_one_lands_in_the_last_bin(self) -> None:
        assert reliability([1.0], [True])[0].upper == 1.0

    def test_empty(self) -> None:
        assert np.isnan(ece([], []))

    def test_log_loss(self) -> None:
        assert log_loss([0.5, 0.5], [True, False]) == pytest.approx(np.log(2))


class TestConfidenceMap:
    def test_needs_data_and_both_outcomes(self) -> None:
        assert ConfidenceMap.fit([0.9] * 10, [True] * 10).method == "none"
        assert ConfidenceMap.fit([0.9] * 40, [True] * 40).method == "none"
        assert ConfidenceMap.fit([0.9], [True]).apply([0.7]) == [0.7]

    def test_picks_the_lower_log_loss(self) -> None:
        gen = np.random.default_rng(3)
        conf = gen.uniform(0.5, 1.0, 400)
        correct = (gen.random(400) < conf - 0.3).tolist()
        m = ConfidenceMap.fit(conf.tolist(), correct)
        assert m.method in {"isotonic", "platt"}
        assert m.fit_log_loss[m.method] == min(m.fit_log_loss.values())
        assert all(0 <= v <= 1 for v in m.apply([0.5, 0.75, 1.0]))


@pytest.mark.parametrize(
    ("value", "score"), [(-1.0, 0), (0.49, 0), (0.5, 1), (1.49, 1), (1.5, 2), (9.0, 2)]
)
def test_round_score(value: float, score: int) -> None:
    assert round_score(value) == score
