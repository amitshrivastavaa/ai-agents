"""Calibration: map judge outputs onto what the experts would say.

Two things are calibrated, both fitted on the **calibration** split only and
reported on the **test** split:

* **Scores.** :class:`Isotonic` (pool-adjacent-violators) maps a judge's score,
  after the bias corrections of :mod:`judge_panel.debias`, to the expected
  expert score. It is monotone: a higher judge score never maps lower. It
  removes leniency and strictness, and the pull that rounding to a 3-point scale
  puts on a judge's errors.
* **Confidence.** A judge's stated confidence should be the probability that
  the experts agree with it. :func:`ece` (expected calibration error, equal-width
  bins weighted by count) measures the gap; isotonic and Platt (logistic on the
  log-odds of the stated confidence) maps close it. The better of the two on the
  calibration split's log-loss is kept.

Agreement statistics (weighted Cohen's κ, Krippendorff's α) come from Project
08's :mod:`disagreement_miner.agreement`, which is checked against published
worked examples.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Literal

import numpy as np
from pydantic import Field

from evalkit.schemas._base import Contract


class Isotonic(Contract):
    """A fitted non-decreasing step function, interpolated linearly between knots."""

    x: list[float]
    y: list[float]

    @classmethod
    def fit(
        cls, x: Sequence[float], y: Sequence[float], w: Sequence[float] | None = None
    ) -> Isotonic:
        if len(x) != len(y) or not x:
            raise ValueError("isotonic fit needs equal-length, non-empty x and y")
        xs = np.asarray(x, dtype=float)
        ys = np.asarray(y, dtype=float)
        ws = np.ones_like(xs) if w is None else np.asarray(w, dtype=float)
        order = np.lexsort((ys, xs))
        xs, ys, ws = xs[order], ys[order], ws[order]
        # Merge tied x values first: one block per distinct x.
        ux, inv = np.unique(xs, return_inverse=True)
        bw = np.bincount(inv, weights=ws)
        by = np.bincount(inv, weights=ws * ys) / bw
        # Pool adjacent violators.
        vals: list[float] = []
        wts: list[float] = []
        lens: list[int] = []
        for yv, wv in zip(by, bw, strict=True):
            vals.append(float(yv))
            wts.append(float(wv))
            lens.append(1)
            while len(vals) > 1 and vals[-2] > vals[-1]:
                w2 = wts[-2] + wts[-1]
                v2 = (vals[-2] * wts[-2] + vals[-1] * wts[-1]) / w2
                n2 = lens[-2] + lens[-1]
                vals[-2:], wts[-2:], lens[-2:] = [v2], [w2], [n2]
        fitted: list[float] = []
        for v, n in zip(vals, lens, strict=True):
            fitted.extend([v] * n)
        return cls(x=[float(v) for v in ux], y=fitted)

    def predict(self, x: float | Sequence[float]) -> np.ndarray:
        return np.asarray(np.interp(np.asarray(x, dtype=float), self.x, self.y))


def _logit(p: np.ndarray) -> np.ndarray:
    p = np.clip(p, 1e-4, 1 - 1e-4)
    return np.asarray(np.log(p / (1 - p)))


def _sigmoid(x: np.ndarray) -> np.ndarray:
    return np.asarray(1 / (1 + np.exp(-np.clip(x, -40.0, 40.0))))


class Platt(Contract):
    """``P(correct) = σ(a · logit(confidence) + b)``, fitted by Newton's method."""

    a: float
    b: float

    @classmethod
    def fit(cls, conf: Sequence[float], correct: Sequence[bool]) -> Platt:
        z = _logit(np.asarray(conf, dtype=float))
        t = np.asarray(correct, dtype=float)
        if z.size == 0:
            raise ValueError("Platt fit needs data")
        # Platt's smoothed targets avoid infinite weights on separable data.
        n_pos, n_neg = t.sum(), t.size - t.sum()
        t = np.where(t > 0.5, (n_pos + 1) / (n_pos + 2), 1 / (n_neg + 2))

        def loss(a: float, b: float) -> float:
            p = np.clip(_sigmoid(a * z + b), 1e-12, 1 - 1e-12)
            return float(-np.sum(t * np.log(p) + (1 - t) * np.log(1 - p)))

        # Newton's method with step halving: a full step can overshoot when the
        # Hessian is nearly singular (confidences bunched together), so a step is
        # only taken once it lowers the loss.
        a, b = 1.0, 0.0
        current = loss(a, b)
        for _ in range(100):
            p = _sigmoid(a * z + b)
            g = np.array([np.sum((p - t) * z), np.sum(p - t)])
            s = p * (1 - p) + 1e-9
            h = np.array([[np.sum(s * z * z), np.sum(s * z)], [np.sum(s * z), np.sum(s)]])
            h += np.eye(2) * 1e-9
            step = np.linalg.solve(h, g)
            scale = 1.0
            while scale > 1e-8:
                na, nb = a - scale * float(step[0]), b - scale * float(step[1])
                trial = loss(na, nb)
                if trial <= current:
                    break
                scale /= 2
            else:
                break
            moved = scale * float(np.abs(step).max())
            a, b, current = na, nb, trial
            if moved < 1e-10:
                break
        return cls(a=a, b=b)

    def predict(self, conf: float | Sequence[float]) -> np.ndarray:
        z = _logit(np.asarray(conf, dtype=float))
        return _sigmoid(self.a * z + self.b)


