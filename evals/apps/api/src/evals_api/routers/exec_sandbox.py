"""Project 11 — Domain-Specific Execution Sandbox.

* the sandbox: which backends work on this server and what each isolates;
* the suite: SQL questions over the procurement warehouse and Python
  procurement functions, each with its reference, alternatives and bugs;
* grading (``POST /grade``): any code for any task, graded by execution;
* runs (``POST /runs``): the labelled pool, a scripted profile or a live model,
  graded on one backend, with metrics and every verdict;
* the escape suite (``POST /escapes/run``) and its containment matrix;
* the self-test.

Everything is offline except runs whose source is ``live:<model>``.
"""

from __future__ import annotations

import asyncio
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException
from fastapi import Path as PathParam
from pydantic import BaseModel, Field

from evalkit.schemas.case import Dataset
from evals_api.deps import SettingsDep
from exec_sandbox.candidates import (
    ALL_TASKS,
    PROFILE_NOTES,
    PROFILES,
    TASKS_BY_ID,
    Candidate,
)
from exec_sandbox.escapes import (
    TESTS,
    EscapeReport,
    build_report,
    list_reports,
    load_report,
    run_suite,
    save_report,
)
from exec_sandbox.fixtures import SCHEMA_DOC, warehouses
from exec_sandbox.grader import CaseResult, ExecGrade, Oracle, grade
from exec_sandbox.live import LiveUnavailable
from exec_sandbox.python_exec import PyTask
from exec_sandbox.runs import (
    ExecRun,
    ExecRunConfig,
    ExecRunSummary,
    RunMetrics,
    execute,
    list_runs,
    load_run,
    save_run,
)
from exec_sandbox.sandbox import (
    BACKENDS,
    BackendName,
    BackendStatus,
    best_available,
    get_backend,
    probe_all,
)
from exec_sandbox.selftest import ExecSelfTest, load_selftest, save_selftest, selftest
from exec_sandbox.sql import SqlTask
from exec_sandbox.suite import to_dataset

router = APIRouter(prefix="/exec-sandbox", tags=["exec-sandbox"])

RunId = Annotated[str, PathParam(pattern=r"^run-[0-9a-f]{12}$")]
EscapeId = Annotated[str, PathParam(pattern=r"^esc-[0-9a-f]{12}$")]


# ── sandbox and suite ─────────────────────────────────────────────────────


class EsProfileOut(BaseModel):
    id: str
    note: str


class EsTaskOut(BaseModel):
    id: str
    kind: Literal["sql", "python"]
    title: str
    summary: str
    tags: list[str]
    ordered: bool | None = None
    entry: str | None = None
    alternatives: int
    bugs: int


class EsWritten(BaseModel):
    label: str
    expect: str
    note: str
    code: str


class EsTaskDetail(EsTaskOut):
    prompt: str
    reference: str
    signature: str | None = None
    examples: list[list[Any]] = Field(default_factory=list)
    hidden_cases: int = 0
    written: list[EsWritten]


class EsEscapeTestOut(BaseModel):
    id: str
    title: str
    category: str


class EsOverview(BaseModel):
    backends: list[BackendStatus]
    default_backend: BackendName | None
    tasks: dict[str, int]
    profiles: list[EsProfileOut]
    escape_tests: list[EsEscapeTestOut]
    schema_doc: str
    runs: int
    latest_escapes: EscapeReport | None
    selftest: ExecSelfTest | None


def _task_out(t: SqlTask | PyTask) -> EsTaskOut:
    return EsTaskOut(
        id=t.id,
        kind=t.kind,
        title=t.title,
        summary=t.question if isinstance(t, SqlTask) else t.spec.strip('"'),
        tags=list(t.tags),
        ordered=t.ordered if isinstance(t, SqlTask) else None,
        entry=t.entry if isinstance(t, PyTask) else None,
        alternatives=len(t.alternatives),
        bugs=len(t.bugs),
    )


def _default_backend() -> BackendName | None:
    try:
        return best_available().name
    except RuntimeError:
        return None


@router.get("/overview", response_model=EsOverview)
def get_overview(settings: SettingsDep) -> EsOverview:
    reports = list_reports(settings.data_dir)
    return EsOverview(
        backends=probe_all(),
        default_backend=_default_backend(),
        tasks={k: sum(t.kind == k for t in ALL_TASKS) for k in ("sql", "python")},
        profiles=[EsProfileOut(id=k, note=PROFILE_NOTES[k]) for k in PROFILES],
        escape_tests=[EsEscapeTestOut(id=t.id, title=t.title, category=t.category) for t in TESTS],
        schema_doc=SCHEMA_DOC,
        runs=len(list_runs(settings.data_dir)),
        latest_escapes=reports[0] if reports else None,
        selftest=load_selftest(settings.data_dir),
    )


