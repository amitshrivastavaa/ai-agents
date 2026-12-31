"""Agreement statistics for ordinal labels, with bootstrap intervals.

- :func:`cohen_kappa`: two raters (judge vs human consensus), unweighted or
  linear/quadratic weighted. The scale is ordinal, so the headline is
  quadratic-weighted κ: mixing up ``partial`` and ``meets`` costs less than
  mixing up ``fail`` and ``meets``.
- :func:`fleiss_kappa`: many raters, the same number per item.
- :func:`krippendorff_alpha`: many raters, any number per item, missing
  values allowed; nominal, ordinal or interval distances. This is the
  inter-human agreement, the measure of how consistent the task itself is:
  a judge compared with one person should not be expected to agree more
  than people do with each other (compared with a majority it can, since
  the majority averages out each person's noise).

Every statistic is checked against published worked examples in the tests.
Intervals are percentile bootstraps over items with a fixed seed;
:func:`paired_kappa_delta` resamples the same items for both rubrics, so a
lift is measured on paired data.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

import numpy as np

from evalkit.schemas.run import Estimate

Weights = Literal["none", "linear", "quadratic"]
Level = Literal["nominal", "ordinal", "interval"]
K = 3  # the 0/1/2 scale


def _weights(k: int, weights: Weights) -> np.ndarray:
    i, j = np.meshgrid(np.arange(k), np.arange(k), indexing="ij")
    out: np.ndarray
    if weights == "none":
        out = (i != j).astype(float)
    else:
        d = np.abs(i - j) / (k - 1)
        out = d if weights == "linear" else d**2
    return out


def _kappa_from_counts(counts: np.ndarray, w: np.ndarray) -> np.ndarray:
    """κ for one (k,k) or a batch (r,k,k) of confusion-count matrices."""
    counts = np.asarray(counts, dtype=float)
    n = counts.sum(axis=(-2, -1), keepdims=True)
    p = np.divide(counts, n, out=np.zeros_like(counts), where=n > 0)
    expected = p.sum(axis=-1, keepdims=True) * p.sum(axis=-2, keepdims=True)
    obs = (w * p).sum(axis=(-2, -1))
    exp = (w * expected).sum(axis=(-2, -1))
    with np.errstate(divide="ignore", invalid="ignore"):
        kappa = 1.0 - obs / exp
    # No expected disagreement (one category used by both): perfect if they also agree.
    return np.where(exp > 0, kappa, np.where(obs == 0, 1.0, 0.0))


def confusion(a: Sequence[int], b: Sequence[int], k: int = K) -> np.ndarray:
    cm = np.zeros((k, k), dtype=int)
    for x, y in zip(a, b, strict=True):
        cm[x, y] += 1
    return cm


def cohen_kappa(
    a: Sequence[int], b: Sequence[int], weights: Weights = "quadratic", k: int = K
) -> float:
    if len(a) != len(b):
        raise ValueError("paired ratings must have equal length")
    if not a:
        return float("nan")
    return float(_kappa_from_counts(confusion(a, b, k), _weights(k, weights)))


def _resample_counts(a: np.ndarray, b: np.ndarray, idx: np.ndarray, k: int) -> np.ndarray:
    codes = (a * k + b)[idx]  # (r, n)
    return np.stack([(codes == c).sum(axis=1) for c in range(k * k)], axis=1).reshape(-1, k, k)


def _interval(point: float, draws: np.ndarray, n: int, confidence: float) -> Estimate:
    alpha = (1.0 - confidence) / 2.0
    lo, hi = np.quantile(draws, [alpha, 1.0 - alpha])
    return Estimate(
        value=point,
        lower=float(min(lo, point)),
        upper=float(max(hi, point)),
        n=n,
        confidence=confidence,
        method="bootstrap",
    )


def kappa_estimate(
    a: Sequence[int],
    b: Sequence[int],
    weights: Weights = "quadratic",
    *,
    resamples: int = 2000,
    seed: int = 0,
    confidence: float = 0.95,
) -> Estimate | None:
    """Cohen's κ with a percentile bootstrap interval over items."""
    n = len(a)
    if n == 0:
        return None
    x, y = np.asarray(a), np.asarray(b)
    w = _weights(K, weights)
    point = float(_kappa_from_counts(confusion(a, b), w))
    idx = np.random.default_rng(seed).integers(0, n, size=(resamples, n))
    draws = _kappa_from_counts(_resample_counts(x, y, idx, K), w)
    return _interval(point, draws, n, confidence)


class KappaDelta:
    """Paired bootstrap of κ(after) − κ(before) against the same reference."""

    def __init__(self, before: float, after: float, delta: Estimate, p_value: float) -> None:
        self.before = before
        self.after = after
        self.delta = delta
        self.p_value = p_value


