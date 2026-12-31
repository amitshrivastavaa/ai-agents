"""Project 02 — Step-Level Trajectory Grader.

* the trajectory suite (manifest, paged cases, per-case spec);
* the scripted policies — the reference and every labelled fault;
* ``POST /simulate``: run one scripted policy on one case through the real
  agent code and return the trajectory with its graded explanation;
* ``POST /grade``: grade any trajectory (e.g. captured in production)
  against a suite case;
* the grader self-test (cached per suite fingerprint);
* saved runs written by ``trajectory-grader run``.

Live-model runs stay in the CLI: they cost money and take minutes.
"""

from __future__ import annotations

import asyncio
from functools import lru_cache
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from evalkit.schemas import Dataset, Difficulty, EvalCase, Split, Verdict
from evalkit.schemas.grade import Severity
from evalkit.schemas.trajectory import Trajectory
from evals_api.deps import SettingsDep
from trajectory_grader.faults import FAULTS, REFERENCE_ID
from trajectory_grader.grader import (
    Explanation,
    GradePolicy,
    ReferenceStepView,
    TrajectoryGrader,
    explain,
    spec_for,
)
from trajectory_grader.runs import (
    RunNotFoundError,
    TrajectoryRunReport,
    list_reports,
    load_records,
    load_report,
    runs_root,
)
from trajectory_grader.selftest import SelfTestReport, run_selftest, simulate
from trajectory_grader.spec import TrajectorySpec
from trajectory_grader.suite import (
    CASES_FILE,
    MANIFEST_FILE,
    SuiteIntegrityError,
    SuiteManifest,
    agent_sources,
    load_suite,
    suite_dir,
)

router = APIRouter(prefix="/trajectory", tags=["trajectory-grader"])


class SuiteOut(BaseModel):
    manifest: SuiteManifest
    stale_agents: list[str]
    """Agents whose sources changed since the suite was built (its oracle may be stale)."""


class CaseSummary(BaseModel):
    id: str
    pack: str
    difficulty: Difficulty
    split: Split
    tags: list[str]
    input: str
    reference_steps: int
    expected_answer: Any


class TrajectoryCasePage(BaseModel):
    total: int
    offset: int
    limit: int
    items: list[CaseSummary]


class CaseDetail(BaseModel):
    case: CaseSummary
    agent_context: dict[str, Any]
    spec: TrajectorySpec
    reference: list[ReferenceStepView]
    policies: list[str]
    """Scripted policies applicable to this case (reference first)."""


class PolicyOut(BaseModel):
    id: str
    agent: str | None
    description: str
    expected_codes: list[str]
    expected_verdict: Verdict | None
    right_answer: bool
    applicable_cases: int


class SimulateIn(BaseModel):
    case_id: str
    policy: str = Field(default=REFERENCE_ID, description="'reference' or a fault id.")
    strict: bool = False


class SimulationOut(BaseModel):
    policy: str
    trajectory: Trajectory
    explanation: Explanation


class GradeIn(BaseModel):
    case_id: str
    trajectory: Trajectory
    strict: bool = False


class RunCaseRow(BaseModel):
    case_id: str
    pack: str
    stratum: str
    verdict: Verdict
    score: float
    codes: list[str]
    rationale: str | None


class RunCaseDetail(BaseModel):
    case_id: str
    trajectory: Trajectory | None
    explanation: Explanation | None
    rationale: str | None


# ── helpers ───────────────────────────────────────────────────────────────


@lru_cache(maxsize=2)
def _load_suite_cached(key: tuple[int, int]) -> tuple[Dataset, SuiteManifest]:
    return load_suite()


def _suite() -> tuple[Dataset, SuiteManifest]:
    directory = suite_dir()
    try:
        key = (
            (directory / CASES_FILE).stat().st_mtime_ns,
            (directory / MANIFEST_FILE).stat().st_mtime_ns,
        )
        return _load_suite_cached(key)
    except (OSError, SuiteIntegrityError, ValueError) as exc:
        raise HTTPException(409, f"trajectory suite failed verification: {exc}") from exc


def _case(case_id: str) -> EvalCase:
    dataset, _ = _suite()
    for c in dataset.cases:
        if c.id == case_id:
            return c
    raise HTTPException(404, f"case {case_id!r} not found")


def _summary(case: EvalCase) -> CaseSummary:
    return CaseSummary(
        id=case.id,
        pack=case.strata.category,
        difficulty=case.strata.difficulty,
        split=case.split,
        tags=list(case.strata.tags),
        input=case.input,
        reference_steps=spec_for(case).reference_call_count,
        expected_answer=case.expected.answer,
    )


def _grader(strict: bool) -> TrajectoryGrader:
    fail_on = (Severity.CRITICAL, Severity.MAJOR) if strict else (Severity.CRITICAL,)
    return TrajectoryGrader(GradePolicy(fail_on=fail_on))


def _policies_for(case: EvalCase) -> list[str]:
    return [REFERENCE_ID, *(f.id for f in FAULTS if f.applies(case))]


@lru_cache(maxsize=4)
def _selftest_cached(fingerprint: str, split: Split | None) -> SelfTestReport:
    dataset, _ = _suite()
    return asyncio.run(run_selftest(dataset=dataset, split=split))


# ── suite ─────────────────────────────────────────────────────────────────


@router.get("/suite", response_model=SuiteOut)
def get_suite() -> SuiteOut:
    _, manifest = _suite()
    current = agent_sources()
    stale = sorted(k for k, v in manifest.agent_sources.items() if current.get(k) != v)
    return SuiteOut(manifest=manifest, stale_agents=stale)


