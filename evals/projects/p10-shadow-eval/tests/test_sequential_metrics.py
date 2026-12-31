from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from shadow_eval.calibration import (
    CalibrationSpec,
    load_calibration,
    run_calibration,
    save_calibration,
)
from shadow_eval.metrics import (
    MetricMonitor,
    MonitorConfigSet,
    exceedance_x,
    paired_x,
)
from shadow_eval.sequential import (
    MSPRT,
    BettingTest,
    EBConfidenceSequence,
    NaivePeekingTest,
    betting_first_rejection,
    eb_cs_bounds,
    fixed_horizon_rejection,
    msprt_first_rejection,
    naive_first_rejection,
)


def _paired(n: int, p_loss: float, p_win: float, seed: int, reps: int = 1) -> np.ndarray:
    u = np.random.default_rng(seed).random((reps, n))
    return np.where(u < p_loss, 0.0, np.where(u < p_loss + p_win, 1.0, 0.5))


class TestBettingTest:
    def test_rejects_a_clear_regression(self) -> None:
        t = BettingTest(m0=0.5, alternative="less", alpha=0.02)
        for x in _paired(3000, 0.08, 0.02, seed=1)[0]:
            t.update(float(x))
        assert t.rejected_at is not None
        assert t.rejected_at < 3000
        assert t.p_value <= 0.02
        assert t.e_value > 0

    def test_does_not_reject_an_improvement(self) -> None:
        t = BettingTest(m0=0.5, alternative="less", alpha=0.02)
        for x in _paired(3000, 0.02, 0.08, seed=2)[0]:
            t.update(float(x))
        assert t.rejected_at is None
        # betting against the null only when the data points that way: wealth stays ≤ 1
        assert t.max_log_wealth == pytest.approx(0.0, abs=0.05)

    def test_greater_alternative(self) -> None:
        t = BettingTest(m0=0.5, alternative="greater", alpha=0.01)
        gen = np.random.default_rng(3)
        for _ in range(500):
            t.update(float(gen.random() < 0.7))
        assert t.rejected_at is not None

    def test_bet_is_bounded(self) -> None:
        t = BettingTest(m0=0.5, alternative="less", alpha=0.05)
        for _ in range(200):
            t.update(0.0)
            assert 0.0 <= t.bet() <= 0.5 / 0.5 + 1e-12
        assert math.isfinite(t.log_wealth)

    def test_validation(self) -> None:
        with pytest.raises(ValueError, match="alpha"):
            BettingTest(m0=0.5, alternative="less", alpha=1.0)
        with pytest.raises(ValueError, match="m0"):
            BettingTest(m0=0.0, alternative="less", alpha=0.05)
        with pytest.raises(ValueError, match="c must"):
            BettingTest(m0=0.5, alternative="less", alpha=0.05, c=0.0)
        t = BettingTest(m0=0.5, alternative="less", alpha=0.05)
        with pytest.raises(ValueError, match="outside"):
            t.update(1.5)

    @settings(max_examples=40, deadline=None)
    @given(st.lists(st.sampled_from([0.0, 0.5, 1.0]), min_size=1, max_size=300))
    def test_wealth_never_negative(self, xs: list[float]) -> None:
        t = BettingTest(m0=0.5, alternative="less", alpha=0.05)
        for x in xs:
            t.update(x)
        assert t.e_value > 0
        assert 0 < t.p_value <= 1

    def test_false_alarm_rate_under_null(self) -> None:
        """Anytime validity: over many null streams, at most α ever reject."""
        x = _paired(2000, 0.03, 0.03, seed=11, reps=600)
        first = betting_first_rejection(x, m0=0.5, alternative="less", alpha=0.05)
        assert (first > 0).mean() <= 0.05


class TestConfidenceSequence:
    def test_covers_and_shrinks(self) -> None:
        cs = EBConfidenceSequence(alpha=0.05)
        gen = np.random.default_rng(5)
        widths = []
        for t in range(1, 4001):
            cs.update(float(gen.random() < 0.3))
            if t in (100, 1000, 4000):
                widths.append(cs.upper - cs.lower)
        assert cs.lower <= 0.3 <= cs.upper
        assert widths[0] > widths[1] > widths[2]
        assert 0.0 <= cs.lower <= cs.mean <= cs.upper <= 1.0

    def test_time_uniform_coverage(self) -> None:
        x = (np.random.default_rng(9).random((300, 1500)) < 0.4).astype(float)
        lo, hi = eb_cs_bounds(x, alpha=0.05)
        ever_missed = ((lo > 0.4) | (hi < 0.4)).any(axis=1)
        assert ever_missed.mean() <= 0.05

    def test_validation(self) -> None:
        with pytest.raises(ValueError, match="alpha"):
            EBConfidenceSequence(alpha=0.0)
        with pytest.raises(ValueError, match="outside"):
            EBConfidenceSequence(alpha=0.1).update(-0.1)


