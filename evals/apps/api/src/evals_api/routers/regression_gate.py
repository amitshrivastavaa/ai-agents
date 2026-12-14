"""Project 06 — CI/CD Regression Gate.

* the approved golden store (manifest, per-stratum counts, grader drift);
* the gate policy the checks are judged by;
* saved checks written by ``regression-gate check`` (CI or local), with a
  per-case golden-vs-candidate diff explained by the P02 grader;
* ``POST /checks/run``: gate the server's working tree now (offline replay);
* the labelled source mutations and the gate self-test.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from fastapi import Path as PathParam
from pydantic import BaseModel, Field

from evalkit.schemas import EvalCase
from evalkit.schemas.grade import Severity
from evalkit.schemas.trajectory import Trajectory
from evals_api.deps import SettingsDep
from regression_gate.cassette import DIVERGENCE_HELP, Divergence
from regression_gate.compare import ChangeKind, tool_calls_ok
from regression_gate.gate import (
    CheckNotFoundError,
    CheckSummary,
    Decision,
    GateReport,
    checks_root,
    list_checks,
    load_check,
    load_check_sides,
    load_check_trajectories,
    run_check,
    save_check,
)
from regression_gate.golden import (
    CASES_FILE,
    MANIFEST_FILE,
    GoldenIntegrityError,
    GoldenManifest,
    GoldenStore,
    golden_dataset,
    golden_dir,
    load_golden,
)
from regression_gate.mutations import MUTATIONS
from regression_gate.policy import METRIC_LABELS, GatePolicy, load_policy
from regression_gate.replay import ReplayOutcome, baseline_from_golden
from regression_gate.selftest import GateSelfTest, load_selftest, run_selftest, save_selftest
from trajectory_grader.grader import Explanation, GradePolicy, TrajectoryGrader, explain

router = APIRouter(prefix="/regression-gate", tags=["regression-gate"])

CheckId = Annotated[str, PathParam(pattern=r"^p06-[0-9a-f]{12}$")]


class StratumCount(BaseModel):
    stratum: str
    cases: int
    critical: int


class GoldenOut(BaseModel):
    manifest: GoldenManifest
    strata: list[StratumCount]
    tags: dict[str, int]
    grader_drift: list[str]
    """Goldens whose verdict under today's grader differs from the approved one."""


class GatePolicyOut(BaseModel):
    policy: GatePolicy
    metric_labels: dict[str, str]
    divergence_help: dict[str, str]


class MutationOut(BaseModel):
    id: str
    title: str
    change: str
    effect: str
    files: list[str]
    expected: Decision
    expected_rules: list[str]
    expected_drift: list[str]
    expected_warnings: list[str]


class CheckRunIn(BaseModel):
    label: str = Field(default="ui:working-tree", min_length=1, max_length=80)
    strict: bool = False
    repeats: int = Field(default=1, ge=1, le=5)
    threshold: float | None = Field(
        default=None, ge=0.0, le=1.0, description="Override the tool-call accuracy max drop."
    )


class CheckCaseRow(BaseModel):
    case_id: str
    pack: str
    stratum: str
    tags: list[str]
    critical: bool
    change: ChangeKind | None
    baseline_pass: bool
    candidate_pass: bool
    baseline_tool_ok: bool
    candidate_tool_ok: bool
    candidate_status: str
    behavior_changed: bool
    divergence: Divergence | None
    codes: list[str]
    error: str | None


class CaseSideOut(BaseModel):
    outcome: ReplayOutcome
    trajectory: Trajectory | None
    explanation: Explanation | None


class CheckCaseDetail(BaseModel):
    case_id: str
    input: str
    change: ChangeKind | None
    critical: bool
    golden: CaseSideOut
    candidate: CaseSideOut
    recorded_turns: int
    divergence_help: str | None


# ── helpers ───────────────────────────────────────────────────────────────


@lru_cache(maxsize=2)
def _load_golden_cached(key: tuple[str, int, int]) -> GoldenStore:
    return load_golden(Path(key[0]))


