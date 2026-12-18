"""A shadow experiment: route, mirror, isolate, grade, test sequentially, alert.

For every request in arrival order:

1. the :class:`~shadow_eval.router.TrafficRouter` decides (sticky, by session)
   whether the request is shadowed;
2. production's cart is forked *before* production handles the request;
3. production answers — re-executed (``prod_mode="rerun"``) or read from the
   request log (``prod_mode="logged"``) — and is the only arm that writes to
   production state;
4. the candidate runs on the fork in a sandbox while the
   :class:`~shadow_eval.isolation.IsolationAudit` watches production's write
   journal;
5. both observations are graded silently (:mod:`shadow_eval.online_grader`), a
   seeded sample is judged under budget (:mod:`shadow_eval.judge`), and every
   :class:`~shadow_eval.metrics.MetricMonitor` is updated;
6. a newly rejected null raises an :class:`~shadow_eval.alerts.ShadowAlert`.

Only PII-free records are kept (:mod:`shadow_eval.pii`); full paired
trajectories are kept for the first disagreements, for drill-down.
"""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from evalkit.hashing import stable_hash
from evalkit.providers.base import LLMProvider
from evalkit.sut.repo_agents.procurement_assistant import ProcurementBackends
from shadow_eval.alerts import AlertSink, ShadowAlert
from shadow_eval.collector import (
    ArmStats,
    ArmSummary,
    PairRecord,
    PlantedTruth,
    ShadowCollector,
    ShadowVerdict,
)
from shadow_eval.execute import (
    AgentExecutor,
    logged_observation,
    require_live_ready,
    to_logged_response,
)
from shadow_eval.isolation import (
    IsolationAudit,
    IsolationReport,
    ProdState,
    fork_cart,
    sandbox_backends,
)
from shadow_eval.judge import JudgeConfig, JudgeLedger
from shadow_eval.metrics import MonitorConfigSet, MonitorState
from shadow_eval.router import RouterConfig, RoutingReport, TrafficRouter, routing_report
from shadow_eval.traffic import (
    CartLineRecord,
    LogRecord,
    RequestLog,
    ShadowRequest,
    TrafficError,
    generate_traffic,
    traffic_mix,
)
from shadow_eval.versions import PROD, AgentVersion, get_version

__all__ = [
    "ArmStats",
    "ArmSummary",
    "ExperimentError",
    "ExperimentResult",
    "ExperimentSpec",
    "PairRecord",
    "PlantedTruth",
    "ShadowExperiment",
    "ShadowExperimentSummary",
    "ShadowVerdict",
    "TrafficSpec",
    "list_experiments",
    "load_experiment",
    "load_pairs",
    "run_experiment",
    "save_experiment",
]

EXPERIMENT_ID_PREFIX = "sx-"


class ExperimentError(ValueError):
    pass


class TrafficSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    source: Literal["synthetic", "log"] = "synthetic"
    n_requests: int = Field(default=100_000, ge=1, le=2_000_000)
    """Synthetic: requests generated. Log: the most requests replayed."""
    seed: int = 7
    log_path: str | None = None
    prod_mode: Literal["rerun", "logged"] = "rerun"

    @model_validator(mode="after")
    def _check(self) -> TrafficSpec:
        if self.source == "log" and not self.log_path:
            raise ValueError("log traffic needs log_path")
        if self.prod_mode == "logged" and self.source != "log":
            raise ValueError("prod_mode='logged' replays production answers from a log")
        return self


class ExperimentSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(default="", max_length=120)
    prod_version: str = PROD.id
    candidate_version: str = "cand-v1.5"
    traffic: TrafficSpec = Field(default_factory=TrafficSpec)
    router: RouterConfig = Field(default_factory=RouterConfig)
    monitors: MonitorConfigSet = Field(default_factory=MonitorConfigSet)
    judge: JudgeConfig = Field(default_factory=JudgeConfig)
    seed: int = 7
    max_pairs: int | None = Field(default=None, ge=1)
    shadow_budget_usd: float | None = Field(default=None, gt=0)
    """Hard cap on shadow spend: no shadow run starts if the costliest run so far would
    cross it. Required for live candidates."""
    stop_on_critical: bool = False
    execute_unrouted: bool = False
    """Also execute production on unshadowed traffic (only needed to audit isolation end to end)."""
    keep_examples: int = Field(default=60, ge=0, le=1000)

    @model_validator(mode="after")
    def _versions(self) -> ExperimentSpec:
        get_version(self.prod_version)
        cand = get_version(self.candidate_version)
        if cand.is_live and self.shadow_budget_usd is None:
            raise ValueError("a live candidate needs shadow_budget_usd (a hard spend cap)")
        return self


