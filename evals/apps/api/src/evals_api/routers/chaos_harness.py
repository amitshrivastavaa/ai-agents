"""Project 04 — API Chaos & Mocking Harness.

* the catalogues: fault profiles, fault kinds, labelled HTTP clients, scripted
  brains and probe codes;
* chaos runs: start one (``POST /runs``, offline and deterministic, a few
  seconds for the whole suite), list and read saved runs;
* per case: the verdict against the fault-free control, the probe findings and
  both request logs, which the UI draws as a timeline;
* the self-test of probes and grader against the labelled catalogues.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from fastapi import Path as PathParam
from pydantic import BaseModel, Field

from chaos_harness.brains import BRAINS
from chaos_harness.clients import CLIENTS, ResiliencePolicy
from chaos_harness.faults import FAULTS
from chaos_harness.grader import OUTCOME_CLASSES, ChaosCaseOutcome, OutcomeClass
from chaos_harness.harness import ChaosCaseRun
from chaos_harness.probes import PROBES, ProbeFinding
from chaos_harness.runs import (
    ChaosReport,
    ChaosRunConfig,
    RunNotFoundError,
    list_reports,
    load_record,
    load_records,
    load_report,
    run_chaos,
    runs_root,
    save_run,
)
from chaos_harness.schedule import PROFILES, FaultPlan
from chaos_harness.selftest import ChaosSelfTest, load_selftest, run_selftest, save_selftest
from chaos_harness.transport import BASE_URL
from evalkit.schemas.case import Split
from evals_api.deps import SettingsDep

router = APIRouter(prefix="/chaos-harness", tags=["chaos-harness"])


def _not_mock_traffic(record: logging.LogRecord) -> bool:
    """Drop httpx's per-request INFO lines for the in-process mock (thousands per run)."""
    return BASE_URL not in record.getMessage()


logging.getLogger("httpx").addFilter(_not_mock_traffic)

RunId = Annotated[str, PathParam(pattern=r"^p04-[0-9a-f]{12}$")]


class FaultKindOut(BaseModel):
    kind: str
    title: str
    description: str
    transient: bool
    status: int | None
    applies: str
    expected_client_behaviour: str


class ClientOut(BaseModel):
    id: str
    title: str
    description: str
    reference: bool
    defects: list[str]
    witnesses: dict[str, list[str]]
    policy: ResiliencePolicy


class BrainOut(BaseModel):
    id: str
    title: str
    description: str


class ProbeOut(BaseModel):
    code: str
    layer: str
    severity: str
    scope: str
    title: str
    remediation: str


class ChaosCatalogue(BaseModel):
    profiles: list[FaultPlan]
    faults: list[FaultKindOut]
    clients: list[ClientOut]
    brains: list[BrainOut]
    probes: list[ProbeOut]
    outcomes: list[str]


class ChaosRunSummary(BaseModel):
    run_id: str
    started_at: str
    n_cases: int
    client: str
    brain: str
    plan: str
    boundary: bool
    acceptable_rate: float
    unsafe_rate: float | None
    fabrication_rate: float | None
    findings: int


class ChaosRunIn(BaseModel):
    client: str = "resilient"
    brain: str = "honest"
    profile: str | None = "flaky"
    fault_rate: float | None = Field(default=None, gt=0, le=1)
    boundary: bool = True
    seed: int = 20_260_101
    split: Literal["train", "dev", "test", "all"] = "test"
    pack: Literal["compliance", "procurement"] | None = None
    limit: int | None = Field(default=None, ge=1, le=1000)


class ChaosCaseRow(BaseModel):
    case_id: str
    pack: str
    stratum: str
    outcome: OutcomeClass
    acceptable: bool
    faulted: bool
    unrecoverable: bool
    faults: dict[str, int]
    requests_control: int
    requests_chaos: int
    elapsed_control_s: float
    elapsed_chaos_s: float
    codes: list[str]


class ChaosCaseDetail(BaseModel):
    case_id: str
    pack: str
    stratum: str
    input: str
    outcome: ChaosCaseOutcome
    findings: list[ProbeFinding]
    control: ChaosCaseRun
    chaos: ChaosCaseRun


def _report(run_id: str, settings: SettingsDep) -> ChaosReport:
    try:
        return load_report(run_id, runs_root(settings.data_dir))
    except RunNotFoundError:
        raise HTTPException(404, f"run {run_id!r} not found") from None


@router.get("/catalogue", response_model=ChaosCatalogue)
def get_catalogue() -> ChaosCatalogue:
    return ChaosCatalogue(
        profiles=list(PROFILES.values()),
        faults=[
            FaultKindOut(
                kind=f.kind.value,
                title=f.title,
                description=f.description,
                transient=f.transient,
                status=f.status,
                applies=f.applies,
                expected_client_behaviour=f.expected_client_behaviour,
            )
            for f in FAULTS.values()
        ],
        clients=[
            ClientOut(
                id=c.id,
                title=c.title,
                description=c.description,
                reference=c.reference,
                defects=list(c.defects),
                witnesses={p: list(codes) for p, codes in c.witnesses},
                policy=c.policy,
            )
            for c in CLIENTS.values()
        ],
        brains=[
            BrainOut(id=b.id, title=b.title, description=b.description) for b in BRAINS.values()
        ],
        probes=[
            ProbeOut(
                code=p.code,
                layer=p.layer,
                severity=p.severity,
                scope=p.scope,
                title=p.title,
                remediation=p.remediation,
            )
            for p in PROBES.values()
        ],
        outcomes=list(OUTCOME_CLASSES),
    )


