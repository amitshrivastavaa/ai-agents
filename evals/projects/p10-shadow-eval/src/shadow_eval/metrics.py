"""Monitored metrics: how each paired comparison becomes an anytime-valid decision.

Every metric maps a pair (production observation, shadow observation) to an
``x ∈ [0, 1]`` and states a one-sided null. Two shapes cover everything:

* **paired difference** (quality, errors, judge preference): ``d ∈ {−1, 0, +1}``
  is +1 when the shadow is better on this request, −1 when worse;
  ``x = (d + 1) / 2`` and ``H0: E[x] ≥ ½ − margin/2``. Shown as the
  difference ``Δ = 2·E[x] − 1`` (shadow minus production).
* **tolerance exceedance** (latency, cost): ``x = 1`` when the shadow's value
  on this request exceeds production's by more than the tolerance;
  ``H0: E[x] ≤ ½``, i.e. the *typical* request is not more than the tolerance
  worse. Rejecting means the median ratio exceeds ``1 + tolerance``.

Each :class:`MetricMonitor` runs a :class:`~shadow_eval.sequential.BettingTest`
(alert, one-sided at the metric's α) and an
:class:`~shadow_eval.sequential.EBConfidenceSequence` (estimate and the "safe"
decision) at two-sided level 1 − 2α, so each of its bounds is a one-sided
level-α statement like the test. The family-wise false-alarm
rate is at most the sum of the metrics' α (Bonferroni), whatever the
dependence between metrics, and whenever anyone looks.

Statuses:

``alert``       the null was rejected: the shadow is credibly worse (sticky)
``safe``        the confidence sequence excludes a regression larger than the
                safe margin (for quality) or a typical slowdown/cost rise beyond
                tolerance (guardrails)
``monitoring``  neither yet
"""

from __future__ import annotations

import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from shadow_eval.sequential import Alternative, BettingTest, EBConfidenceSequence

MetricId = Literal["quality", "judge", "errors", "latency", "cost"]
Role = Literal["primary", "guardrail", "secondary"]
Severity = Literal["critical", "warning"]
Shape = Literal["paired_difference", "tolerance_exceedance"]
Status = Literal["alert", "safe", "monitoring"]


class MonitorConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    metric: MetricId
    label: str
    description: str
    role: Role
    severity: Severity
    shape: Shape
    alpha: float = Field(gt=0, lt=1)
    margin: float = Field(default=0.0, ge=0, lt=1)
    """Paired difference: a regression is only alarming beyond this many points (Δ units)."""
    safe_margin: float = Field(default=0.01, ge=0, lt=1)
    """Paired difference: "safe" once Δ's lower bound is above −safe_margin."""
    tolerance: float = Field(default=0.1, ge=0)
    """Tolerance exceedance: relative slack before a request counts as worse."""

    @property
    def m0(self) -> float:
        return (1.0 - self.margin) / 2.0 if self.shape == "paired_difference" else 0.5

    @property
    def alternative(self) -> Alternative:
        return "less" if self.shape == "paired_difference" else "greater"


