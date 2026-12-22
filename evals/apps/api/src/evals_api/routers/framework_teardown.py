"""Project 12: a pre-registered teardown of LangChain's ``create_agent`` runtime.

* the plan (``/prereg``), with its committed hash and whether it still matches;
* the six framework environments, and the probes with their arms;
* studies: started in the background (``POST /studies``, progress at ``/job``),
  listed, and opened with the analysis recomputed from the stored episodes;
* per study, the episodes (filterable), any one trajectory with each model call's
  input resolved, the figures as SVG and the generated Markdown report;
* ``replay`` re-runs one stored episode and compares the trajectory hash;
* the planted-defect self-test.

No real model is called anywhere: scripted policies play the model, so results describe
the agent runtime and not model quality. Every payload says so.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Response
from fastapi import Path as PathParam
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from evalkit.config import Settings
from evals_api.deps import SettingsDep
from framework_teardown.analysis import Analysis, analyse
from framework_teardown.environments import (
    ENV_KEYS,
    ENVIRONMENTS,
    PRIMARY_VERSION,
    EnvBuildError,
    EnvInfo,
    EnvSpec,
    list_envs,
)
from framework_teardown.harness import REFERENCE, EpisodeRecord, replay_episode
from framework_teardown.prereg import PreregStatus, check
from framework_teardown.probekit.probes import CONFIRMATORY_PROBES, PROBES
from framework_teardown.report import build_figures, render_markdown
from framework_teardown.selftest import SelftestReport, load_selftest, run_selftest, save_selftest
from framework_teardown.study import (
    Study,
    StudyError,
    StudySpec,
    TeardownStudySummary,
    episode_count,
    list_studies,
    load,
    load_episodes,
    load_trajectory,
    run_study,
)

router = APIRouter(prefix="/framework-teardown", tags=["framework-teardown"])

StudyId = Annotated[str, PathParam(pattern=r"^ft-[0-9a-f]{12}$")]

NOTE = (
    "No real model is called: scripted policies play the model and an in-repo reference "
    "loop is the control, so results describe the agent runtime, not model quality."
)


# ── overview ──────────────────────────────────────────────────────────────


class FtArm(BaseModel):
    id: str
    runtime: str
    label: str
    requires: list[str]


class FtProbe(BaseModel):
    id: str
    hypothesis: str
    title: str
    claim: str
    primary_outcome: str
    confirmatory: bool
    arms: list[FtArm]
    episodes: int
    """Episodes per environment for the framework arms, at full scale."""


class FtEnvironment(BaseModel):
    spec: EnvSpec
    built: EnvInfo | None
    primary: bool


class FtOverview(BaseModel):
    prereg: PreregStatus
    environments: list[FtEnvironment]
    probes: list[FtProbe]
    studies: int
    latest: TeardownStudySummary | None
    latest_confirmatory: TeardownStudySummary | None
    selftest: SelftestReport | None
    full_design_episodes: int
    note: str


def _data(settings: Settings) -> Path:
    return Path(settings.data_dir)


@router.get("/overview", response_model=FtOverview)
def get_overview(settings: SettingsDep) -> FtOverview:
    data = _data(settings)
    built = {e.key: e for e in list_envs(data)}
    studies = list_studies(data)
    probes = []
    for pid, p in PROBES.items():
        per_env = sum(c.n for c in p.cells()) * sum(a.runtime == "langgraph" for a in p.arms)
        probes.append(
            FtProbe(
                id=pid,
                hypothesis=p.hypothesis,
                title=p.title,
                claim=p.claim,
                primary_outcome=p.primary_outcome,
                confirmatory=pid in CONFIRMATORY_PROBES,
                arms=[
                    FtArm(id=a.id, runtime=a.runtime, label=a.label, requires=list(a.requires))
                    for a in p.arms
                ],
                episodes=per_env,
            )
        )
    return FtOverview(
        prereg=check(),
        environments=[
            FtEnvironment(spec=e, built=built.get(e.key), primary=e.key == PRIMARY_VERSION)
            for e in ENVIRONMENTS
        ],
        probes=probes,
        studies=len(studies),
        latest=studies[0] if studies else None,
        latest_confirmatory=next((s for s in studies if s.confirmatory), None),
        selftest=load_selftest(data),
        full_design_episodes=episode_count(StudySpec()),
        note=NOTE,
    )


@router.get("/prereg", response_model=PreregStatus)
def get_prereg() -> PreregStatus:
    return check(include_text=True)


# ── studies ───────────────────────────────────────────────────────────────


class FtStudyRequest(BaseModel):
    name: str = Field(default="", max_length=120)
    envs: list[str] = Field(default_factory=lambda: [PRIMARY_VERSION])
    probes: list[str] = Field(default_factory=lambda: list(PROBES))
    scale: float = Field(default=0.1, gt=0, le=1.0)
    determinism: bool = True
    workers: int = Field(default=4, ge=1, le=16)


class FtJob(BaseModel):
    state: Literal["idle", "running", "done", "failed"]
    study_id: str | None = None
    phase: str | None = None
    done: int = 0
    total: int = 0
    started_at: float | None = None
    finished_at: float | None = None
    error: str | None = None
    spec: StudySpec | None = None


_job_lock = threading.Lock()
_job = FtJob(state="idle")


def _set_job(**update: Any) -> None:
    global _job
    with _job_lock:
        _job = _job.model_copy(update=update)


def _run_job(spec: StudySpec, data: Path) -> None:
    def progress(phase: str, done: int, total: int) -> None:
        _set_job(phase=phase, done=done, total=total)

    try:
        study = run_study(spec, data, progress=progress)
        _set_job(state="done", study_id=study.id, finished_at=time.time())
    except Exception as exc:  # reported to the client, never swallowed
        _set_job(state="failed", error=f"{type(exc).__name__}: {exc}", finished_at=time.time())


@router.post("/studies", response_model=FtJob, status_code=202)
def post_study(req: FtStudyRequest, settings: SettingsDep) -> FtJob:
    bad_envs = [e for e in req.envs if e not in ENV_KEYS]
    bad_probes = [p for p in req.probes if p not in PROBES]
    if bad_envs or bad_probes:
        raise HTTPException(422, f"unknown: {', '.join(bad_envs + bad_probes)}")
    if not req.probes:
        raise HTTPException(422, "choose at least one probe")
    spec = StudySpec(
        name=req.name,
        envs=req.envs,
        probes=req.probes,
        scale=req.scale,
        determinism=req.determinism,
        workers=req.workers,
    )
    with _job_lock:
        if _job.state == "running":
            raise HTTPException(409, "a study is already running")
    _set_job(
        state="running",
        study_id=spec.study_id(),
        phase="starting",
        done=0,
        total=episode_count(spec),
        started_at=time.time(),
        finished_at=None,
        error=None,
        spec=spec,
    )
    threading.Thread(target=_run_job, args=(spec, _data(settings)), daemon=True).start()
    return _job


@router.get("/job", response_model=FtJob)
def get_job() -> FtJob:
    return _job


@router.get("/studies", response_model=list[TeardownStudySummary])
def get_studies(settings: SettingsDep) -> list[TeardownStudySummary]:
    return list_studies(_data(settings))


@lru_cache(maxsize=8)
def _cached(data_dir: str, study_id: str, mtime: float) -> tuple[Study, tuple[EpisodeRecord, ...]]:
    data = Path(data_dir)
    study = load(study_id, data)
    records = tuple(load_episodes(study_id, data))
    fresh: Analysis = analyse(records, study.spec.envs)
    return study.model_copy(update={"analysis": fresh}), records


def _study(settings: Settings, study_id: str) -> tuple[Study, tuple[EpisodeRecord, ...]]:
    data = _data(settings)
    path = data / "framework-teardown" / "studies" / study_id / "study.json"
    if not path.exists():
        raise HTTPException(404, f"study {study_id!r} not found")
    try:
        return _cached(str(data), study_id, path.stat().st_mtime)
    except StudyError as exc:
        raise HTTPException(404, str(exc)) from None


@router.get("/studies/{study_id}", response_model=Study)
def get_study(study_id: StudyId, settings: SettingsDep) -> Study:
    """The study, with its analysis recomputed from the stored episodes."""
    return _study(settings, study_id)[0]


class FtEpisodePage(BaseModel):
    total: int
    offset: int
    limit: int
    rows: list[EpisodeRecord]


@router.get("/studies/{study_id}/episodes", response_model=FtEpisodePage)
def get_episodes(
    study_id: StudyId,
    settings: SettingsDep,
    probe: str | None = None,
    arm: str | None = None,
    env: str | None = None,
    status: Literal["ok", "not_applicable", "harness_error"] | None = None,
    outcome: Annotated[str | None, Query(description="score key that must be true")] = None,
    outcome_value: bool = True,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
) -> FtEpisodePage:
    _, records = _study(settings, study_id)
    rows = [
        r
        for r in records
        if (probe is None or r.probe == probe)
        and (arm is None or r.arm == arm)
        and (env is None or r.env == env)
        and (status is None or r.status == status)
        and (outcome is None or bool(r.score.get(outcome)) is outcome_value)
    ]
    return FtEpisodePage(
        total=len(rows), offset=offset, limit=limit, rows=rows[offset : offset + limit]
    )


class FtMessage(BaseModel):
    role: str
    content: str
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    tool_call_id: str | None = None
    status: str | None = None


class FtEvent(BaseModel):
    index: int
    type: str
    model: str | None = None
    name: str | None = None
    args: dict[str, Any] | None = None
    result: str | None = None
    error: str | None = None
    what: str | None = None
    input_count: int | None = None
    input: list[FtMessage] | None = None
    """For model calls: the messages the runtime sent, resolved from the hash table."""
    output: FtMessage | None = None


class FtTrajectory(BaseModel):
    study_id: str
    record: EpisodeRecord
    facts: dict[str, Any]
    hash: str
    outcome: dict[str, Any]
    events: list[FtEvent]
    replay_command: str
    note: str


def _message(raw: dict[str, Any] | None) -> FtMessage | None:
    if raw is None:
        return None
    return FtMessage(
        role=str(raw.get("role", "")),
        content=str(raw.get("content") or ""),
        tool_calls=list(raw.get("tool_calls") or []),
        tool_call_id=raw.get("tool_call_id"),
        status=raw.get("status"),
    )


@router.get("/studies/{study_id}/trajectory", response_model=FtTrajectory)
def get_trajectory(
    study_id: StudyId,
    settings: SettingsDep,
    probe: str,
    arm: str,
    env: str,
    seed: int,
    params: Annotated[str, Query(description="the cell's parameters as JSON")] = "{}",
) -> FtTrajectory:
    _, records = _study(settings, study_id)
    try:
        p = json.loads(params)
    except json.JSONDecodeError:
        raise HTTPException(422, "params must be JSON") from None
    key = json.dumps(p, sort_keys=True)
    record = next(
        (
            r
            for r in records
            if r.probe == probe
            and r.arm == arm
            and r.env == env
            and r.seed == seed
            and json.dumps(r.params, sort_keys=True) == key
        ),
        None,
    )
    if record is None:
        raise HTTPException(404, "no such episode in this study")
    stored = load_trajectory(study_id, _data(settings), probe, arm, env, seed, p)
    if stored is None:
        raise HTTPException(404, f"episode has no trajectory (status {record.status})")
    traj = stored["trajectory"]
    table: dict[str, Any] = traj["messages"]
    events: list[FtEvent] = []
    for i, e in enumerate(traj["events"]):
        if e["type"] == "model":
            inputs = [table[k] for k in e.get("input") or []]
            events.append(
                FtEvent(
                    index=i,
                    type="model",
                    model=e.get("model"),
                    error=e.get("error"),
                    input_count=len(inputs),
                    input=[m for m in (_message(x) for x in inputs) if m is not None],
                    output=_message(table.get(e["output"])) if e.get("output") else None,
                )
            )
        elif e["type"] == "tool":
            events.append(
                FtEvent(
                    index=i,
                    type="tool",
                    name=e.get("name"),
                    args=e.get("args"),
                    result=None if e.get("result") is None else str(e.get("result")),
                    error=e.get("error"),
                )
            )
        else:
            events.append(FtEvent(index=i, type=str(e["type"]), what=e.get("what")))
    cmd = (
        f"uv run framework-teardown replay {study_id} --probe {probe} --arm {arm} --env {env} "
        f"--seed {seed} --params '{json.dumps(p, sort_keys=True, separators=(',', ':'))}'"
    )
    return FtTrajectory(
        study_id=study_id,
        record=record,
        facts=stored.get("facts") or {},
        hash=traj["hash"],
        outcome=traj["outcome"],
        events=events,
        replay_command=cmd,
        note=NOTE,
    )


class FtReplayRequest(BaseModel):
    probe: str
    arm: str
    env: str
    seed: int
    params: dict[str, Any] = Field(default_factory=dict)


class FtReplay(BaseModel):
    stored_hash: str
    replayed_hash: str | None
    identical: bool
    status: str
    score: dict[str, Any]
    seconds: float


@router.post("/studies/{study_id}/replay", response_model=FtReplay)
async def post_replay(study_id: StudyId, req: FtReplayRequest, settings: SettingsDep) -> FtReplay:
    _study(settings, study_id)
    if req.env != REFERENCE and req.env not in ENV_KEYS:
        raise HTTPException(422, f"unknown environment {req.env!r}")
    data = _data(settings)
    stored = load_trajectory(study_id, data, req.probe, req.arm, req.env, req.seed, req.params)
    if stored is None:
        raise HTTPException(404, "no stored trajectory for that episode")
    t0 = time.perf_counter()
    try:
        again = await asyncio.to_thread(
            replay_episode, req.probe, req.arm, req.env, req.params, req.seed, data
        )
    except EnvBuildError as exc:
        raise HTTPException(422, str(exc)) from None
    return FtReplay(
        stored_hash=stored["trajectory"]["hash"],
        replayed_hash=again.record.trajectory_hash,
        identical=again.record.trajectory_hash == stored["trajectory"]["hash"],
        status=again.record.status,
        score=again.record.score,
        seconds=round(time.perf_counter() - t0, 2),
    )


@router.get("/studies/{study_id}/figures/{name}.svg")
def get_figure(study_id: StudyId, name: str, settings: SettingsDep) -> Response:
    study, records = _study(settings, study_id)
    figure = build_figures(study, records).get(name)
    if figure is None:
        raise HTTPException(404, f"study has no figure {name!r}")
    return Response(figure[1], media_type="image/svg+xml")


@router.get("/studies/{study_id}/report", response_class=PlainTextResponse)
def get_report(study_id: StudyId, settings: SettingsDep) -> str:
    """The Markdown report. Figure links are relative: ``figures/<name>.svg``."""
    study, records = _study(settings, study_id)
    figures = {hyp: f"{name}.svg" for name, (hyp, _) in build_figures(study, records).items()}
    return render_markdown(study, records, figures)


# ── self-test ─────────────────────────────────────────────────────────────


class FtSelftestRequest(BaseModel):
    scale: float = Field(default=0.2, gt=0, le=1.0)


@router.post("/selftest", response_model=SelftestReport)
async def post_selftest(req: FtSelftestRequest, settings: SettingsDep) -> SelftestReport:
    report = await asyncio.to_thread(run_selftest, req.scale)
    save_selftest(report, _data(settings))
    return report