class ReliabilityBin(Contract):
    lower: float
    upper: float
    n: int
    mean_confidence: float
    accuracy: float


def reliability(
    conf: Sequence[float], correct: Sequence[bool], bins: int = 10
) -> list[ReliabilityBin]:
    c = np.asarray(conf, dtype=float)
    t = np.asarray(correct, dtype=float)
    out: list[ReliabilityBin] = []
    edges = np.linspace(0.0, 1.0, bins + 1)
    for k in range(bins):
        lo, hi = edges[k], edges[k + 1]
        mask = (c >= lo) & ((c < hi) if k < bins - 1 else (c <= hi))
        n = int(mask.sum())
        if n:
            out.append(
                ReliabilityBin(
                    lower=float(lo),
                    upper=float(hi),
                    n=n,
                    mean_confidence=float(c[mask].mean()),
                    accuracy=float(t[mask].mean()),
                )
            )
    return out


def ece(conf: Sequence[float], correct: Sequence[bool], bins: int = 10) -> float:
    """Expected calibration error: Σ (n_bin / n) · |accuracy − mean confidence|."""
    n = len(conf)
    if n == 0:
        return float("nan")
    return float(
        sum(b.n / n * abs(b.accuracy - b.mean_confidence) for b in reliability(conf, correct, bins))
    )


def log_loss(p: Sequence[float], correct: Sequence[bool]) -> float:
    pp = np.clip(np.asarray(p, dtype=float), 1e-6, 1 - 1e-6)
    t = np.asarray(correct, dtype=float)
    return float(-np.mean(t * np.log(pp) + (1 - t) * np.log(1 - pp)))


class ConfidenceMap(Contract):
    """The confidence calibrator kept for one judge, with both candidates' fit quality."""

    method: Literal["isotonic", "platt", "none"]
    isotonic: Isotonic | None = None
    platt: Platt | None = None
    fit_log_loss: dict[str, float] = Field(default_factory=dict)

    @classmethod
    def fit(cls, conf: Sequence[float], correct: Sequence[bool]) -> ConfidenceMap:
        if len(conf) < 20 or len(set(correct)) < 2:
            return cls(method="none")
        iso = Isotonic.fit(conf, [1.0 if c else 0.0 for c in correct])
        platt = Platt.fit(conf, correct)
        losses = {
            "isotonic": log_loss(iso.predict(conf).tolist(), correct),
            "platt": log_loss(platt.predict(conf).tolist(), correct),
        }
        method: Literal["isotonic", "platt"] = (
            "isotonic" if losses["isotonic"] <= losses["platt"] else "platt"
        )
        return cls(method=method, isotonic=iso, platt=platt, fit_log_loss=losses)

    def apply(self, conf: Sequence[float]) -> list[float]:
        if self.method == "isotonic" and self.isotonic is not None:
            return [float(v) for v in self.isotonic.predict(conf)]
        if self.method == "platt" and self.platt is not None:
            return [float(v) for v in self.platt.predict(conf)]
        return [float(v) for v in conf]


def round_score(v: float) -> int:
    """Nearest point of the 0/1/2 scale (halves round up, as ``meets`` needs a clear case)."""
    return int(min(2, max(0, math.floor(v + 0.5))))