class MonitorConfigSet(BaseModel):
    """The monitored metrics with their α split; defaults sum to a family-wise 0.05."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    quality_alpha: float = Field(default=0.02, gt=0, lt=1)
    errors_alpha: float = Field(default=0.01, gt=0, lt=1)
    judge_alpha: float = Field(default=0.01, gt=0, lt=1)
    latency_alpha: float = Field(default=0.005, gt=0, lt=1)
    cost_alpha: float = Field(default=0.005, gt=0, lt=1)
    quality_margin: float = Field(default=0.0, ge=0, lt=1)
    safe_margin: float = Field(default=0.01, ge=0, lt=1)
    latency_tolerance: float = Field(default=0.10, ge=0)
    cost_tolerance: float = Field(default=0.10, ge=0)

    @property
    def family_alpha(self) -> float:
        return (
            self.quality_alpha
            + self.errors_alpha
            + self.judge_alpha
            + self.latency_alpha
            + self.cost_alpha
        )

    def configs(self, *, judge_enabled: bool = True) -> list[MonitorConfig]:
        out = [
            MonitorConfig(
                metric="quality",
                label="Task success",
                description="Paired pass/fail from the online grader: shadow minus production.",
                role="primary",
                severity="critical",
                shape="paired_difference",
                alpha=self.quality_alpha,
                margin=self.quality_margin,
                safe_margin=self.safe_margin,
            ),
            MonitorConfig(
                metric="errors",
                label="Error rate",
                description="Runs that did not finish: production's minus the shadow's.",
                role="guardrail",
                severity="critical",
                shape="paired_difference",
                alpha=self.errors_alpha,
                safe_margin=self.safe_margin,
            ),
            MonitorConfig(
                metric="latency",
                label="Latency",
                description=f"Share of requests where the shadow is more than "
                f"{self.latency_tolerance:.0%} slower than production.",
                role="guardrail",
                severity="warning",
                shape="tolerance_exceedance",
                alpha=self.latency_alpha,
                tolerance=self.latency_tolerance,
            ),
            MonitorConfig(
                metric="cost",
                label="Cost",
                description=f"Share of requests where the shadow costs more than "
                f"{self.cost_tolerance:.0%} above production.",
                role="guardrail",
                severity="warning",
                shape="tolerance_exceedance",
                alpha=self.cost_alpha,
                tolerance=self.cost_tolerance,
            ),
        ]
        if judge_enabled:
            out.insert(
                1,
                MonitorConfig(
                    metric="judge",
                    label="Judge preference",
                    description="Sampled pairwise judge: shadow preferred minus production "
                    "preferred.",
                    role="secondary",
                    severity="warning",
                    shape="paired_difference",
                    alpha=self.judge_alpha,
                    safe_margin=self.safe_margin,
                ),
            )
        return out


class HistoryPoint(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    n: int
    estimate: float
    lower: float
    upper: float
    log10_e: float


class MonitorState(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    config: MonitorConfig
    n: int
    estimate: float | None
    """Δ for paired differences, the exceedance share for tolerance metrics."""
    lower: float
    upper: float
    e_value_log10: float
    p_value: float
    status: Status
    alert_at: int | None
    safe_at: int | None
    history: list[HistoryPoint]


class MetricMonitor:
    """Betting test + confidence sequence for one metric, with a thinned history."""

    def __init__(self, config: MonitorConfig, *, max_points: int = 400) -> None:
        self.config = config
        self.test = BettingTest(m0=config.m0, alternative=config.alternative, alpha=config.alpha)
        # Each bound of a (1 − 2α) two-sided sequence holds one-sided at level α: the
        # same level as the one-sided test, so "alert" and "upper bound < 0" agree in kind.
        self.cs = EBConfidenceSequence(alpha=min(2.0 * config.alpha, 0.5))
        self.alert_at: int | None = None
        self.safe_at: int | None = None
        self.history: list[HistoryPoint] = []
        self._every = 1
        self._max_points = max_points

    # display space ------------------------------------------------------

    def _display(self, x: float) -> float:
        return 2.0 * x - 1.0 if self.config.shape == "paired_difference" else x

    def _is_safe(self) -> bool:
        if self.cs.n == 0:
            return False
        if self.config.shape == "paired_difference":
            return self._display(self.cs.lower) >= -self.config.safe_margin
        return self.cs.upper <= 0.5

    def update(self, x: float) -> Literal["alert", "safe"] | None:
        """Add one observation; return a newly reached decision, if any."""
        rejected = self.test.update(x)
        self.cs.update(x)
        event: Literal["alert", "safe"] | None = None
        if rejected and self.alert_at is None:
            self.alert_at = self.test.n
            event = "alert"
        elif self.safe_at is None and self.alert_at is None and self._is_safe():
            self.safe_at = self.test.n
            event = "safe"
        if event is not None or self.test.n % self._every == 0:
            self._record()
        return event

    def _record(self) -> None:
        n = self.test.n
        if self.history and self.history[-1].n == n:
            return
        self.history.append(
            HistoryPoint(
                n=n,
                estimate=self._display(self.cs.mean),
                lower=self._display(self.cs.lower),
                upper=self._display(self.cs.upper),
                log10_e=self.test.log_wealth / math.log(10.0),
            )
        )
        if len(self.history) > self._max_points:
            keep = {self.alert_at, self.safe_at}
            self.history = [p for i, p in enumerate(self.history) if i % 2 == 0 or p.n in keep]
            self._every *= 2

    @property
    def status(self) -> Status:
        if self.alert_at is not None:
            return "alert"
        if self.safe_at is not None:
            return "safe"
        return "monitoring"

    def state(self) -> MonitorState:
        if self.test.n:
            self._record()
        return MonitorState(
            config=self.config,
            n=self.test.n,
            estimate=self._display(self.cs.mean) if self.cs.n else None,
            lower=self._display(self.cs.lower),
            upper=self._display(self.cs.upper),
            e_value_log10=self.test.log_wealth / math.log(10.0),
            p_value=self.test.p_value,
            status=self.status,
            alert_at=self.alert_at,
            safe_at=self.safe_at,
            history=list(self.history),
        )


def paired_x(shadow_good: bool, prod_good: bool) -> float:
    return (int(shadow_good) - int(prod_good) + 1) / 2.0


def exceedance_x(shadow: float, prod: float, tolerance: float) -> float:
    if prod <= 0.0:
        return 1.0 if shadow > 0.0 else 0.0
    return 1.0 if shadow > prod * (1.0 + tolerance) else 0.0