@router.get("/suite/cases", response_model=TrajectoryCasePage)
def list_cases(
    pack: str | None = None,
    split: Split | None = None,
    difficulty: Difficulty | None = None,
    tag: str | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> TrajectoryCasePage:
    dataset, _ = _suite()
    needle = (q or "").casefold()
    rows = [
        c
        for c in dataset.cases
        if (pack is None or c.strata.category == pack)
        and (split is None or c.split is split)
        and (difficulty is None or c.strata.difficulty is difficulty)
        and (tag is None or tag in c.strata.tags)
        and (not needle or needle in c.id.casefold() or needle in c.input.casefold())
    ]
    return TrajectoryCasePage(
        total=len(rows),
        offset=offset,
        limit=limit,
        items=[_summary(c) for c in rows[offset : offset + limit]],
    )


@router.get("/suite/cases/{case_id}", response_model=CaseDetail)
def get_case(case_id: str) -> CaseDetail:
    case = _case(case_id)
    spec = spec_for(case)
    preconditions: dict[str, list[str]] = {}
    for c in spec.order:
        preconditions.setdefault(c.after, []).append(" | ".join(c.before))
    reference = [
        ReferenceStepView(
            step_id=sid,
            pattern=spec.step(sid).call.describe(),
            description=spec.step(sid).description,
            required=spec.step(sid).required_count,
            max_count=spec.step(sid).max_count,
            calls=(),
            missing=0,
            preconditions=tuple(preconditions.get(sid, ())),
        )
        for sid in spec.linearize()
    ]
    return CaseDetail(
        case=_summary(case),
        agent_context=case.agent_context,
        spec=spec,
        reference=reference,
        policies=_policies_for(case),
    )


# ── policies, simulation, grading ─────────────────────────────────────────


@router.get("/policies", response_model=list[PolicyOut])
def list_policies() -> list[PolicyOut]:
    dataset, _ = _suite()
    out = [
        PolicyOut(
            id=REFERENCE_ID,
            agent=None,
            description="follows every documented rule; must pass every case with no findings",
            expected_codes=[],
            expected_verdict=Verdict.PASS,
            right_answer=True,
            applicable_cases=len(dataset.cases),
        )
    ]
    out += [
        PolicyOut(
            id=f.id,
            agent=f.agent,
            description=f.description,
            expected_codes=sorted(f.expected_codes),
            expected_verdict=f.expected_verdict,
            right_answer=f.right_answer,
            applicable_cases=sum(f.applies(c) for c in dataset.cases),
        )
        for f in FAULTS
    ]
    return out


@router.post("/simulate", response_model=SimulationOut)
async def simulate_case(body: SimulateIn) -> SimulationOut:
    case = _case(body.case_id)
    if body.policy not in _policies_for(case):
        raise HTTPException(422, f"policy {body.policy!r} does not apply to {body.case_id}")
    trajectory, evaluation = await simulate(
        case, f"scripted:{body.policy}", grader=_grader(body.strict)
    )
    return SimulationOut(policy=body.policy, trajectory=trajectory, explanation=explain(evaluation))


@router.post("/grade", response_model=Explanation)
def grade_trajectory(body: GradeIn) -> Explanation:
    case = _case(body.case_id)
    if body.trajectory.case_id != case.id:
        raise HTTPException(422, "trajectory.case_id does not match case_id")
    return explain(_grader(body.strict).evaluate(case, body.trajectory))


@router.get("/selftest", response_model=SelfTestReport)
def get_selftest(split: Split | None = None) -> SelfTestReport:
    dataset, _ = _suite()
    return _selftest_cached(dataset.fingerprint, split)


# ── saved runs ────────────────────────────────────────────────────────────


@router.get("/runs", response_model=list[TrajectoryRunReport])
def list_runs(settings: SettingsDep) -> list[TrajectoryRunReport]:
    return list_reports(runs_root(settings.data_dir))


@router.get("/runs/{run_id}", response_model=TrajectoryRunReport)
def get_run(run_id: str, settings: SettingsDep) -> TrajectoryRunReport:
    try:
        return load_report(run_id, runs_root(settings.data_dir))
    except RunNotFoundError:
        raise HTTPException(404, f"run {run_id!r} not found") from None


@router.get("/runs/{run_id}/cases", response_model=list[RunCaseRow])
def list_run_cases(run_id: str, settings: SettingsDep) -> list[RunCaseRow]:
    try:
        records = load_records(run_id, runs_root(settings.data_dir))
    except RunNotFoundError:
        raise HTTPException(404, f"run {run_id!r} not found") from None
    return [
        RunCaseRow(
            case_id=r.case_id,
            pack=r.pack,
            stratum=r.stratum,
            verdict=r.grade.verdict,
            score=r.grade.score,
            codes=sorted({f.code for f in r.grade.findings}),
            rationale=r.grade.rationale,
        )
        for r in records
    ]


@router.get("/runs/{run_id}/cases/{case_id}", response_model=RunCaseDetail)
def get_run_case(run_id: str, case_id: str, settings: SettingsDep) -> RunCaseDetail:
    root = runs_root(settings.data_dir)
    try:
        report = load_report(run_id, root)
        records = load_records(run_id, root)
    except RunNotFoundError:
        raise HTTPException(404, f"run {run_id!r} not found") from None
    record = next((r for r in records if r.case_id == case_id), None)
    if record is None:
        raise HTTPException(404, f"case {case_id!r} not in run {run_id!r}")
    if record.trajectory is None:
        return RunCaseDetail(
            case_id=case_id, trajectory=None, explanation=None, rationale=record.grade.rationale
        )
    explanation = explain(_grader(report.config.strict).evaluate(_case(case_id), record.trajectory))
    return RunCaseDetail(
        case_id=case_id,
        trajectory=record.trajectory,
        explanation=explanation,
        rationale=record.grade.rationale,
    )
