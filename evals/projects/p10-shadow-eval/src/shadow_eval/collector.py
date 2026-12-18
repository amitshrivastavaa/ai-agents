"""Paired capture: grade, judge, monitor and record every (production, shadow) pair.

:class:`ShadowCollector` is the one place a pair becomes evidence. The batch
experiment (:mod:`shadow_eval.experiment`) and the live proxy
(:mod:`shadow_eval.proxy`) both hand it the two observations of a request and
get back a PII-free :class:`PairRecord` and any alert the pair triggered, so
offline replay and online shadowing are measured by identical code.

Per pair it:

1. grades both arms silently (:mod:`shadow_eval.online_grader`);
2. offers the pair to the budgeted judge sampler (:mod:`shadow_eval.judge`);
3. feeds every :class:`~shadow_eval.metrics.MetricMonitor`;
4. raises an :class:`~shadow_eval.alerts.ShadowAlert` on a newly rejected null;
5. keeps a scrubbed record, plus full paired trajectories for the first
   disagreements (for drill-down).
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict

from evalkit.providers.base import LLMProvider
from evalkit.schemas.run import Estimate
from evalkit.schemas.trajectory import Trajectory
from evalkit.stats.intervals import wilson_interval
from shadow_eval.alerts import AlertManager, AlertSink, ShadowAlert
from shadow_eval.execute import ArmObservation, ExecutionError
from shadow_eval.isolation import IsolationReport
from shadow_eval.judge import (
    JudgeConfig,
    JudgeLedger,
    JudgeSampler,
    JudgeVerdict,
    LLMJudge,
    PairwiseJudge,
    RubricJudge,
)
from shadow_eval.metrics import (
    MetricId,
    MetricMonitor,
    MonitorConfigSet,
    exceedance_x,
    paired_x,
)
from shadow_eval.online_grader import CHECKS, ArmGrade, Outcome, compare, expectation, grade
from shadow_eval.pii import Pseudonymizer, StoredRequest, redact_request, scrub
from shadow_eval.traffic import CartLineRecord, ShadowRequest


class ArmSummary(BaseModel):
    """One arm of one stored pair (PII-free)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: str
    reply: str
    cart_before: list[CartLineRecord]
    cart_after: list[CartLineRecord]
    passed: bool | None
    failures: list[str]
    notes: list[str]
    aborted: bool
    latency_ms: float
    cost_usd: float
    tool_calls: int
    model_turns: int
    planted_faults: list[str]


class PairRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    index: int
    request: StoredRequest
    outcome: Outcome
    prod: ArmSummary
    shadow: ArmSummary
    judge: JudgeVerdict | None = None
    has_trajectories: bool = False


