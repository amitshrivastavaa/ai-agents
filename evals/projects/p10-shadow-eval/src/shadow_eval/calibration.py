"""Calibration study: false alarms under A/A and detection power, per testing method.

An end-to-end experiment is one realisation; whether a method keeps its
false-alarm promise is a statement about *many*. The sequential tests only
ever see the stream of paired quality outcomes ``x ∈ {0, ½, 1}`` (shadow
worse, tie, shadow better), so the study simulates that stream directly —
thousands of replicates in seconds — with outcome probabilities *measured*
on end-to-end experiments through the real agent:

* **A/A** — both arms the same version: P(shadow worse) = P(shadow better) = q,
  where q is the measured per-side discordance of an A/A experiment.
* **Regression** — P(worse), P(better) as measured on the regressed candidate.

Every method then runs on the *same* replicate streams:

=================  =========================  ==================================
method             anytime-valid?             what it shows
=================  =========================  ==================================
betting e-process  yes, exactly               the monitor this project alerts with
mSPRT              asymptotically             the common industry default
naive peeking      no                         a z-test re-run every ``look_every``
fixed horizon      yes, at one n only         valid, but cannot stop early
=================  =========================  ==================================

The false-alarm rate is reported with a Wilson interval; detection is the
share of regression replicates that alarm within the pair budget, with the
median and 90th percentile pairs-to-detection.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from evalkit.hashing import derive_seed, stable_hash
from evalkit.schemas.run import Estimate
from evalkit.stats.intervals import wilson_interval
from shadow_eval.experiment import ShadowExperiment
from shadow_eval.sequential import (
    betting_first_rejection,
    fixed_horizon_rejection,
    msprt_first_rejection,
    naive_first_rejection,
)

Method = Literal["betting", "msprt", "naive_peeking", "fixed_horizon"]
METHOD_LABELS: dict[str, str] = {
    "betting": "Betting e-process (this project)",
    "msprt": "Mixture SPRT",
    "naive_peeking": "Naive peeking (z-test every look)",
    "fixed_horizon": "Fixed-horizon z-test",
}
ANYTIME_VALID: dict[str, str] = {
    "betting": "exact",
    "msprt": "asymptotic",
    "naive_peeking": "no",
    "fixed_horizon": "single look",
}

# Measured on the default experiments (100,000 synthetic requests, 5% of sessions,
# seed 7): A/A had 145 wins and 151 losses in 4,776 pairs; the 3-point regression
# had 138 wins and 279 losses in 4,776 pairs.
DEFAULT_Q_AA = (145 + 151) / 2 / 4776
DEFAULT_P_LOSS = 279 / 4776
DEFAULT_P_WIN = 138 / 4776


class CalibrationSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    q_aa: float = Field(default=DEFAULT_Q_AA, gt=0, lt=0.5)
    p_loss: float = Field(default=DEFAULT_P_LOSS, ge=0, lt=1)
    p_win: float = Field(default=DEFAULT_P_WIN, ge=0, lt=1)
    n_pairs: int = Field(default=5000, ge=100, le=50_000)
    replicates: int = Field(default=1000, ge=50, le=20_000)
    alpha: float = Field(default=0.02, gt=0, lt=1)
    look_every: int = Field(default=50, ge=1)
    msprt_tau: float = Field(default=0.025, gt=0)
    seed: int = 7
    source: str = "defaults (measured on the default experiments)"

    @model_validator(mode="after")
    def _probs(self) -> CalibrationSpec:
        if self.p_loss + self.p_win >= 1:
            raise ValueError("p_loss + p_win must be < 1")
        return self

    @property
    def effect(self) -> float:
        """True Δ (shadow − production pass rate) in the regression scenario."""
        return self.p_win - self.p_loss


class MethodResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    method: Method
    label: str
    anytime_valid: str
    false_alarm: Estimate
    detection: Estimate
    median_pairs_to_detect: float | None
    p90_pairs_to_detect: float | None
    false_alarm_within_alpha: bool
    """The false-alarm rate is consistent with α: its 95% interval reaches down to α or
    below. (A point estimate a little above α is replicate noise; an interval entirely
    above α is a real violation, as with naive peeking.)"""


class CalibrationResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    spec: CalibrationSpec
    created_at: datetime
    duration_s: float
    methods: list[MethodResult]
    curves: dict[str, list[list[float]]]
    """``method`` → [(pairs, share of A/A replicates alarmed so far)];
    ``method:reg`` → the same under the regression."""


def _streams(n_reps: int, n: int, p_loss: float, p_win: float, seed: int, tag: str) -> np.ndarray:
    gen = np.random.default_rng(derive_seed(seed, "calibration", tag))
    u = gen.random((n_reps, n))
    x = np.full((n_reps, n), 0.5)
    x[u < p_loss] = 0.0
    x[(u >= p_loss) & (u < p_loss + p_win)] = 1.0
    return x


def _run_method(method: Method, x: np.ndarray, spec: CalibrationSpec) -> np.ndarray:
    if method == "betting":
        return betting_first_rejection(x, m0=0.5, alternative="less", alpha=spec.alpha)
    if method == "msprt":
        return msprt_first_rejection(
            x, m0=0.5, alternative="less", alpha=spec.alpha, tau=spec.msprt_tau
        )
    if method == "naive_peeking":
        return naive_first_rejection(
            x, m0=0.5, alternative="less", alpha=spec.alpha, look_every=spec.look_every
        )
    return fixed_horizon_rejection(x, m0=0.5, alternative="less", alpha=spec.alpha)


def _curve(first: np.ndarray, n: int, points: int = 60) -> list[list[float]]:
    grid = sorted({int(v) for v in np.unique(np.linspace(1, n, points).round())})
    hits = np.sort(first[first > 0])
    total = len(first)
    return [[float(t), float(np.searchsorted(hits, t, side="right")) / total] for t in grid]


def run_calibration(spec: CalibrationSpec) -> CalibrationResult:
    started = time.perf_counter()
    aa = _streams(spec.replicates, spec.n_pairs, spec.q_aa, spec.q_aa, spec.seed, "aa")
    h1 = _streams(spec.replicates, spec.n_pairs, spec.p_loss, spec.p_win, spec.seed, "h1")
    methods: list[MethodResult] = []
    curves: dict[str, list[list[float]]] = {}
    order: tuple[Method, ...] = ("betting", "msprt", "naive_peeking", "fixed_horizon")
    for method in order:
        fa = _run_method(method, aa, spec)
        det = _run_method(method, h1, spec)
        fa_est = wilson_interval(int((fa > 0).sum()), spec.replicates)
        det_est = wilson_interval(int((det > 0).sum()), spec.replicates)
        hit = det[det > 0]
        methods.append(
            MethodResult(
                method=method,
                label=METHOD_LABELS[method],
                anytime_valid=ANYTIME_VALID[method],
                false_alarm=fa_est,
                detection=det_est,
                median_pairs_to_detect=float(np.median(hit)) if hit.size else None,
                p90_pairs_to_detect=float(np.percentile(hit, 90)) if hit.size else None,
                false_alarm_within_alpha=fa_est.lower <= spec.alpha,
            )
        )
        curves[method] = _curve(fa, spec.n_pairs)
        curves[f"{method}:reg"] = _curve(det, spec.n_pairs)
    return CalibrationResult(
        id="sc-" + stable_hash(spec.model_dump(mode="json"), length=12),
        spec=spec,
        created_at=datetime.now(UTC),
        duration_s=round(time.perf_counter() - started, 3),
        methods=methods,
        curves=curves,
    )


def spec_from_experiments(
    aa: ShadowExperiment | None, regression: ShadowExperiment | None, **overrides: object
) -> CalibrationSpec:
    """Calibration inputs measured on stored experiments (A/A and regression)."""
    values: dict[str, object] = {}
    sources: list[str] = []
    if aa is not None:
        g = max(1, aa.outcomes["win"] + aa.outcomes["loss"] + aa.outcomes["tie"])
        values["q_aa"] = max(1e-6, (aa.outcomes["win"] + aa.outcomes["loss"]) / 2 / g)
        sources.append(f"A/A {aa.id}")
    if regression is not None:
        g = max(1, sum(regression.outcomes[k] for k in ("win", "loss", "tie")))
        values["p_loss"] = regression.outcomes["loss"] / g
        values["p_win"] = regression.outcomes["win"] / g
        sources.append(f"regression {regression.id}")
    if sources:
        values["source"] = "measured on " + ", ".join(sources)
    values.update(overrides)
    return CalibrationSpec.model_validate(values)


def calibration_path(data_dir: Path) -> Path:
    return data_dir / "shadow" / "calibration.json"


def save_calibration(result: CalibrationResult, data_dir: Path) -> Path:
    path = calibration_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(result.model_dump_json(), encoding="utf-8")
    tmp.replace(path)
    return path


def load_calibration(data_dir: Path) -> CalibrationResult | None:
    path = calibration_path(data_dir)
    if not path.is_file():
        return None
    return CalibrationResult.model_validate_json(path.read_bytes())