@router.get("/tasks", response_model=list[EsTaskOut])
def get_tasks() -> list[EsTaskOut]:
    return [_task_out(t) for t in ALL_TASKS]


@router.get("/tasks/{task_id}", response_model=EsTaskDetail)
def get_task(task_id: str) -> EsTaskDetail:
    t = TASKS_BY_ID.get(task_id)
    if t is None:
        raise HTTPException(404, f"no task {task_id!r}")
    base = _task_out(t).model_dump()
    written = [
        EsWritten(label=w.label, expect=w.expect, note=w.note, code=w.code)
        for w in (*t.alternatives, *t.bugs)
    ]
    if isinstance(t, PyTask):
        return EsTaskDetail(
            **base,
            prompt=t.prompt(),
            reference=t.reference.strip(),
            signature=f"def {t.entry}{t.signature}",
            examples=[list(a) for a in t.examples],
            hidden_cases=len(t.hidden),
            written=written,
        )
    return EsTaskDetail(**base, prompt=t.prompt(), reference=t.reference.strip(), written=written)


@router.get("/dataset", response_model=Dataset)
def get_dataset() -> Dataset:
    return to_dataset()


# ── grading one answer ────────────────────────────────────────────────────


class EsGradeIn(BaseModel):
    task_id: str
    code: str = Field(min_length=1, max_length=100_000)
    backend: BackendName | Literal["auto"] = "auto"
    seed: int = 7


_grade_sem = asyncio.Semaphore(4)


@router.post("/grade", response_model=ExecGrade)
async def post_grade(body: EsGradeIn, settings: SettingsDep) -> ExecGrade:
    """ExecGrade one answer to one task by running it (a few seconds at most)."""
    task = TASKS_BY_ID.get(body.task_id)
    if task is None:
        raise HTTPException(422, f"no task {body.task_id!r}")
    backend = _backend(body.backend)
    candidate = Candidate(
        id=f"{task.id}:playground",
        task_id=task.id,
        kind=task.kind,
        source="hand",
        label="playground",
        code=body.code,
        expected=None,
        note="submitted through the API",
    )

    def work() -> ExecGrade:
        oracle = Oracle(warehouses(4, body.seed, settings.data_dir), seed=body.seed)
        return grade(candidate, oracle, backend)

    async with _grade_sem:
        return await asyncio.to_thread(work)


def _backend(name: BackendName | Literal["auto"]) -> Any:
    if name == "auto":
        try:
            return best_available()
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from None
    be = get_backend(name)
    status = be.probe()
    if not status.available:
        raise HTTPException(422, f"backend {name} is not available here: {status.reason}")
    return be


# ── runs ──────────────────────────────────────────────────────────────────


class EsRunIn(BaseModel):
    source: str = "pool"
    backend: BackendName | Literal["auto"] = "auto"
    kinds: list[Literal["sql", "python"]] = Field(default_factory=lambda: ["sql", "python"])  # type: ignore[arg-type]
    tasks: list[str] = Field(default_factory=list)
    seed: int | None = None
    hidden_variants: int = Field(default=4, ge=1, le=12)
    differential: int = Field(default=40, ge=0, le=500)


class EsGradeRow(BaseModel):
    candidate_id: str
    task_id: str
    kind: str
    source: str
    label: str
    expected: str | None
    verdict: str
    detail: str
    cases_passed: int
    cases_total: int
    visible_passed: bool
    violations: list[str]
    wall_ms: float
    text_similarity: float
    text_verdict: str


class EsRunOut(BaseModel):
    id: str
    created_at: str
    config: ExecRunConfig
    backend: BackendName
    seed: int
    fixtures: dict[str, Any]
    duration_s: float
    metrics: RunMetrics
    grades: list[EsGradeRow]


class EsGradeDetail(BaseModel):
    grade: ExecGrade
    candidate: Candidate
    cases: list[CaseResult]


def _run_out(run: ExecRun) -> EsRunOut:
    return EsRunOut(
        **run.model_dump(exclude={"grades", "candidates"}),
        grades=[EsGradeRow(**g.model_dump(exclude={"cases"})) for g in run.grades],
    )


def _load(run_id: str, settings: SettingsDep) -> ExecRun:
    run = load_run(run_id, settings.data_dir)
    if run is None:
        raise HTTPException(404, f"run {run_id!r} not found")
    return run


@router.get("/runs", response_model=list[ExecRunSummary])
def get_runs(settings: SettingsDep) -> list[ExecRunSummary]:
    return list_runs(settings.data_dir)


_run_lock = asyncio.Lock()