class ArmStats(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    version: str
    telemetry: str
    runs: int
    pass_rate: Estimate
    error_rate: Estimate
    latency_p50_ms: float
    latency_p95_ms: float
    mean_cost_usd: float
    total_cost_usd: float
    check_failures: dict[str, int]


class PlantedTruth(BaseModel):
    """Offline ground truth: how often planted faults fired, and how the grader scored them."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    prod_fault_runs: int
    shadow_fault_runs: int
    clean_runs: int
    clean_runs_failed: int
    """Runs with no planted fault that the grader failed: grader false positives (must be 0)."""
    fault_runs_failed: int
    by_fault: dict[str, dict[str, int]]
    """fault -> {"runs": fired, "failed": graded fail}."""


class ShadowVerdict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    decision: Literal["block", "investigate", "promote", "keep_watching", "unsafe_isolation"]
    headline: str
    reasons: list[str]


def _summary(obs: ArmObservation, g: ArmGrade) -> ArmSummary:
    return ArmSummary(
        version=obs.version,
        reply=scrub(obs.reply),
        cart_before=obs.cart_before,
        cart_after=obs.cart_after,
        passed=g.passed,
        failures=g.failures,
        notes=[scrub(n) for n in g.notes],
        aborted=obs.aborted,
        latency_ms=round(obs.latency_ms, 3),
        cost_usd=obs.cost_usd,
        tool_calls=obs.tool_calls,
        model_turns=obs.model_turns,
        planted_faults=obs.planted_faults,
    )


def _arm_stats(
    version: str, telemetry: str, obs: list[ArmObservation], grades: list[ArmGrade], conf: float
) -> ArmStats:
    graded = [g for g in grades if g.passed is not None]
    passed = sum(1 for g in graded if g.passed)
    errors = sum(1 for o in obs if o.aborted)
    lat = np.array([o.latency_ms for o in obs]) if obs else np.zeros(1)
    costs = [o.cost_usd for o in obs]
    fails = Counter(f for g in grades for f in g.failures)
    return ArmStats(
        version=version,
        telemetry=telemetry,
        runs=len(obs),
        pass_rate=wilson_interval(passed, len(graded), conf),
        error_rate=wilson_interval(errors, len(obs), conf),
        latency_p50_ms=float(np.percentile(lat, 50)),
        latency_p95_ms=float(np.percentile(lat, 95)),
        mean_cost_usd=float(np.mean(costs)) if costs else 0.0,
        total_cost_usd=float(np.sum(costs)) if costs else 0.0,
        check_failures={c: fails.get(c, 0) for c in CHECKS},
    )


def _verdict(
    monitors: dict[MetricId, MetricMonitor],
    alerts: list[ShadowAlert],
    isolation: IsolationReport,
    pairs: int,
) -> ShadowVerdict:
    if not isolation.clean:
        return ShadowVerdict(
            decision="unsafe_isolation",
            headline="Shadow traffic wrote to production state; results are void",
            reasons=[
                f"{isolation.violation_count} shadow run(s) changed production's cart store "
                f"(first: {isolation.violations[0].request_id})"
            ],
        )
    crit = [a for a in alerts if a.severity == "critical"]
    warn = [a for a in alerts if a.severity == "warning"]
    if crit:
        return ShadowVerdict(
            decision="block",
            headline=f"Block: {crit[0].label.lower()} regressed",
            reasons=[a.message for a in alerts],
        )
    if warn:
        labels = [a.label.lower() for a in warn]
        named = labels[0] if len(labels) == 1 else ", ".join(labels[:-1]) + " and " + labels[-1]
        if all(a.kind == "guardrail_breach" for a in warn):
            what = "guardrail breached" if len(labels) == 1 else "guardrails breached"
        else:
            what = "flagged"
        return ShadowVerdict(
            decision="investigate",
            headline=f"Investigate: {named} {what}",
            reasons=[a.message for a in warn],
        )
    quality = monitors.get("quality")
    guards = [m for k, m in monitors.items() if k in ("errors", "latency", "cost")]
    if quality is not None and quality.status == "safe" and all(m.status == "safe" for m in guards):
        q = quality.state()
        return ShadowVerdict(
            decision="promote",
            headline="Promote: no regression beyond the safe margin, guardrails hold",
            reasons=[
                f"Task success Δ ≥ {q.lower * 100:+.1f} pts with "
                f"{1 - q.config.alpha:.0%} anytime-valid confidence after {q.n:,} pairs",
                *[
                    f"{m.config.label} guardrail: safe since pair {m.safe_at:,}"
                    for m in guards
                    if m.safe_at
                ],
            ],
        )
    waiting = [m.config.label for m in monitors.values() if m.status == "monitoring"]
    return ShadowVerdict(
        decision="keep_watching",
        headline=f"Keep watching: no alert after {pairs:,} pairs, not yet conclusive",
        reasons=[f"Still undecided: {', '.join(waiting)}"] if waiting else [],
    )


def _planted(pairs: list[PairRecord]) -> PlantedTruth:
    by_fault: dict[str, dict[str, int]] = {}
    clean = clean_failed = fault_failed = prod_faults = shadow_faults = 0
    for p in pairs:
        for arm_name, arm in (("prod", p.prod), ("shadow", p.shadow)):
            if arm.passed is None:
                continue
            if arm.planted_faults:
                if arm_name == "prod":
                    prod_faults += 1
                else:
                    shadow_faults += 1
                fault_failed += arm.passed is False
                for f in arm.planted_faults:
                    d = by_fault.setdefault(f, {"runs": 0, "failed": 0})
                    d["runs"] += 1
                    d["failed"] += arm.passed is False
            else:
                clean += 1
                clean_failed += arm.passed is False
    return PlantedTruth(
        prod_fault_runs=prod_faults,
        shadow_fault_runs=shadow_faults,
        clean_runs=clean,
        clean_runs_failed=clean_failed,
        fault_runs_failed=fault_failed,
        by_fault=dict(sorted(by_fault.items())),
    )


def make_judge(config: JudgeConfig, provider: LLMProvider | None) -> PairwiseJudge | None:
    if config.backend == "off" or config.rate == 0:
        return None
    if config.backend == "rubric":
        return RubricJudge(price_model=config.model)
    if provider is None:
        from evalkit.config import get_settings

        if get_settings().anthropic_api_key is None:
            raise ExecutionError(
                "the LLM judge calls the Anthropic API: set ANTHROPIC_API_KEY or use the rubric "
                "judge"
            )
        from evalkit.providers.anthropic import AnthropicProvider

        provider = AnthropicProvider()
    return LLMJudge(provider, model=config.model)


class ShadowCollector:
    """Grades, judges, monitors and records pairs; shared by experiments and the proxy."""

    def __init__(
        self,
        *,
        experiment_id: str,
        monitors: MonitorConfigSet,
        judge_config: JudgeConfig,
        seed: int,
        sinks: list[AlertSink] | None = None,
        judge_provider: LLMProvider | None = None,
        keep_examples: int = 60,
        keep_records: int | None = None,
    ) -> None:
        self.experiment_id = experiment_id
        self.monitor_config = monitors
        self.pseudo = Pseudonymizer.from_env(seed=seed)
        judge = make_judge(judge_config, judge_provider)
        self.sampler = JudgeSampler(judge, judge_config, seed=seed) if judge is not None else None
        self.monitors = {
            c.metric: MetricMonitor(c)
            for c in monitors.configs(judge_enabled=self.sampler is not None)
        }
        self.alerts = AlertManager(experiment_id, sinks)
        self.keep_examples = keep_examples
        self.keep_records = keep_records
        """Keep only the most recent records (the proxy is unbounded; experiments keep all)."""
        self.pairs: list[PairRecord] = []
        self.examples: list[dict[str, Any]] = []
        self.outcomes: Counter[str] = Counter()
        self.count = 0
        self._obs: dict[str, list[ArmObservation]] = {"prod": [], "shadow": []}
        self._grades: dict[str, list[ArmGrade]] = {"prod": [], "shadow": []}

    async def observe(
        self,
        request: ShadowRequest,
        prod: ArmObservation,
        shadow: ArmObservation,
        *,
        prod_trajectory: Trajectory | None = None,
        shadow_trajectory: Trajectory | None = None,
    ) -> tuple[PairRecord, list[ShadowAlert]]:
        exp = expectation(request.text)
        pg, sg = grade(prod, exp), grade(shadow, exp)
        outcome = compare(pg, sg)
        self.outcomes[outcome] += 1
        self.count += 1
        index = self.count
        verdict = None
        if self.sampler is not None:
            verdict = await self.sampler.maybe_judge(
                index, request.request_id, request.text, prod.reply, shadow.reply
            )

        events: list[tuple[MetricId, str]] = []

        def feed(metric: MetricId, x: float) -> None:
            m = self.monitors.get(metric)
            if m is not None:
                ev = m.update(x)
                if ev is not None:
                    events.append((metric, ev))

        if pg.passed is not None and sg.passed is not None:
            feed("quality", paired_x(sg.passed, pg.passed))
        feed("errors", paired_x(not shadow.aborted, not prod.aborted))
        tol = self.monitor_config
        feed("latency", exceedance_x(shadow.latency_ms, prod.latency_ms, tol.latency_tolerance))
        feed("cost", exceedance_x(shadow.cost_usd, prod.cost_usd, tol.cost_tolerance))
        if verdict is not None:
            feed("judge", paired_x(verdict.preferred != "prod", verdict.preferred != "shadow"))

        keep = (
            outcome in ("win", "loss")
            and len(self.examples) < self.keep_examples
            and prod_trajectory is not None
            and shadow_trajectory is not None
        )
        if keep:
            assert prod_trajectory is not None
            assert shadow_trajectory is not None
            self.examples.append(
                {
                    "index": index,
                    "request_id": request.request_id,
                    "prod": scrub(prod_trajectory.model_dump(mode="json")),
                    "shadow": scrub(shadow_trajectory.model_dump(mode="json")),
                }
            )
        record = PairRecord(
            index=index,
            request=redact_request(request, self.pseudo),
            outcome=outcome,
            prod=_summary(prod, pg),
            shadow=_summary(shadow, sg),
            judge=verdict,
            has_trajectories=keep,
        )
        self.pairs.append(record)
        for arm, obs, g in (("prod", prod, pg), ("shadow", shadow, sg)):
            self._obs[arm].append(obs)
            self._grades[arm].append(g)
        if self.keep_records is not None and len(self.pairs) > self.keep_records:
            drop = len(self.pairs) - self.keep_records
            del self.pairs[:drop]
            for arm in ("prod", "shadow"):
                del self._obs[arm][:drop]
                del self._grades[arm][:drop]

        raised: list[ShadowAlert] = []
        for metric, ev in events:
            if ev == "alert":
                a = self.alerts.raise_alert(
                    self.monitors[metric].state(),
                    pair_index=index,
                    request_id=request.request_id,
                    traffic_time=request.timestamp,
                )
                if a is not None:
                    raised.append(a)
        return record, raised

    def arm_stats(self, prod_version: str, shadow_version: str) -> dict[str, ArmStats]:
        out = {}
        for arm, version in (("prod", prod_version), ("shadow", shadow_version)):
            obs = self._obs[arm]
            out[arm] = _arm_stats(
                version,
                obs[0].telemetry if obs else "simulated",
                obs,
                self._grades[arm],
                0.95,
            )
        return out

    def verdict(self, isolation: IsolationReport) -> ShadowVerdict:
        return _verdict(self.monitors, self.alerts.alerts, isolation, self.count)

    def planted(self) -> PlantedTruth:
        return _planted(self.pairs)

    def judge_ledger(self) -> JudgeLedger | None:
        return self.sampler.ledger() if self.sampler is not None else None

    def outcome_counts(self) -> dict[str, int]:
        return {k: self.outcomes.get(k, 0) for k in ("win", "loss", "tie", "ungradeable")}
