"""Pareto analysis of accuracy against cost, with paired bootstrap uncertainty.

Input is an :class:`OutcomeMatrix`: every config answered the *same* cases,
so each row is a config and each column a case, holding correctness (NaN for
a harness error, which is excluded from that config's denominators), the
exact cost in USD and the latency.

Because the cases are shared, uncertainty is estimated with a *paired*
bootstrap: each replicate resamples case columns once and recomputes every
config's accuracy and cost on the same resample. That preserves the
correlation between configs (a hard case is hard for all of them), which is
what makes "is A really better than B" answerable on a few hundred cases.

From the replicates come:

* per-config intervals for mean cost per task, cost per correct task and
  latency percentiles (accuracy uses the Wilson interval on the full sample);
* each config's **frontier probability** — the share of replicates in which it
  is non-dominated;
* the **frontier band** — for a grid of per-task budgets, the best accuracy
  attainable within budget, as a median with a percentile band.
"""

from __future__ import annotations

import math
import warnings
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from pydantic import Field

from evalkit.schemas import Contract, Estimate
from evalkit.stats import wilson_interval

FloatArray = np.ndarray


@dataclass(frozen=True)
class OutcomeMatrix:
    config_ids: tuple[str, ...]
    case_ids: tuple[str, ...]
    correct: FloatArray
    """(n_configs, n_cases): 1.0 pass, 0.0 fail, NaN harness error."""
    cost: FloatArray
    """(n_configs, n_cases): USD; NaN where the case errored without a billed response."""
    latency_ms: FloatArray
    """(n_configs, n_cases): NaN where unknown."""

    def __post_init__(self) -> None:
        shape = (len(self.config_ids), len(self.case_ids))
        for name in ("correct", "cost", "latency_ms"):
            arr = getattr(self, name)
            if arr.shape != shape:
                raise ValueError(f"{name} has shape {arr.shape}, expected {shape}")
        if len(set(self.config_ids)) != len(self.config_ids):
            raise ValueError("duplicate config ids")

    def row(self, config_id: str) -> int:
        return self.config_ids.index(config_id)


@dataclass(frozen=True)
class Point:
    id: str
    cost: float
    accuracy: float


def dominates(a: Point, b: Point) -> bool:
    """``a`` is at least as cheap and at least as accurate as ``b``, and strictly better in one."""
    return (
        a.cost <= b.cost
        and a.accuracy >= b.accuracy
        and (a.cost < b.cost or a.accuracy > b.accuracy)
    )


def pareto_front(points: Sequence[Point]) -> list[Point]:
    """Non-dominated points, cheapest first (identical points are all kept)."""
    front = [p for p in points if not any(dominates(q, p) for q in points if q is not p)]
    return sorted(front, key=lambda p: (p.cost, -p.accuracy, p.id))


def dominated_by(points: Sequence[Point]) -> dict[str, list[str]]:
    """For every point, the ids of the points that dominate it."""
    return {p.id: sorted(q.id for q in points if q is not p and dominates(q, p)) for p in points}


class ConfigEstimates(Contract):
    accuracy: Estimate
    cost_per_task: Estimate
    cost_per_correct_task: Estimate | None
    """None when the config answered nothing correctly (the ratio is undefined)."""
    latency_p50_ms: Estimate | None
    latency_p95_ms: Estimate | None
    total_cost_usd: float
    n_graded: int
    n_correct: int
    n_errors: int
    frontier_probability: float = Field(ge=0, le=1)


class FrontierBandPoint(Contract):
    budget_usd: float
    """Per-task budget."""
    best_accuracy: float
    """Best point-estimate accuracy attainable within the budget."""
    best_config: str | None
    lower: float
    median: float
    upper: float


class ParetoAnalysis(Contract):
    estimates: dict[str, ConfigEstimates]
    frontier: list[str]
    """Non-dominated configs on point estimates (accuracy vs mean cost per task), cheapest first."""
    dominated_by: dict[str, list[str]]
    band: list[FrontierBandPoint]
    n_resamples: int
    confidence: float
    seed: int


def _nanmean_rows(a: FloatArray) -> FloatArray:
    """Mean over the last axis ignoring NaN, NaN when a row is all-NaN (no warnings)."""
    mask = ~np.isnan(a)
    counts = mask.sum(axis=-1)
    sums = np.where(mask, a, 0.0).sum(axis=-1)
    out: FloatArray = np.divide(
        sums, counts, out=np.full(sums.shape, np.nan, dtype=float), where=counts > 0
    )
    return out