class TestVectorisedAgreement:
    def test_streaming_equals_vectorised(self) -> None:
        x = _paired(1500, 0.06, 0.03, seed=13, reps=12)
        vec_bet = betting_first_rejection(x, m0=0.5, alternative="less", alpha=0.02)
        vec_ms = msprt_first_rejection(x, m0=0.5, alternative="less", alpha=0.02)
        vec_nv = naive_first_rejection(x, m0=0.5, alternative="less", alpha=0.02, look_every=50)
        lo, hi = eb_cs_bounds(x, alpha=0.02)
        for r in range(x.shape[0]):
            bet = BettingTest(m0=0.5, alternative="less", alpha=0.02)
            ms = MSPRT(m0=0.5, alternative="less", alpha=0.02)
            nv = NaivePeekingTest(m0=0.5, alternative="less", alpha=0.02, look_every=50)
            cs = EBConfidenceSequence(alpha=0.02)
            for v in x[r]:
                bet.update(float(v))
                ms.update(float(v))
                nv.update(float(v))
                cs.update(float(v))
            assert (bet.rejected_at or 0) == vec_bet[r]
            assert (ms.rejected_at or 0) == vec_ms[r]
            assert (nv.rejected_at or 0) == vec_nv[r]
            assert cs.lower == pytest.approx(lo[r, -1], abs=1e-9)
            assert cs.upper == pytest.approx(hi[r, -1], abs=1e-9)

    def test_fixed_horizon_only_at_the_end(self) -> None:
        x = _paired(800, 0.1, 0.0, seed=1, reps=5)
        out = fixed_horizon_rejection(x, m0=0.5, alternative="less", alpha=0.02)
        assert set(out.tolist()) <= {0, 800}
        assert (out == 800).all()


class TestCalibration:
    def test_naive_peeking_inflates_betting_does_not(self, tmp_path: Path) -> None:
        spec = CalibrationSpec(replicates=300, n_pairs=3000, seed=3)
        result = run_calibration(spec)
        by = {m.method: m for m in result.methods}
        assert set(by) == {"betting", "msprt", "naive_peeking", "fixed_horizon"}
        assert by["betting"].false_alarm.value <= spec.alpha + 0.01
        assert by["naive_peeking"].false_alarm.value > by["betting"].false_alarm.value
        assert by["betting"].detection.value > 0.9
        assert by["betting"].median_pairs_to_detect is not None
        assert "betting" in result.curves
        assert "betting:reg" in result.curves
        assert result.id.startswith("sc-")
        save_calibration(result, tmp_path)
        loaded = load_calibration(tmp_path)
        assert loaded is not None
        assert loaded.id == result.id

    def test_spec_validation(self) -> None:
        with pytest.raises(ValueError, match="p_loss"):
            CalibrationSpec(p_loss=0.6, p_win=0.5)
        assert CalibrationSpec(p_loss=0.1, p_win=0.04).effect == pytest.approx(-0.06)


class TestMetrics:
    def test_alpha_split_sums_to_family(self) -> None:
        cfg = MonitorConfigSet()
        assert cfg.family_alpha == pytest.approx(0.05)
        metrics = [c.metric for c in cfg.configs()]
        assert metrics == ["quality", "judge", "errors", "latency", "cost"]
        assert "judge" not in [c.metric for c in cfg.configs(judge_enabled=False)]

    def test_shapes(self) -> None:
        q, *_, lat, _ = MonitorConfigSet(quality_margin=0.02).configs()
        assert q.m0 == pytest.approx(0.49)
        assert q.alternative == "less"
        assert lat.m0 == 0.5
        assert lat.alternative == "greater"

    def test_encodings(self) -> None:
        assert paired_x(True, True) == 0.5
        assert paired_x(False, True) == 0.0
        assert paired_x(True, False) == 1.0
        assert exceedance_x(111.0, 100.0, 0.1) == 1.0
        assert exceedance_x(110.0, 100.0, 0.1) == 0.0
        assert exceedance_x(1.0, 0.0, 0.1) == 1.0
        assert exceedance_x(0.0, 0.0, 0.1) == 0.0

    def test_monitor_alerts_on_regression(self) -> None:
        cfg = MonitorConfigSet().configs()[0]
        mon = MetricMonitor(cfg, max_points=50)
        events = [mon.update(float(v)) for v in _paired(5000, 0.08, 0.02, seed=4)[0]]
        assert events.count("alert") == 1
        st_ = mon.state()
        assert st_.status == "alert"
        assert st_.alert_at is not None
        assert st_.estimate is not None
        assert st_.estimate < 0
        assert len(st_.history) <= 51
        assert any(p.n == st_.alert_at for p in st_.history)
        ns = [p.n for p in st_.history]
        assert ns == sorted(ns)

    def test_monitor_declares_safe_on_improvement(self) -> None:
        cfg = MonitorConfigSet().configs()[0]
        mon = MetricMonitor(cfg)
        for v in _paired(5000, 0.01, 0.05, seed=6)[0]:
            mon.update(float(v))
        assert mon.status == "safe"
        assert mon.alert_at is None

    def test_tolerance_metric_on_slower_candidate(self) -> None:
        cfg = next(c for c in MonitorConfigSet().configs() if c.metric == "latency")
        mon = MetricMonitor(cfg)
        gen = np.random.default_rng(8)
        for _ in range(400):
            prod = gen.lognormal(8, 0.3)
            mon.update(exceedance_x(prod * 1.4 * gen.lognormal(0, 0.1), prod, cfg.tolerance))
        assert mon.status == "alert"

    def test_empty_state(self) -> None:
        mon = MetricMonitor(MonitorConfigSet().configs()[0])
        st_ = mon.state()
        assert st_.n == 0
        assert st_.estimate is None
        assert st_.status == "monitoring"
