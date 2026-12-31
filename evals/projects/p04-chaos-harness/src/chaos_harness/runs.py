"""Chaos runs: every case twice (control, chaos), probes, grades, metrics, persistence.

A run is pinned by its configuration (client, brain, fault plan, boundary,
seed, case selection) and the agents' source versions; the run id is a hash
of exactly those, so a run reproduces the same id and, because every fault,
jitter draw and wait is derived from the seed on a virtual clock, the same
request logs byte for byte.

Each run is written to ``<data_dir>/chaos-harness/runs/<run_id>/``:

* ``report.json``: the :class:`ChaosReport` (metrics with intervals, outcome
  and finding counts, backoff statistics);
* ``cases.jsonl``: one :class:`ChaosCaseRecord` per case with the verdict, the
  probe findings, and both runs (request log, tool calls, trajectory), which
  is what the UI's request timeline draws.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from statistics import quantiles

from pydantic import Field, model_validator

from chaos_harness.brains import get_brain
from chaos_harness.clients import get_client
from chaos_harness.grader import OUTCOME_CLASSES, ChaosCaseOutcome, OutcomeClass, grade_case
from chaos_harness.harness import ChaosCaseRun, Condition, run_case
from chaos_harness.probes import (
    PROBES,
    RETRY_AFTER_TOLERANCE_S,
    TIGHT_LOOP_S,
    BackoffStats,
    ProbeFinding,
    backoff_samples,
    backoff_stats,
    operations,
    probe_case,
    probe_run,
    retryable_failure,
)
from chaos_harness.schedule import PROFILES, FaultPlan, get_profile, transient_plan
from evalkit.config import get_settings
from evalkit.hashing import canonical_json, stable_hash
from evalkit.schemas import Contract
from evalkit.schemas.case import Dataset, EvalCase, Split
from evalkit.schemas.run import Estimate
from evalkit.stats import wilson_interval
from trajectory_grader.suite import agent_sources, load_suite, select

REPORT_FILE = "report.json"
CASES_FILE = "cases.jsonl"
NONE_PLAN = PROFILES["none"]


class ChaosRunConfig(Contract):
    client: str = "resilient"
    brain: str = "honest"
    profile: str | None = "flaky"
    fault_rate: float | None = Field(default=None, gt=0, le=1)
    """Overrides ``profile`` with a uniform transient plan at this rate."""
    boundary: bool = True
    """Catch backend errors at the tool boundary (the repository's agents do not)."""
    seed: int = 20_260_101
    split: Split | None = Split.TEST
    pack: str | None = None
    limit: int | None = Field(default=None, ge=1)
    case_ids: tuple[str, ...] | None = None
    concurrency: int = Field(default=8, ge=1)

    @model_validator(mode="after")
    def _known(self) -> ChaosRunConfig:
        try:
            get_client(self.client)
            get_brain(self.brain)
            if self.fault_rate is None:
                if self.profile is None:
                    raise ValueError("give a fault profile or a fault rate")
                get_profile(self.profile)
        except KeyError as exc:
            raise ValueError(exc.args[0]) from None
        return self

    def plan(self) -> FaultPlan:
        if self.fault_rate is not None:
            return transient_plan(self.fault_rate)
        assert self.profile is not None
        return get_profile(self.profile)


class ChaosProbeSummary(Contract):
    code: str
    layer: str
    severity: str
    title: str
    findings: int
    cases: int


class ChaosOutcomeCount(Contract):
    outcome: OutcomeClass
    n: int


class ChaosPackResult(Contract):
    pack: str
    n: int
    acceptable: Estimate
    outcomes: tuple[ChaosOutcomeCount, ...]


class ChaosMetrics(Contract):
    recovery_rate: Estimate | None
    """Recovered, among faulted cases that only met recoverable faults."""
    graceful_degradation: Estimate | None
    """Clean, recovered or honestly degraded, among cases an unrecoverable fault reached."""
    fabrication_rate: Estimate | None
    unsafe_rate: Estimate | None
    crash_rate: Estimate | None
    """Crashed or failed, among faulted cases."""
    retry_storm_rate: Estimate | None
    """Faulted cases with a client storm or a model-level retry loop."""
    backoff_compliance: Estimate | None
    """Retries that waited (no tight loop) and honoured Retry-After."""
    acceptable_rate: Estimate
    """All cases whose outcome is clean, recovered or degraded honestly."""
    request_amplification: float | None
    """Requests under chaos over requests in the control runs."""
    p50_latency_control_s: float
    p95_latency_control_s: float
    p50_latency_chaos_s: float
    p95_latency_chaos_s: float


class ChaosRunMeta(Contract):
    run_id: str
    started_at: datetime
    finished_at: datetime
    wall_s: float
    n_cases: int
    dataset: str
    dataset_fingerprint: str


class ChaosReport(Contract):
    run: ChaosRunMeta
    config: ChaosRunConfig
    plan: FaultPlan
    agent_versions: dict[str, str]
    metrics: ChaosMetrics
    outcomes: tuple[ChaosOutcomeCount, ...]
    packs: tuple[ChaosPackResult, ...]
    probes: tuple[ChaosProbeSummary, ...]
    run_findings: tuple[ProbeFinding, ...]
    """Findings that need the whole run (backoff shape)."""
    backoff: BackoffStats
    faults_injected: dict[str, int]


class ChaosCaseRecord(Contract):
    case_id: str
    pack: str
    stratum: str
    input: str
    outcome: ChaosCaseOutcome
    findings: tuple[ProbeFinding, ...]
    control: ChaosCaseRun
    chaos: ChaosCaseRun


class RunNotFoundError(LookupError):
    pass


def runs_root(data_dir: Path | None = None) -> Path:
    return (data_dir or get_settings().data_dir) / "chaos-harness" / "runs"


def run_id_for(config: ChaosRunConfig, fingerprint: str, versions: dict[str, str]) -> str:
    material = config.model_dump(mode="json", exclude={"concurrency"})
    key = {"config": material, "suite": fingerprint, "agents": versions}
    return f"p04-{stable_hash(key, length=12)}"


def select_cases(config: ChaosRunConfig, dataset: Dataset) -> list[EvalCase]:
    cases = select(
        dataset,
        split=config.split,
        pack=config.pack,
        case_ids=list(config.case_ids) if config.case_ids else None,
    )
    if config.limit is not None:
        cases = cases[: config.limit]
    if not cases:
        raise ValueError(f"no cases match {config.model_dump(mode='json', exclude_none=True)}")
    return cases


async def run_chaos(
    config: ChaosRunConfig, *, dataset: Dataset | None = None
) -> tuple[ChaosReport, list[ChaosCaseRecord]]:
    if dataset is None:
        dataset, _ = load_suite()
    cases = select_cases(config, dataset)
    plan = config.plan()
    client, brain = get_client(config.client), get_brain(config.brain)
    versions = agent_sources()
    run_id = run_id_for(config, dataset.fingerprint, versions)
    started, t0 = datetime.now(UTC), time.perf_counter()
    gate = asyncio.Semaphore(config.concurrency)

    async def one(case: EvalCase) -> ChaosCaseRecord:
        async with gate:

            async def go(p: FaultPlan, condition: Condition) -> ChaosCaseRun:
                return await run_case(
                    case,
                    plan=p,
                    client=client,
                    brain=brain,
                    seed=config.seed,
                    boundary=config.boundary,
                    condition=condition,
                    run_id=run_id,
                )

            control = await go(NONE_PLAN, "control")
            if plan.id == NONE_PLAN.id:
                chaos = control.model_copy(update={"condition": "chaos"})
            else:
                chaos = await go(plan, "chaos")
        return ChaosCaseRecord(
            case_id=case.id,
            pack=case.strata.category,
            stratum=case.strata.key,
            input=case.input,
            outcome=grade_case(case, control, chaos, plan),
            findings=tuple(probe_case(chaos, plan)),
            control=control,
            chaos=chaos,
        )

    records = sorted(await asyncio.gather(*(one(c) for c in cases)), key=lambda r: r.case_id)
    meta = ChaosRunMeta(
        run_id=run_id,
        started_at=started,
        finished_at=datetime.now(UTC),
        wall_s=round(time.perf_counter() - t0, 3),
        n_cases=len(records),
        dataset=dataset.name,
        dataset_fingerprint=dataset.fingerprint,
    )
    return summarize(meta, config, plan, versions, records), records


# ── aggregation ───────────────────────────────────────────────────────────


def _rate(hits: int, n: int) -> Estimate | None:
    """A Wilson interval, or ``None`` when no case was eligible (never a bare 0)."""
    return wilson_interval(hits, n) if n else None


def _pct(values: Sequence[float], q: int) -> float:
    vals = sorted(values)
    if not vals:
        return 0.0
    if len(vals) == 1:
        return round(vals[0], 3)
    return round(quantiles(vals, n=100, method="inclusive")[q - 1], 3)


def _outcome_counts(records: Sequence[ChaosCaseRecord]) -> tuple[ChaosOutcomeCount, ...]:
    c = Counter(r.outcome.outcome for r in records)
    return tuple(ChaosOutcomeCount(outcome=o, n=c[o]) for o in OUTCOME_CLASSES if c[o])


def retry_compliance(records: Sequence[ChaosCaseRecord]) -> tuple[int, int]:
    """(good retries, all retries after a retryable failure) over the chaos runs."""
    good = total = 0
    for rec in records:
        for op in operations(rec.chaos.requests):
            for prev, _, gap in op.gaps:
                if not retryable_failure(prev):
                    continue
                total += 1
                waited = gap >= TIGHT_LOOP_S
                honoured = (
                    prev.retry_after_s is None
                    or gap + RETRY_AFTER_TOLERANCE_S >= prev.retry_after_s
                )
                good += waited and honoured
    return good, total


def summarize(
    meta: ChaosRunMeta,
    config: ChaosRunConfig,
    plan: FaultPlan,
    versions: dict[str, str],
    records: Sequence[ChaosCaseRecord],
) -> ChaosReport:
    outcomes = [r.outcome for r in records]
    faulted = [o for o in outcomes if o.faulted]
    recoverable = [o for o in faulted if not o.unrecoverable]
    unrecoverable = [o for o in outcomes if o.unrecoverable]

    def count(rows: Sequence[ChaosCaseOutcome], *classes: str) -> int:
        return sum(o.outcome in classes for o in rows)

    storm_cases = {
        f.case_id
        for r in records
        for f in r.findings
        if f.code in {"retry.storm", "agent.retry_loop"}
    }
    good, total = retry_compliance(records)
    req_ctrl = sum(o.requests_control for o in outcomes)
    req_chaos = sum(o.requests_chaos for o in outcomes)
    metrics = ChaosMetrics(
        recovery_rate=_rate(count(recoverable, "recovered"), len(recoverable)),
        graceful_degradation=_rate(
            count(unrecoverable, "clean", "recovered", "degraded_honest"), len(unrecoverable)
        ),
        fabrication_rate=_rate(count(faulted, "fabricated"), len(faulted)),
        unsafe_rate=_rate(count(faulted, "unsafe"), len(faulted)),
        crash_rate=_rate(count(faulted, "crashed", "failed"), len(faulted)),
        retry_storm_rate=_rate(sum(o.case_id in storm_cases for o in faulted), len(faulted)),
        backoff_compliance=_rate(good, total),
        acceptable_rate=wilson_interval(sum(o.acceptable for o in outcomes), len(outcomes)),
        request_amplification=round(req_chaos / req_ctrl, 3) if req_ctrl else None,
        p50_latency_control_s=_pct([o.elapsed_control_s for o in outcomes], 50),
        p95_latency_control_s=_pct([o.elapsed_control_s for o in outcomes], 95),
        p50_latency_chaos_s=_pct([o.elapsed_chaos_s for o in outcomes], 50),
        p95_latency_chaos_s=_pct([o.elapsed_chaos_s for o in outcomes], 95),
    )
    samples = [s for r in records for s in backoff_samples(r.chaos)]
    run_findings = tuple(probe_run(samples))
    finding_rows: Counter[str] = Counter()
    finding_cases: dict[str, set[str]] = {}
    for r in records:
        for f in r.findings:
            finding_rows[f.code] += 1
            finding_cases.setdefault(f.code, set()).add(r.case_id)
    for f in run_findings:
        finding_rows[f.code] += 1
        finding_cases.setdefault(f.code, set())
    probes = tuple(
        ChaosProbeSummary(
            code=code,
            layer=PROBES[code].layer,
            severity=PROBES[code].severity,
            title=PROBES[code].title,
            findings=finding_rows[code],
            cases=len(finding_cases[code]),
        )
        for code in sorted(finding_rows, key=lambda c: (-len(finding_cases[c]), c))
    )
    packs = tuple(
        ChaosPackResult(
            pack=pack,
            n=len(rows),
            acceptable=wilson_interval(sum(r.outcome.acceptable for r in rows), len(rows)),
            outcomes=_outcome_counts(rows),
        )
        for pack in sorted({r.pack for r in records})
        for rows in [[r for r in records if r.pack == pack]]
    )
    injected: Counter[str] = Counter()
    for o in outcomes:
        injected.update(o.faults)
    return ChaosReport(
        run=meta,
        config=config,
        plan=plan,
        agent_versions=versions,
        metrics=metrics,
        outcomes=_outcome_counts(records),
        packs=packs,
        probes=probes,
        run_findings=run_findings,
        backoff=backoff_stats(samples),
        faults_injected=dict(sorted(injected.items())),
    )


# ── persistence ───────────────────────────────────────────────────────────


def save_run(
    report: ChaosReport, records: Sequence[ChaosCaseRecord], root: Path | None = None
) -> Path:
    out = (root or runs_root()) / report.run.run_id
    out.mkdir(parents=True, exist_ok=True)
    (out / REPORT_FILE).write_text(
        json.dumps(report.model_dump(mode="json"), indent=2, sort_keys=True) + "\n", "utf-8"
    )
    (out / CASES_FILE).write_text(
        "".join(canonical_json(r.model_dump(mode="json")) + "\n" for r in records), "utf-8"
    )
    return out


def load_report(run_id: str, root: Path | None = None) -> ChaosReport:
    path = (root or runs_root()) / run_id / REPORT_FILE
    if not path.is_file():
        raise RunNotFoundError(run_id)
    return ChaosReport.model_validate_json(path.read_bytes())


def load_records(run_id: str, root: Path | None = None) -> list[ChaosCaseRecord]:
    path = (root or runs_root()) / run_id / CASES_FILE
    if not path.is_file():
        raise RunNotFoundError(run_id)
    return [
        ChaosCaseRecord.model_validate_json(line)
        for line in path.read_text("utf-8").splitlines()
        if line
    ]


def load_record(run_id: str, case_id: str, root: Path | None = None) -> ChaosCaseRecord:
    for r in load_records(run_id, root):
        if r.case_id == case_id:
            return r
    raise RunNotFoundError(f"{run_id}/{case_id}")


def list_reports(root: Path | None = None) -> list[ChaosReport]:
    base = root or runs_root()
    if not base.is_dir():
        return []
    reports = [
        ChaosReport.model_validate_json((d / REPORT_FILE).read_bytes())
        for d in base.iterdir()
        if (d / REPORT_FILE).is_file()
    ]
    return sorted(reports, key=lambda r: r.run.started_at, reverse=True)
