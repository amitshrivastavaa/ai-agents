"""Confidence intervals."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from statistics import NormalDist

import numpy as np

from evalkit.schemas.run import Estimate


def _z(confidence: float) -> float:
    if not 0.0 < confidence < 1.0:
        raise ValueError("confidence must be in (0, 1)")
    return NormalDist().inv_cdf(0.5 + confidence / 2.0)


def wilson_interval(successes: int, n: int, confidence: float = 0.95) -> Estimate:
    """Wilson score interval for a binomial proportion."""
    if n < 0 or successes < 0 or successes > n:
        raise ValueError(f"invalid counts: successes={successes}, n={n}")
    if n == 0:
        return Estimate(value=0.0, lower=0.0, upper=1.0, n=0, confidence=confidence)
    z = _z(confidence)
    p = successes / n
    denom = 1.0 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = (z / denom) * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    # Clamp so floating-point error can never put the point outside its own
    # interval; the bounds are exact at the extremes (k=0 → 0, k=n → 1).
    lower = 0.0 if successes == 0 else min(p, max(0.0, centre - half))
    upper = 1.0 if successes == n else max(p, min(1.0, centre + half))
    return Estimate(
        value=p,
        lower=lower,
        upper=upper,
        n=n,
        confidence=confidence,
        method="wilson",
    )


def bootstrap_ci(
    values: Sequence[float],
    *,
    statistic: Callable[[np.ndarray], float] = lambda a: float(np.mean(a)),
    confidence: float = 0.95,
    n_resamples: int = 10_000,
    seed: int = 0,
) -> Estimate:
    """Percentile bootstrap CI for an arbitrary statistic (deterministic given ``seed``)."""
    arr = np.asarray(values, dtype=float)
    if arr.size == 0:
        return Estimate(
            value=0.0, lower=0.0, upper=0.0, n=0, confidence=confidence, method="bootstrap"
        )
    point = statistic(arr)
    gen = np.random.default_rng(seed)
    idx = gen.integers(0, arr.size, size=(n_resamples, arr.size))
    stats = np.apply_along_axis(statistic, 1, arr[idx])
    alpha = (1.0 - confidence) / 2.0
    lo, hi = np.quantile(stats, [alpha, 1.0 - alpha])
    return Estimate(
        value=float(point),
        lower=float(lo),
        upper=float(hi),
        n=int(arr.size),
        confidence=confidence,
        method="bootstrap",
    )