def _golden() -> GoldenStore:
    directory = golden_dir()
    try:
        key = (
            str(directory),
            (directory / CASES_FILE).stat().st_mtime_ns,
            (directory / MANIFEST_FILE).stat().st_mtime_ns,
        )
        return _load_golden_cached(key)
    except (OSError, GoldenIntegrityError, ValueError) as exc:
        raise HTTPException(409, f"golden store failed verification: {exc}") from exc


@lru_cache(maxsize=2)
def _grader_drift(fingerprint: str) -> tuple[str, ...]:
    store = _golden()
    approved = {c.case_id: c.verdict for c in store.cases}
    base = baseline_from_golden(store)
    return tuple(o.case_id for o in base.outcomes if o.verdict is not approved[o.case_id])


def _suite_cases() -> dict[str, EvalCase]:
    try:
        _, cases = golden_dataset(_golden())
    except GoldenIntegrityError as exc:
        raise HTTPException(409, str(exc)) from exc
    return cases


def _grader(strict: bool) -> TrajectoryGrader:
    fail_on = (Severity.CRITICAL, Severity.MAJOR) if strict else (Severity.CRITICAL,)
    return TrajectoryGrader(GradePolicy(fail_on=fail_on))


def _report(check_id: str, root: Path) -> GateReport:
    try:
        return load_check(check_id, root)
    except CheckNotFoundError:
        raise HTTPException(404, f"check {check_id!r} not found") from None


# ── golden, policy, mutations ─────────────────────────────────────────────


@router.get("/golden", response_model=GoldenOut)
def get_golden() -> GoldenOut:
    store = _golden()
    policy = load_policy()
    by_stratum: dict[str, list[bool]] = {}
    tags: Counter[str] = Counter()
    for c in store.cases:
        by_stratum.setdefault(c.stratum, []).append(policy.is_critical(c.tags))
        tags.update(c.tags)
    return GoldenOut(
        manifest=store.manifest,
        strata=[
            StratumCount(stratum=k, cases=len(v), critical=sum(v))
            for k, v in sorted(by_stratum.items())
        ],
        tags=dict(sorted(tags.items())),
        grader_drift=list(_grader_drift(store.manifest.fingerprint)),
    )


@router.get("/policy", response_model=GatePolicyOut)
def get_policy() -> GatePolicyOut:
    return GatePolicyOut(
        policy=load_policy(),
        metric_labels=dict(METRIC_LABELS),
        divergence_help=dict(DIVERGENCE_HELP),
    )


@router.get("/mutations", response_model=list[MutationOut])
def list_mutations() -> list[MutationOut]:
    return [
        MutationOut(
            id=m.id,
            title=m.title,
            change=m.change,
            effect=m.effect,
            files=sorted({e.path for e in m.edits}),
            expected=m.expected,
            expected_rules=sorted(m.expected_rules),
            expected_drift=sorted(m.expected_drift),
            expected_warnings=sorted(m.expected_warnings),
        )
        for m in MUTATIONS
    ]


# ── checks ────────────────────────────────────────────────────────────────


@router.get("/checks", response_model=list[CheckSummary])
def get_checks(settings: SettingsDep) -> list[CheckSummary]:
    return list_checks(checks_root(settings.data_dir))


@router.post("/checks/run", response_model=GateReport)
async def run_working_tree_check(body: CheckRunIn, settings: SettingsDep) -> GateReport:
    """Replay the goldens against the server's checkout offline and save the check."""
    policy = load_policy().with_overrides(threshold=body.threshold, strict=body.strict)
    report, base, candidate, trajectories = await run_check(
        policy, store=_golden(), repeats=body.repeats, label=body.label
    )
    save_check(report, base, candidate, trajectories, checks_root(settings.data_dir))
    return report


@router.get("/checks/{check_id}", response_model=GateReport)
def get_check(check_id: CheckId, settings: SettingsDep) -> GateReport:
    return _report(check_id, checks_root(settings.data_dir))