def _nanquantile_rows(a: FloatArray, q: float) -> FloatArray:
    """Quantile over the last axis ignoring NaN; all-NaN rows give NaN without a warning."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        out: FloatArray = np.nanquantile(a, q, axis=-1)
    return out


def _interval(point: float, samples: FloatArray, n: int, confidence: float) -> Estimate:
    finite = samples[np.isfinite(samples)]
    alpha = (1.0 - confidence) / 2.0
    if finite.size == 0:
        lo = hi = point
    else:
        lo, hi = (float(x) for x in np.quantile(finite, [alpha, 1.0 - alpha]))
    return Estimate(
        value=float(point), lower=lo, upper=hi, n=n, confidence=confidence, method="bootstrap"
    )


def _front_mask(acc: FloatArray, cost: FloatArray) -> FloatArray:
    """(n_configs, B) boolean: non-dominated within each replicate column."""
    k = acc.shape[0]
    valid = np.isfinite(acc) & np.isfinite(cost)
    dominated = np.zeros(acc.shape, dtype=bool)
    for i in range(k):
        for j in range(k):
            if i == j:
                continue
            dom = (
                valid[j]
                & (cost[j] <= cost[i])
                & (acc[j] >= acc[i])
                & ((cost[j] < cost[i]) | (acc[j] > acc[i]))
            )
            dominated[i] |= dom
    out: FloatArray = valid & ~dominated
    return out


def budget_grid(costs: Sequence[float], points: int = 48) -> list[float]:
    """Log-spaced per-task budgets spanning the observed costs (with a little margin)."""
    positive = [c for c in costs if c > 0 and math.isfinite(c)]
    if not positive:
        return []
    lo, hi = min(positive), max(positive) * 1.25
    if hi <= lo:
        return [lo]
    return [float(x) for x in np.geomspace(lo, hi, num=points)]


def analyze(
    m: OutcomeMatrix,
    *,
    confidence: float = 0.95,
    n_resamples: int = 2000,
    seed: int = 0,
    band_points: int = 48,
) -> ParetoAnalysis:
    if len(m.case_ids) == 0:
        raise ValueError("no cases to analyse")
    n = m.correct.shape[1]
    graded = ~np.isnan(m.correct)
    n_graded = graded.sum(axis=1)
    n_correct = np.nansum(m.correct, axis=1)
    acc_point = _nanmean_rows(m.correct)
    billed = np.where(graded, m.cost, np.nan)
    cost_point = _nanmean_rows(billed)
    total_cost = np.nansum(billed, axis=1)

    gen = np.random.default_rng(seed)
    idx = gen.integers(0, n, size=(n_resamples, n))
    rc = m.correct[:, idx]  # (k, B, n)
    rb = billed[:, idx]
    rl = m.latency_ms[:, idx]
    acc_b = _nanmean_rows(rc)  # (k, B)
    cost_b = _nanmean_rows(rb)
    correct_b = np.nansum(rc, axis=-1)
    total_b = np.nansum(rb, axis=-1)
    cpc_b = np.divide(total_b, correct_b, out=np.full(total_b.shape, np.nan), where=correct_b > 0)
    front_b = _front_mask(acc_b, cost_b)

    estimates: dict[str, ConfigEstimates] = {}
    for i, cid in enumerate(m.config_ids):
        ng, nc = int(n_graded[i]), int(n_correct[i])
        lat = m.latency_ms[i][np.isfinite(m.latency_ms[i])]
        p50 = p95 = None
        if lat.size:
            p50 = _interval(
                float(np.quantile(lat, 0.5)), _nanquantile_rows(rl[i], 0.5), lat.size, confidence
            )
            p95 = _interval(
                float(np.quantile(lat, 0.95)), _nanquantile_rows(rl[i], 0.95), lat.size, confidence
            )
        cpc = _interval(float(total_cost[i]) / nc, cpc_b[i], ng, confidence) if nc > 0 else None
        estimates[cid] = ConfigEstimates(
            accuracy=wilson_interval(nc, ng, confidence),
            cost_per_task=_interval(float(cost_point[i]) if ng else 0.0, cost_b[i], ng, confidence),
            cost_per_correct_task=cpc,
            latency_p50_ms=p50,
            latency_p95_ms=p95,
            total_cost_usd=float(total_cost[i]),
            n_graded=ng,
            n_correct=nc,
            n_errors=int(n - ng),
            frontier_probability=float(front_b[i].mean()),
        )

    points = [
        Point(cid, float(cost_point[i]), float(acc_point[i]))
        for i, cid in enumerate(m.config_ids)
        if n_graded[i] > 0
    ]
    front = [p.id for p in pareto_front(points)]

    band: list[FrontierBandPoint] = []
    alpha = (1.0 - confidence) / 2.0
    for budget in budget_grid([p.cost for p in points], band_points):
        cap = budget * (1.0 + 1e-9)  # a mean of equal costs can round a hair above them
        affordable_point = [p for p in points if p.cost <= cap]
        best = max(affordable_point, key=lambda p: (p.accuracy, -p.cost), default=None)
        within = np.where(cost_b <= cap, acc_b, -np.inf)
        best_b = within.max(axis=0)
        # Replicates where nothing fits the budget have no attainable accuracy;
        # they are left out of the band rather than counted as zero.
        finite = best_b[np.isfinite(best_b)]
        if finite.size == 0:
            continue
        lo, med, hi = (float(x) for x in np.quantile(finite, [alpha, 0.5, 1.0 - alpha]))
        band.append(
            FrontierBandPoint(
                budget_usd=budget,
                best_accuracy=best.accuracy if best else 0.0,
                best_config=best.id if best else None,
                lower=lo,
                median=med,
                upper=hi,
            )
        )

    return ParetoAnalysis(
        estimates=estimates,
        frontier=front,
        dominated_by=dominated_by(points),
        band=band,
        n_resamples=n_resamples,
        confidence=confidence,
        seed=seed,
    )
