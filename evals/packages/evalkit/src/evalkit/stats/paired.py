"""Paired comparisons between two runs over the same cases."""

from __future__ import annotations

from collections.abc import Sequence
from math import comb

import numpy as np
from pydantic import BaseModel, ConfigDict


class McNemarResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    only_a: int
    """Cases A passed and B failed."""
    only_b: int
    """Cases B passed and A failed."""
    p_value: float


class PairedDelta(BaseModel):
    model_config = ConfigDict(frozen=True)

    delta: float
    """mean(b) - mean(a)."""
    lower: float
    upper: float
    p_value: float
    """Two-sided bootstrap p-value for H0: delta == 0."""
    n: int


def mcnemar_exact(a: Sequence[bool], b: Sequence[bool]) -> McNemarResult:
    """Exact (binomial) McNemar test on paired pass/fail outcomes."""
    if len(a) != len(b):
        raise ValueError("paired samples must have equal length")
    only_a = sum(1 for x, y in zip(a, b, strict=True) if x and not y)
    only_b = sum(1 for x, y in zip(a, b, strict=True) if y and not x)
    n = only_a + only_b
    if n == 0:
        return McNemarResult(only_a=0, only_b=0, p_value=1.0)
    k = min(only_a, only_b)
    tail = sum(comb(n, i) for i in range(k + 1)) / 2**n
    return McNemarResult(only_a=only_a, only_b=only_b, p_value=min(1.0, 2.0 * tail))


def paired_bootstrap_delta(
    a: Sequence[float],
    b: Sequence[float],
    *,
    confidence: float = 0.95,
    n_resamples: int = 10_000,
    seed: int = 0,
) -> PairedDelta:
    """Bootstrap CI and p-value for the mean paired difference ``b - a``."""
    if len(a) != len(b):
        raise ValueError("paired samples must have equal length")
    diffs = np.asarray(b, dtype=float) - np.asarray(a, dtype=float)
    n = int(diffs.size)
    if n == 0:
        return PairedDelta(delta=0.0, lower=0.0, upper=0.0, p_value=1.0, n=0)
    gen = np.random.default_rng(seed)
    idx = gen.integers(0, n, size=(n_resamples, n))
    means = diffs[idx].mean(axis=1)
    alpha = (1.0 - confidence) / 2.0
    lo, hi = np.quantile(means, [alpha, 1.0 - alpha])
    point = float(diffs.mean())
    # Shift the bootstrap distribution to H0 (mean 0) and count as-extreme draws.
    centred = means - point
    p = float((np.abs(centred) >= abs(point)).mean()) if point != 0 else 1.0
    return PairedDelta(delta=point, lower=float(lo), upper=float(hi), p_value=p, n=n)