class ShadowExperiment(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    spec: ExperimentSpec
    created_at: datetime
    duration_s: float
    status: Literal["completed", "stopped_on_alert", "stopped_on_budget", "max_pairs"]
    prod_version: AgentVersion
    candidate_version: AgentVersion
    traffic_source: str
    traffic_fingerprint: str
    traffic_mix: dict[str, Any]
    requests_seen: int
    routing: RoutingReport
    isolation: IsolationReport
    pairs: int
    gradeable_pairs: int
    outcomes: dict[str, int]
    arms: dict[str, ArmStats]
    monitors: list[MonitorState]
    alerts: list[ShadowAlert]
    judge: JudgeLedger | None
    verdict: ShadowVerdict
    planted: PlantedTruth | None
    pii_key_source: str
    examples_kept: int


class ShadowExperimentSummary(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    created_at: datetime
    prod_version: str
    candidate_version: str
    traffic_source: str
    rate: float
    pairs: int
    status: str
    decision: str
    headline: str
    alerts: int
    quality_delta: float | None
    isolation_clean: bool


def summarize(exp: ShadowExperiment) -> ShadowExperimentSummary:
    quality = next((m for m in exp.monitors if m.config.metric == "quality"), None)
    return ShadowExperimentSummary(
        id=exp.id,
        name=exp.spec.name,
        created_at=exp.created_at,
        prod_version=exp.prod_version.id,
        candidate_version=exp.candidate_version.id,
        traffic_source=exp.traffic_source,
        rate=exp.spec.router.rate,
        pairs=exp.pairs,
        status=exp.status,
        decision=exp.verdict.decision,
        headline=exp.verdict.headline,
        alerts=len(exp.alerts),
        quality_delta=quality.estimate if quality else None,
        isolation_clean=exp.isolation.clean,
    )


class ExperimentResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    experiment: ShadowExperiment
    pairs: list[PairRecord]
    examples: list[dict[str, Any]]


# ── helpers ───────────────────────────────────────────────────────────────


def load_traffic(spec: TrafficSpec) -> RequestLog:
    if spec.source == "synthetic":
        return RequestLog.from_requests(generate_traffic(spec.n_requests, seed=spec.seed))
    assert spec.log_path is not None
    path = Path(spec.log_path)
    if not path.is_file():
        raise ExperimentError(f"request log not found: {spec.log_path}")
    log = RequestLog.read(path, limit=spec.n_requests)
    if spec.prod_mode == "logged" and not log.has_responses:
        raise ExperimentError("prod_mode='logged' needs a log with production responses")
    return log


def experiment_id(spec: ExperimentSpec, traffic_fingerprint: str) -> str:
    return EXPERIMENT_ID_PREFIX + stable_hash(
        {"spec": spec.model_dump(mode="json"), "traffic": traffic_fingerprint}, length=12
    )


ShadowBackendsFactory = Callable[
    [ProdState, ShadowRequest, list[CartLineRecord]], ProcurementBackends
]
"""How the shadow arm gets its backends. The default is the sandbox; tests swap it."""


def default_shadow_backends(
    prod: ProdState, request: ShadowRequest, snapshot: list[CartLineRecord]
) -> ProcurementBackends:
    return sandbox_backends(
        prod.catalog, prod.suppliers, request.tenant_id, request.cart_id, snapshot
    )


Progress = Callable[[str, int, int], None]


# ── the experiment loop ───────────────────────────────────────────────────


async def run_experiment(
    spec: ExperimentSpec,
    *,
    log: RequestLog | None = None,
    sinks: list[AlertSink] | None = None,
    judge_provider: LLMProvider | None = None,
    live_client_factory: Callable[[], Any] | None = None,
    shadow_backends: ShadowBackendsFactory = default_shadow_backends,
    on_progress: Progress | None = None,
    on_pair: Callable[[PairRecord], Awaitable[None] | None] | None = None,
) -> ExperimentResult:
    started = time.perf_counter()
    prod_version = get_version(spec.prod_version)
    cand_version = get_version(spec.candidate_version)
    for v in (prod_version, cand_version):
        if v.is_live and live_client_factory is None:
            require_live_ready(v)
    try:
        log = log if log is not None else load_traffic(spec.traffic)
    except TrafficError as exc:
        raise ExperimentError(str(exc)) from exc
    logged = spec.traffic.prod_mode == "logged"
    if logged and not log.has_responses:
        raise ExperimentError("prod_mode='logged' needs a log with production responses")
    requests = [rec.request for rec in log.records][: spec.traffic.n_requests]
    records: dict[str, LogRecord] = {rec.request.request_id: rec for rec in log.records}
    exp_id = experiment_id(spec, log.fingerprint)

    router = TrafficRouter(spec.router)
    prod_state = ProdState()
    audit = IsolationAudit(prod_state)
    prod_exec = AgentExecutor(
        prod_version,
        arm="prod",
        seed=spec.seed,
        live_client_factory=live_client_factory,
        inline=True,
    )
    shadow_exec = AgentExecutor(
        cand_version,
        arm="shadow",
        seed=spec.seed,
        live_client_factory=live_client_factory,
        inline=True,
    )
    collector = ShadowCollector(
        experiment_id=exp_id,
        monitors=spec.monitors,
        judge_config=spec.judge,
        seed=spec.seed,
        sinks=sinks,
        judge_provider=judge_provider,
        keep_examples=spec.keep_examples,
    )
    status: Literal["completed", "stopped_on_alert", "stopped_on_budget", "max_pairs"] = "completed"
    seen = 0
    shadow_spent = 0.0
    costliest_run = 0.0
    total = len(requests)

    for q in requests:
        seen += 1
        if on_progress is not None and seen % 500 == 0:
            on_progress("traffic", seen, total)
        if not router.routes(q):
            if spec.execute_unrouted and not logged:
                await prod_exec.run(
                    q, prod_state.backends(None, q.cart_id), fork_cart(prod_state, q.cart_id)
                )
            continue
        budget = spec.shadow_budget_usd
        if budget is not None and shadow_spent + costliest_run > budget:
            status = "stopped_on_budget"
            break

        # 1. fork production's cart before production acts on the request
        if logged:
            response = records[q.request_id].response
            assert response is not None
            snapshot = list(response.cart_before)
            p_obs, p_traj = logged_observation(response), None
        else:
            snapshot = fork_cart(prod_state, q.cart_id)
            p_obs, p_traj = await prod_exec.run(q, prod_state.backends(None, q.cart_id), snapshot)
        # 2. the candidate on the fork, with production's write journal watched
        mark = audit.before()
        s_obs, s_traj = await shadow_exec.run(q, shadow_backends(prod_state, q, snapshot), snapshot)
        audit.after(q.request_id, mark)
        shadow_spent += s_obs.cost_usd
        costliest_run = max(costliest_run, s_obs.cost_usd)

        # 3-5. grade, judge, monitor, alert, record
        record, raised = await collector.observe(
            q, p_obs, s_obs, prod_trajectory=p_traj, shadow_trajectory=s_traj
        )
        if on_pair is not None:
            res = on_pair(record)
            if res is not None:
                await res
        if spec.stop_on_critical and any(a.severity == "critical" for a in raised):
            status = "stopped_on_alert"
            break
        if spec.max_pairs is not None and collector.count >= spec.max_pairs:
            status = "max_pairs"
            break

    if on_progress is not None:
        on_progress("traffic", seen, total)
    isolation = audit.report()
    seen_requests = requests[:seen]
    offline = not (prod_version.is_live or cand_version.is_live or logged)
    pairs = collector.pairs
    experiment = ShadowExperiment(
        id=exp_id,
        spec=spec,
        created_at=datetime.now(UTC),
        duration_s=round(time.perf_counter() - started, 3),
        status=status,
        prod_version=prod_version,
        candidate_version=cand_version,
        traffic_source=log.source if spec.traffic.source == "log" else "synthetic",
        traffic_fingerprint=log.fingerprint,
        traffic_mix=traffic_mix(seen_requests),
        requests_seen=seen,
        routing=routing_report(router, seen_requests),
        isolation=isolation,
        pairs=len(pairs),
        gradeable_pairs=sum(1 for p in pairs if p.outcome != "ungradeable"),
        outcomes=collector.outcome_counts(),
        arms=collector.arm_stats(prod_version.id, cand_version.id),
        monitors=[m.state() for m in collector.monitors.values()],
        alerts=collector.alerts.alerts,
        judge=collector.judge_ledger(),
        verdict=collector.verdict(isolation),
        planted=collector.planted() if offline else None,
        pii_key_source=collector.pseudo.key_source,
        examples_kept=len(collector.examples),
    )
    return ExperimentResult(experiment=experiment, pairs=pairs, examples=collector.examples)


# ── recording a production log (for logged-prod replay) ───────────────────


async def record_production_log(
    requests: list[ShadowRequest], *, version: str = PROD.id, seed: int = 7
) -> RequestLog:
    """Serve ``requests`` with production and log what it answered, as a real log would."""
    v = get_version(version)
    require_live_ready(v)
    state = ProdState()
    executor = AgentExecutor(v, arm="prod", seed=seed, inline=True)
    out: list[LogRecord] = []
    for q in requests:
        snapshot = fork_cart(state, q.cart_id)
        obs, _ = await executor.run(q, state.backends(None, q.cart_id), snapshot)
        out.append(LogRecord(request=q, response=to_logged_response(obs)))
    return RequestLog(out, source="recorded")


# ── persistence ───────────────────────────────────────────────────────────


def experiments_root(data_dir: Path) -> Path:
    return data_dir / "shadow" / "experiments"


def _dir(data_dir: Path, eid: str) -> Path:
    if not eid.startswith(EXPERIMENT_ID_PREFIX) or "/" in eid or ".." in eid or len(eid) > 40:
        raise KeyError(eid)
    return experiments_root(data_dir) / eid


def save_experiment(result: ExperimentResult, data_dir: Path) -> Path:
    root = _dir(data_dir, result.experiment.id)
    root.mkdir(parents=True, exist_ok=True)
    files = {
        "pairs.jsonl": "".join(p.model_dump_json() + "\n" for p in result.pairs),
        "examples.jsonl": "".join(json.dumps(e, sort_keys=True) + "\n" for e in result.examples),
        "experiment.json": result.experiment.model_dump_json(),
    }
    for name, text in files.items():  # experiment.json last: it marks the run complete
        tmp = root / f"{name}.tmp"
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(root / name)
    return root


def load_experiment(data_dir: Path, eid: str) -> ShadowExperiment:
    path = _dir(data_dir, eid) / "experiment.json"
    if not path.is_file():
        raise KeyError(eid)
    return ShadowExperiment.model_validate_json(path.read_bytes())


def load_pairs(data_dir: Path, eid: str) -> list[PairRecord]:
    path = _dir(data_dir, eid) / "pairs.jsonl"
    if not path.is_file():
        raise KeyError(eid)
    with path.open(encoding="utf-8") as fh:
        return [PairRecord.model_validate_json(line) for line in fh if line.strip()]


def load_example(data_dir: Path, eid: str, index: int) -> dict[str, Any] | None:
    path = _dir(data_dir, eid) / "examples.jsonl"
    if not path.is_file():
        raise KeyError(eid)
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            row = json.loads(line)
            if row.get("index") == index:
                return dict(row)
    return None


def list_experiments(data_dir: Path) -> list[ShadowExperimentSummary]:
    root = experiments_root(data_dir)
    if not root.is_dir():
        return []
    out = []
    for p in root.glob(f"{EXPERIMENT_ID_PREFIX}*/experiment.json"):
        try:
            out.append(summarize(ShadowExperiment.model_validate_json(p.read_bytes())))
        except (ValueError, OSError):
            continue
    return sorted(out, key=lambda s: s.created_at, reverse=True)