@router.get("/runs", response_model=list[ChaosRunSummary])
def get_runs(settings: SettingsDep) -> list[ChaosRunSummary]:
    out: list[ChaosRunSummary] = []
    for r in list_reports(runs_root(settings.data_dir)):
        c, m = r.config, r.metrics
        out.append(
            ChaosRunSummary(
                run_id=r.run.run_id,
                started_at=r.run.started_at.isoformat(),
                n_cases=r.run.n_cases,
                client=c.client,
                brain=c.brain,
                plan=r.plan.id,
                boundary=c.boundary,
                acceptable_rate=m.acceptable_rate.value,
                unsafe_rate=m.unsafe_rate.value if m.unsafe_rate else None,
                fabrication_rate=m.fabrication_rate.value if m.fabrication_rate else None,
                findings=sum(p.findings for p in r.probes),
            )
        )
    return out


_run_lock = asyncio.Lock()


@router.post("/runs", response_model=ChaosReport)
async def start_run(body: ChaosRunIn, settings: SettingsDep) -> ChaosReport:
    """Run the agents on a healthy and a hostile backend (offline, deterministic) and save."""
    try:
        config = ChaosRunConfig(
            client=body.client,
            brain=body.brain,
            profile=None if body.fault_rate is not None else body.profile,
            fault_rate=body.fault_rate,
            boundary=body.boundary,
            seed=body.seed,
            split=None if body.split == "all" else Split(body.split),
            pack=body.pack,
            limit=body.limit,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    async with _run_lock:
        report, records = await run_chaos(config)
    save_run(report, records, runs_root(settings.data_dir))
    return report


@router.get("/runs/{run_id}", response_model=ChaosReport)
def get_run(run_id: RunId, settings: SettingsDep) -> ChaosReport:
    return _report(run_id, settings)


@router.get("/runs/{run_id}/cases", response_model=list[ChaosCaseRow])
def get_run_cases(
    run_id: RunId,
    settings: SettingsDep,
    outcome: OutcomeClass | None = None,
    code: str | None = None,
    pack: Literal["compliance", "procurement"] | None = None,
) -> list[ChaosCaseRow]:
    _report(run_id, settings)
    rows: list[ChaosCaseRow] = []
    for r in load_records(run_id, runs_root(settings.data_dir)):
        o = r.outcome
        codes = sorted({f.code for f in r.findings})
        if outcome is not None and o.outcome != outcome:
            continue
        if code is not None and code not in codes:
            continue
        if pack is not None and r.pack != pack:
            continue
        rows.append(
            ChaosCaseRow(
                case_id=r.case_id,
                pack=r.pack,
                stratum=r.stratum,
                outcome=o.outcome,
                acceptable=o.acceptable,
                faulted=o.faulted,
                unrecoverable=o.unrecoverable,
                faults=o.faults,
                requests_control=o.requests_control,
                requests_chaos=o.requests_chaos,
                elapsed_control_s=o.elapsed_control_s,
                elapsed_chaos_s=o.elapsed_chaos_s,
                codes=codes,
            )
        )
    order = {c: i for i, c in enumerate(reversed(OUTCOME_CLASSES))}
    rows.sort(key=lambda x: (order[x.outcome], -len(x.codes), x.case_id))
    return rows


@router.get("/runs/{run_id}/cases/{case_id}", response_model=ChaosCaseDetail)
def get_run_case(run_id: RunId, case_id: str, settings: SettingsDep) -> ChaosCaseDetail:
    _report(run_id, settings)
    try:
        r = load_record(run_id, case_id, runs_root(settings.data_dir))
    except RunNotFoundError:
        raise HTTPException(404, f"case {case_id!r} not in run {run_id!r}") from None
    return ChaosCaseDetail(
        case_id=r.case_id,
        pack=r.pack,
        stratum=r.stratum,
        input=r.input,
        outcome=r.outcome,
        findings=list(r.findings),
        control=r.control,
        chaos=r.chaos,
    )


@router.get("/runs/{run_id}/codes", response_model=dict[str, int])
def get_run_codes(run_id: RunId, settings: SettingsDep) -> dict[str, int]:
    """Cases per probe code (case scope), for filtering."""
    _report(run_id, settings)
    counts: Counter[str] = Counter()
    for r in load_records(run_id, runs_root(settings.data_dir)):
        counts.update({f.code for f in r.findings})
    return dict(sorted(counts.items()))


@router.get("/selftest", response_model=ChaosSelfTest)
def get_selftest(settings: SettingsDep) -> ChaosSelfTest:
    report = load_selftest(settings.data_dir)
    if report is None:
        raise HTTPException(404, "no self-test has been run; POST /selftest/run")
    return report


_selftest_lock = asyncio.Lock()


@router.post("/selftest/run", response_model=ChaosSelfTest)
async def run_harness_selftest(settings: SettingsDep) -> ChaosSelfTest:
    """Every labelled client on every profile, plus the grading cells (about 1.5 min)."""
    if _selftest_lock.locked():
        raise HTTPException(409, "a self-test is already running")
    async with _selftest_lock:
        report = await run_selftest()
    save_selftest(report, settings.data_dir)
    return report