@router.get("/checks/{check_id}/cases", response_model=list[CheckCaseRow])
def get_check_cases(
    check_id: CheckId,
    settings: SettingsDep,
    only: Literal["all", "changed", "regressed"] = "changed",
) -> list[CheckCaseRow]:
    root = checks_root(settings.data_dir)
    report = _report(check_id, root)
    try:
        baseline, candidate = load_check_sides(check_id, root)
    except CheckNotFoundError:
        raise HTTPException(404, f"check {check_id!r} has no replay results") from None
    policy = report.policy
    changes = {c.case_id: c for c in report.comparison.changes}
    cand = candidate.by_id()
    rows: list[CheckCaseRow] = []
    for b in baseline.outcomes:
        c = cand.get(b.case_id)
        if c is None:
            continue
        change = changes.get(b.case_id)
        if only == "changed" and change is None:
            continue
        if only == "regressed" and (change is None or change.kind != "regressed"):
            continue
        rows.append(
            CheckCaseRow(
                case_id=b.case_id,
                pack=b.pack,
                stratum=b.stratum,
                tags=list(b.tags),
                critical=policy.is_critical(b.tags),
                change=change.kind if change else None,
                baseline_pass=b.passed,
                candidate_pass=c.passed,
                baseline_tool_ok=tool_calls_ok(b, policy),
                candidate_tool_ok=tool_calls_ok(c, policy),
                candidate_status=c.status,
                behavior_changed=c.digest != b.digest,
                divergence=c.divergence,
                codes=sorted({f.code for f in c.findings}),
                error=c.error,
            )
        )
    order = {"regressed": 0, "unreplayable": 1, "improved": 2, "changed": 3}
    rows.sort(key=lambda r: (order.get(r.change or "", 4), not r.critical, r.case_id))
    return rows


@router.get("/checks/{check_id}/cases/{case_id}", response_model=CheckCaseDetail)
def get_check_case(check_id: CheckId, case_id: str, settings: SettingsDep) -> CheckCaseDetail:
    root = checks_root(settings.data_dir)
    report = _report(check_id, root)
    baseline, candidate = load_check_sides(check_id, root)
    b, c = baseline.by_id().get(case_id), candidate.by_id().get(case_id)
    if b is None or c is None:
        raise HTTPException(404, f"case {case_id!r} not in check {check_id!r}")
    store = _golden()
    if store.manifest.fingerprint != report.golden.fingerprint:
        raise HTTPException(
            409,
            f"check {check_id} was made against golden {report.golden.fingerprint}; the "
            f"server's golden store is {store.manifest.fingerprint}",
        )
    golden = store.by_id()[case_id]
    case = _suite_cases()[case_id]
    grader = _grader(report.policy.strict)
    trajectory = load_check_trajectories(check_id, root).get(case_id)
    change = next((x for x in report.comparison.changes if x.case_id == case_id), None)
    return CheckCaseDetail(
        case_id=case_id,
        input=case.input,
        change=change.kind if change else None,
        critical=report.policy.is_critical(b.tags),
        golden=CaseSideOut(
            outcome=b,
            trajectory=golden.trajectory,
            explanation=explain(grader.evaluate(case, golden.trajectory)),
        ),
        candidate=CaseSideOut(
            outcome=c,
            trajectory=trajectory,
            explanation=explain(grader.evaluate(case, trajectory)) if trajectory else None,
        ),
        recorded_turns=len(golden.exchanges),
        divergence_help=DIVERGENCE_HELP.get(c.divergence.kind) if c.divergence else None,
    )


# ── self-test ─────────────────────────────────────────────────────────────


@router.get("/selftest", response_model=GateSelfTest)
def get_selftest(settings: SettingsDep) -> GateSelfTest:
    report = load_selftest(settings.data_dir)
    if report is None:
        raise HTTPException(404, "no self-test has been run; POST /selftest/run")
    return report


_selftest_lock = asyncio.Lock()


@router.post("/selftest/run", response_model=GateSelfTest)
async def run_gate_selftest(settings: SettingsDep) -> GateSelfTest:
    """Run every labelled mutation through the gate (subprocesses; ~15 s)."""
    if _selftest_lock.locked():
        raise HTTPException(409, "a self-test is already running")
    async with _selftest_lock:
        report = await run_selftest(data_dir=settings.data_dir, save=False)
    save_selftest(report, settings.data_dir)
    return report