def paired_kappa_delta(
    reference: Sequence[int],
    before: Sequence[int],
    after: Sequence[int],
    weights: Weights = "quadratic",
    *,
    resamples: int = 2000,
    seed: int = 0,
    confidence: float = 0.95,
) -> KappaDelta:
    n = len(reference)
    if not (n == len(before) == len(after)):
        raise ValueError("paired ratings must have equal length")
    w = _weights(K, weights)
    r, b0, b1 = np.asarray(reference), np.asarray(before), np.asarray(after)
    k0 = float(_kappa_from_counts(confusion(before, reference), w)) if n else float("nan")
    k1 = float(_kappa_from_counts(confusion(after, reference), w)) if n else float("nan")
    if n == 0:
        est = Estimate(value=0.0, lower=0.0, upper=0.0, n=0, method="bootstrap")
        return KappaDelta(k0, k1, est, 1.0)
    idx = np.random.default_rng(seed).integers(0, n, size=(resamples, n))
    d0 = _kappa_from_counts(_resample_counts(b0, r, idx, K), w)
    d1 = _kappa_from_counts(_resample_counts(b1, r, idx, K), w)
    diffs = d1 - d0
    point = k1 - k0
    centred = diffs - point
    p = float((np.abs(centred) >= abs(point)).mean()) if point != 0 else 1.0
    return KappaDelta(k0, k1, _interval(point, diffs, n, confidence), p)


def fleiss_kappa(counts: Sequence[Sequence[int]]) -> float:
    """Fleiss' κ from an items × categories matrix of rater counts (equal raters per item)."""
    m = np.asarray(counts, dtype=float)
    if m.size == 0:
        return float("nan")
    raters = m.sum(axis=1)
    if not np.all(raters == raters[0]) or raters[0] < 2:
        raise ValueError("Fleiss' kappa needs the same number (≥ 2) of raters per item")
    r = raters[0]
    p_j = m.sum(axis=0) / m.sum()
    p_i = ((m * m).sum(axis=1) - r) / (r * (r - 1))
    p_bar, p_e = p_i.mean(), (p_j * p_j).sum()
    return float((p_bar - p_e) / (1 - p_e)) if p_e < 1 else 1.0


def _coincidences(units: Sequence[Sequence[int | None]], k: int) -> np.ndarray:
    """Per-unit coincidence matrices (u, k, k); units with < 2 values contribute zeros."""
    out = np.zeros((len(units), k, k))
    for u, values in enumerate(units):
        vals = [v for v in values if v is not None]
        m = len(vals)
        if m < 2:
            continue
        for i, c in enumerate(vals):
            for j, d in enumerate(vals):
                if i != j:
                    out[u, c, d] += 1.0 / (m - 1)
    return out


def _delta(k: int, level: Level, marginals: np.ndarray) -> np.ndarray:
    c, d = np.meshgrid(np.arange(k), np.arange(k), indexing="ij")
    out: np.ndarray
    if level == "nominal":
        out = (c != d).astype(float)
    elif level == "interval":
        out = (c - d).astype(float) ** 2
    else:
        # ordinal: squared sum of marginals between c and d, less half the end points
        cum = np.concatenate([[0.0], np.cumsum(marginals)])
        lo, hi = np.minimum(c, d), np.maximum(c, d)
        between = cum[hi + 1] - cum[lo]
        out = (between - (marginals[c] + marginals[d]) / 2.0) ** 2
    return out


def _alpha_from(o: np.ndarray, level: Level) -> np.ndarray:
    """α for one (k,k) or a batch (r,k,k) of coincidence matrices."""
    o = np.asarray(o, dtype=float)
    single = o.ndim == 2
    batch = o[None] if single else o
    out = np.empty(batch.shape[0])
    for b, m in enumerate(batch):
        nc = m.sum(axis=1)
        n = nc.sum()
        if n <= 1:
            out[b] = np.nan
            continue
        d = _delta(m.shape[0], level, nc)
        observed = (m * d).sum()
        expected = (np.outer(nc, nc) * d).sum() / (n - 1)
        out[b] = 1.0 - observed / expected if expected > 0 else 1.0
    return out[0] if single else out


def krippendorff_alpha(
    units: Sequence[Sequence[int | None]], level: Level = "ordinal", k: int | None = None
) -> float:
    """Krippendorff's α. ``units[u]`` holds the values given to unit ``u`` (``None`` = missing)."""
    if k is None:
        k = 1 + max((v for u in units for v in u if v is not None), default=0)
    return float(_alpha_from(_coincidences(units, k).sum(axis=0), level))


def alpha_estimate(
    units: Sequence[Sequence[int | None]],
    level: Level = "ordinal",
    *,
    resamples: int = 1000,
    seed: int = 0,
    confidence: float = 0.95,
) -> Estimate | None:
    per = _coincidences(units, K)
    pairable = int((per.sum(axis=(1, 2)) > 0).sum())
    if pairable == 0:
        return None
    point = float(_alpha_from(per.sum(axis=0), level))
    idx = np.random.default_rng(seed).integers(0, len(units), size=(resamples, len(units)))
    draws = _alpha_from(per[idx].sum(axis=1), level)
    draws = draws[~np.isnan(draws)]
    return _interval(point, draws, pairable, confidence)


def pairwise_agreement(units: Sequence[Sequence[int]]) -> float | None:
    """Mean share of rater pairs that gave the same value, over units with ≥ 2 raters."""
    shares: list[float] = []
    for vals in units:
        m = len(vals)
        if m < 2:
            continue
        same = sum(1 for i in range(m) for j in range(i + 1, m) if vals[i] == vals[j])
        shares.append(same / (m * (m - 1) / 2))
    return float(np.mean(shares)) if shares else None