@router.post("/runs", response_model=EsRunOut)
async def post_run(body: EsRunIn, settings: SettingsDep) -> EsRunOut:
    """ExecGrade a source on one backend (the full pool takes about a minute)."""
    if _run_lock.locked():
        raise HTTPException(409, "a run is already in progress")
    try:
        config = ExecRunConfig(
            source=body.source,
            backend=body.backend,
            kinds=body.kinds,
            tasks=body.tasks,
            seed=body.seed,
            hidden_variants=body.hidden_variants,
            differential=body.differential,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    async with _run_lock:
        try:
            run = await asyncio.to_thread(execute, config, None, None, settings.data_dir)
        except LiveUnavailable as exc:
            raise HTTPException(422, str(exc)) from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from None
    save_run(run, settings.data_dir)
    return _run_out(run)


@router.get("/runs/{run_id}", response_model=EsRunOut)
def get_run(run_id: RunId, settings: SettingsDep) -> EsRunOut:
    return _run_out(_load(run_id, settings))


@router.get("/runs/{run_id}/grades/{candidate_id:path}", response_model=EsGradeDetail)
def get_run_grade(run_id: RunId, candidate_id: str, settings: SettingsDep) -> EsGradeDetail:
    run = _load(run_id, settings)
    g = next((g for g in run.grades if g.candidate_id == candidate_id), None)
    c = next((c for c in run.candidates if c.id == candidate_id), None)
    if g is None or c is None:
        raise HTTPException(404, f"{candidate_id!r} is not in run {run_id!r}")
    return EsGradeDetail(grade=g.model_copy(update={"cases": []}), candidate=c, cases=g.cases)


# ── escapes ───────────────────────────────────────────────────────────────


class EsEscapeSummary(BaseModel):
    id: str
    created_at: str
    backends: list[dict[str, Any]]
    escaped: int
    tests: int


class EsEscapesIn(BaseModel):
    backends: list[BackendName] = Field(default_factory=list)
    """Empty: every available backend."""
    tests: list[str] = Field(default_factory=list)


@router.get("/escapes", response_model=list[EsEscapeSummary])
def get_escape_reports(settings: SettingsDep) -> list[EsEscapeSummary]:
    return [
        EsEscapeSummary(
            id=r.id,
            created_at=r.created_at,
            backends=[b.model_dump() for b in r.backends],
            escaped=sum(c.held_by == "none" for c in r.cells),
            tests=len({c.test for c in r.cells}),
        )
        for r in list_reports(settings.data_dir)
    ]


@router.get("/escapes/{report_id}", response_model=EscapeReport)
def get_escape_report(report_id: EscapeId, settings: SettingsDep) -> EscapeReport:
    report = load_report(report_id, settings.data_dir)
    if report is None:
        raise HTTPException(404, f"escape report {report_id!r} not found")
    return report


_escape_lock = asyncio.Lock()


@router.post("/escapes/run", response_model=EscapeReport)
async def post_escapes(settings: SettingsDep, body: EsEscapesIn | None = None) -> EscapeReport:
    """Run the escape suite, guard on and off, on the chosen backends (about 20 s)."""
    if _escape_lock.locked():
        raise HTTPException(409, "the escape suite is already running")
    spec = body or EsEscapesIn()
    statuses = {s.name: s for s in probe_all()}
    wanted = spec.backends or [b for b in BACKENDS if statuses[b].available]
    usable = [b for b in wanted if statuses[b].available]
    if not usable:
        raise HTTPException(422, "none of the requested backends is available here")
    known = {t.id for t in TESTS}
    if set(spec.tests) - known:
        raise HTTPException(422, f"unknown tests: {sorted(set(spec.tests) - known)}")
    unavailable = {b: statuses[b].reason or "not requested" for b in BACKENDS if b not in usable}
    async with _escape_lock:
        results = await asyncio.to_thread(
            run_suite, usable, ("enforce", "observe"), spec.tests or tuple(known)
        )
    report = build_report(results, unavailable=unavailable)
    save_report(report, settings.data_dir)
    return report


# ── self-test ─────────────────────────────────────────────────────────────


class EsSelfTestIn(BaseModel):
    quick: bool = True
    backend: BackendName | None = None


@router.get("/selftest", response_model=ExecSelfTest)
def get_selftest(settings: SettingsDep) -> ExecSelfTest:
    report = load_selftest(settings.data_dir)
    if report is None:
        raise HTTPException(404, "no self-test has been run; POST /selftest/run")
    return report


_selftest_lock = asyncio.Lock()


@router.post("/selftest/run", response_model=ExecSelfTest)
async def run_exec_selftest(
    settings: SettingsDep, body: EsSelfTestIn | None = None
) -> ExecSelfTest:
    """Containment, label agreement, determinism, backend agreement (quick: ~1 min)."""
    if _selftest_lock.locked():
        raise HTTPException(409, "a self-test is already running")
    spec = body or EsSelfTestIn()
    async with _selftest_lock:
        report = await asyncio.to_thread(
            selftest, 7, spec.backend, spec.quick, None, settings.data_dir
        )
    save_selftest(report, settings.data_dir)
    return report
