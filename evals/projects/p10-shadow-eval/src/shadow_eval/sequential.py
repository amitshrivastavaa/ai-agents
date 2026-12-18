"""Anytime-valid sequential tests, so watching the dashboard never inflates false alarms.

A shadow experiment is looked at continuously: every new pair updates the
estimate, and the team acts the moment it looks bad. A fixed-sample test
checked after every pair is wrong at most α per look, so its false-alarm
rate over a whole experiment is far above α. Everything here is
*anytime-valid*: the guarantee holds simultaneously over every sample size,
so the experiment may be stopped, or not, at any point.

Every metric is reduced to a stream of observations ``x ∈ [0, 1]`` and a
one-sided null about its mean (see :mod:`shadow_eval.metrics`), e.g. for
quality ``x = (pass_shadow − pass_prod + 1) / 2`` and ``H0: E[x] ≥ ½``
(the shadow is not worse).

Methods
-------

:class:`BettingTest` (primary, exact)
    Testing by betting (Waudby-Smith & Ramdas, 2023, *JRSS-B*; Shafer, 2021).
    Wealth ``K_t = Π (1 + λ_i (m0 − x_i))`` with predictable bets ``λ_i ≥ 0``
    is a non-negative supermartingale under the null, so by Ville's
    inequality ``P(sup_t K_t ≥ 1/α) ≤ α``: reject the first time wealth
    reaches ``1/α``. Bets follow the aGRAPA rule (an adaptive
    growth-rate-optimal plug-in) clipped to half the admissible range.
    Non-asymptotic: valid at every n, for any bounded distribution.

:class:`EBConfidenceSequence` (estimate, exact)
    Predictable-plug-in empirical-Bernstein confidence sequence (same paper,
    Thm. 2) with running intersection: a band that contains the true mean at
    every n simultaneously with probability ≥ 1 − α.

:class:`MSPRT` (comparison, asymptotic)
    Mixture SPRT with a normal mixing distribution and plug-in variance
    (Johari, Pekelis & Walsh, 2017; used by commercial A/B platforms).
    Anytime-valid only asymptotically; kept so the calibration study can show
    how it behaves on this traffic.

:class:`NaivePeekingTest` (anti-pattern)
    A fixed-sample z-test re-run every ``look_every`` observations. Included
    only to show, on the same streams, why peeking needs the methods above.

Each method also has a vectorised ``*_first_rejection`` function that runs
many replicate streams at once for the calibration study; the scalar
classes and the vectorised functions are tested to agree exactly.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from statistics import NormalDist
from typing import Any, Literal

import numpy as np

Alternative = Literal["less", "greater"]


def _check(alpha: float, m0: float) -> None:
    if not 0.0 < alpha < 1.0:
        raise ValueError("alpha must be in (0, 1)")
    if not 0.0 < m0 < 1.0:
        raise ValueError("m0 must be in (0, 1)")


# ── testing by betting ────────────────────────────────────────────────────


@dataclass
class BettingTest:
    """One-sided e-process for the mean of a [0, 1] stream (see module docstring)."""

    m0: float
    alternative: Alternative
    alpha: float
    c: float = 0.5
    prior_n: float = 1.0
    prior_var: float = 0.25
    n: int = 0
    total: float = 0.0
    ss: float = 0.0
    log_wealth: float = 0.0
    max_log_wealth: float = 0.0
    rejected_at: int | None = None

    def __post_init__(self) -> None:
        _check(self.alpha, self.m0)
        if not 0.0 < self.c <= 1.0:
            raise ValueError("c must be in (0, 1]")
        self._lam_max = (
            1.0 / (1.0 - self.m0) if self.alternative == "less" else 1.0 / self.m0
        ) * self.c
        self._threshold = math.log(1.0 / self.alpha)

    def bet(self) -> float:
        """The predictable bet for the next observation."""
        k = self.prior_n + self.n
        mu = (self.m0 * self.prior_n + self.total) / k
        var = (self.prior_var * self.prior_n + self.ss) / k
        edge = (self.m0 - mu) if self.alternative == "less" else (mu - self.m0)
        if edge <= 0.0:
            return 0.0
        return min(edge / (var + edge * edge), self._lam_max)

    def update(self, x: float) -> bool:
        """Add one observation; return ``True`` the first time the null is rejected."""
        if not 0.0 <= x <= 1.0:
            raise ValueError(f"observation {x} is outside [0, 1]")
        lam = self.bet()
        mu_prev = (self.m0 * self.prior_n + self.total) / (self.prior_n + self.n)
        payoff = (self.m0 - x) if self.alternative == "less" else (x - self.m0)
        self.log_wealth += math.log1p(lam * payoff)
        self.max_log_wealth = max(self.max_log_wealth, self.log_wealth)
        self.n += 1
        self.total += x
        self.ss += (x - mu_prev) ** 2
        if self.rejected_at is None and self.log_wealth >= self._threshold:
            self.rejected_at = self.n
            return True
        return False

    @property
    def e_value(self) -> float:
        return math.exp(min(self.log_wealth, 700.0))

    @property
    def p_value(self) -> float:
        """Anytime-valid p-value: ``min(1, 1 / max_s K_s)``."""
        return min(1.0, math.exp(-self.max_log_wealth))


def betting_first_rejection(
    x: np.ndarray,
    *,
    m0: float,
    alternative: Alternative,
    alpha: float,
    c: float = 0.5,
    prior_n: float = 1.0,
    prior_var: float = 0.25,
) -> np.ndarray:
    """1-based index of the first rejection per row of ``x`` (0 = never)."""
    _check(alpha, m0)
    reps, n = x.shape
    lam_max = (1.0 / (1.0 - m0) if alternative == "less" else 1.0 / m0) * c
    threshold = math.log(1.0 / alpha)
    total = np.zeros(reps)
    ss = np.zeros(reps)
    logw = np.zeros(reps)
    first = np.zeros(reps, dtype=np.int64)
    for t in range(n):
        k = prior_n + t
        mu = (m0 * prior_n + total) / k
        var = (prior_var * prior_n + ss) / k
        edge = (m0 - mu) if alternative == "less" else (mu - m0)
        lam = np.where(edge > 0, np.minimum(edge / (var + edge * edge), lam_max), 0.0)
        xt = x[:, t]
        payoff = (m0 - xt) if alternative == "less" else (xt - m0)
        logw += np.log1p(lam * payoff)
        total += xt
        ss += (xt - mu) ** 2
        hit = (first == 0) & (logw >= threshold)
        first[hit] = t + 1
    return first


# ── empirical-Bernstein confidence sequence ───────────────────────────────


@dataclass
class EBConfidenceSequence:
    """Two-sided PrPl-EB confidence sequence for the mean of a [0, 1] stream."""

    alpha: float
    c: float = 0.5
    n: int = 0
    total: float = 0.0
    ss: float = 0.0
    sum_lam: float = 0.0
    sum_lam_x: float = 0.0
    sum_v_psi: float = 0.0
    lower: float = 0.0
    upper: float = 1.0

    def __post_init__(self) -> None:
        if not 0.0 < self.alpha < 1.0:
            raise ValueError("alpha must be in (0, 1)")
        self._log_term = math.log(2.0 / self.alpha)

    def update(self, x: float) -> tuple[float, float]:
        if not 0.0 <= x <= 1.0:
            raise ValueError(f"observation {x} is outside [0, 1]")
        t = self.n + 1
        mu_prev = (0.5 + self.total) / t
        var_prev = (0.25 + self.ss) / t
        lam = min(math.sqrt(2.0 * self._log_term / (var_prev * t * math.log(1.0 + t))), self.c)
        v = 4.0 * (x - mu_prev) ** 2
        psi = (-math.log1p(-lam) - lam) / 4.0
        self.sum_lam += lam
        self.sum_lam_x += lam * x
        self.sum_v_psi += v * psi
        centre = self.sum_lam_x / self.sum_lam
        width = (self._log_term + self.sum_v_psi) / self.sum_lam
        self.n = t
        self.total += x
        mu_now = (0.5 + self.total) / (t + 1)
        self.ss += (x - mu_now) ** 2
        self.lower = max(self.lower, centre - width)
        self.upper = min(self.upper, centre + width)
        if self.lower > self.upper:  # can only happen with probability ≤ alpha
            mid = (self.lower + self.upper) / 2.0
            self.lower = self.upper = mid
        return self.lower, self.upper

    @property
    def mean(self) -> float:
        return self.total / self.n if self.n else float("nan")


def eb_cs_bounds(x: np.ndarray, *, alpha: float, c: float = 0.5) -> tuple[np.ndarray, np.ndarray]:
    """Running-intersection CS bounds after every observation, per row: ``(lower, upper)``."""
    reps, n = x.shape
    log_term = math.log(2.0 / alpha)
    total = np.zeros(reps)
    ss = np.zeros(reps)
    s_lam = np.zeros(reps)
    s_lx = np.zeros(reps)
    s_vpsi = np.zeros(reps)
    lo = np.zeros(reps)
    hi = np.ones(reps)
    lows = np.empty((reps, n))
    highs = np.empty((reps, n))
    for i in range(n):
        t = i + 1
        mu_prev = (0.5 + total) / t
        var_prev = (0.25 + ss) / t
        lam = np.minimum(np.sqrt(2.0 * log_term / (var_prev * t * math.log(1.0 + t))), c)
        xt = x[:, i]
        v = 4.0 * (xt - mu_prev) ** 2
        psi = (-np.log1p(-lam) - lam) / 4.0
        s_lam += lam
        s_lx += lam * xt
        s_vpsi += v * psi
        centre = s_lx / s_lam
        width = (log_term + s_vpsi) / s_lam
        total += xt
        ss += (xt - (0.5 + total) / (t + 1)) ** 2
        lo = np.maximum(lo, centre - width)
        hi = np.minimum(hi, centre + width)
        crossed = lo > hi
        if crossed.any():
            mid = (lo + hi) / 2.0
            lo = np.where(crossed, mid, lo)
            hi = np.where(crossed, mid, hi)
        lows[:, i] = lo
        highs[:, i] = hi
    return lows, highs


# ── mixture SPRT (asymptotic) ─────────────────────────────────────────────


@dataclass
class MSPRT:
    """One-sided normal-mixture SPRT with plug-in variance."""

    m0: float
    alternative: Alternative
    alpha: float
    tau: float = 0.025
    min_n: int = 30
    var_floor: float = 1e-4
    n: int = 0
    mean: float = 0.0
    m2: float = 0.0
    rejected_at: int | None = None
    log_lr: float = field(default=0.0)

    def update(self, x: float) -> bool:
        self.n += 1
        delta = x - self.mean
        self.mean += delta / self.n
        self.m2 += delta * (x - self.mean)
        if self.n < self.min_n:
            return False
        self.log_lr = float(
            _msprt_log_lr(
                self.n, self.mean, self.m2 / (self.n - 1), self.m0, self.tau, self.var_floor
            )
        )
        direction_ok = self.mean < self.m0 if self.alternative == "less" else self.mean > self.m0
        if self.rejected_at is None and direction_ok and self.log_lr >= math.log(1 / self.alpha):
            self.rejected_at = self.n
            return True
        return False


def _msprt_log_lr(
    n: int | np.ndarray,
    mean: float | np.ndarray,
    var: float | np.ndarray,
    m0: float,
    tau: float,
    var_floor: float,
) -> Any:
    """Log mixture likelihood ratio (scalar or elementwise over arrays)."""
    v = np.maximum(var, var_floor)
    t2 = tau * tau
    out = 0.5 * np.log(v / (v + n * t2)) + (n * n * t2 * (mean - m0) ** 2) / (2 * v * (v + n * t2))
    return out


def msprt_first_rejection(
    x: np.ndarray,
    *,
    m0: float,
    alternative: Alternative,
    alpha: float,
    tau: float = 0.025,
    min_n: int = 30,
    var_floor: float = 1e-4,
) -> np.ndarray:
    reps, n = x.shape
    csum = np.cumsum(x, axis=1)
    csq = np.cumsum(x * x, axis=1)
    first = np.zeros(reps, dtype=np.int64)
    thr = math.log(1 / alpha)
    for t in range(min_n, n + 1):
        mean = csum[:, t - 1] / t
        var = np.maximum((csq[:, t - 1] - t * mean * mean) / (t - 1), 0.0)
        llr = _msprt_log_lr(t, mean, var, m0, tau, var_floor)
        ok = mean < m0 if alternative == "less" else mean > m0
        hit = (first == 0) & ok & (llr >= thr)
        first[hit] = t
    return first


# ── naive peeking (anti-pattern) ──────────────────────────────────────────


@dataclass
class NaivePeekingTest:
    """A fixed-sample one-sided z-test re-run every ``look_every`` observations."""

    m0: float
    alternative: Alternative
    alpha: float
    look_every: int = 50
    n: int = 0
    total: float = 0.0
    total_sq: float = 0.0
    rejected_at: int | None = None

    def update(self, x: float) -> bool:
        self.n += 1
        self.total += x
        self.total_sq += x * x
        if self.n % self.look_every or self.n < 2 or self.rejected_at is not None:
            return False
        if _z_rejects(self.n, self.total, self.total_sq, self.m0, self.alternative, self.alpha):
            self.rejected_at = self.n
            return True
        return False


def _z_rejects(
    n: int, total: float, total_sq: float, m0: float, alternative: Alternative, alpha: float
) -> bool:
    mean = total / n
    var = max((total_sq - n * mean * mean) / (n - 1), 1e-12)
    z = (mean - m0) / math.sqrt(var / n)
    crit = NormalDist().inv_cdf(1 - alpha)
    return z <= -crit if alternative == "less" else z >= crit


def naive_first_rejection(
    x: np.ndarray, *, m0: float, alternative: Alternative, alpha: float, look_every: int = 50
) -> np.ndarray:
    reps, n = x.shape
    csum = np.cumsum(x, axis=1)
    csq = np.cumsum(x * x, axis=1)
    crit = NormalDist().inv_cdf(1 - alpha)
    first = np.zeros(reps, dtype=np.int64)
    for t in range(look_every, n + 1, look_every):
        mean = csum[:, t - 1] / t
        var = np.maximum((csq[:, t - 1] - t * mean * mean) / (t - 1), 1e-12)
        z = (mean - m0) / np.sqrt(var / t)
        hit = (first == 0) & ((z <= -crit) if alternative == "less" else (z >= crit))
        first[hit] = t
    return first


def fixed_horizon_rejection(
    x: np.ndarray, *, m0: float, alternative: Alternative, alpha: float
) -> np.ndarray:
    """One z-test at the full sample size (valid, but cannot stop early)."""
    reps, n = x.shape
    out = np.zeros(reps, dtype=np.int64)
    for r in range(reps):
        row = x[r]
        if _z_rejects(n, float(row.sum()), float((row * row).sum()), m0, alternative, alpha):
            out[r] = n
    return out
