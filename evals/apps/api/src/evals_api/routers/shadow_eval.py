"""Project 10 — Shadow Traffic: online evaluation of a candidate on mirrored traffic.

* experiments (``POST /experiments``): replay production traffic, mirror a
  sticky share of sessions to the candidate on sandboxed cart forks, grade
  both arms against state, sample a pairwise judge under a hard budget and
  watch quality, errors, latency and cost with anytime-valid sequential tests;
* the paired-request explorer with stored trajectories for disagreements;
* the calibration study (false-alarm rate and power of betting vs mSPRT vs
  naive peeking vs a fixed horizon);
* the planted-truth self-test.

Offline every version is the real procurement assistant driven by a scripted
policy with planted faults, and latency and cost are simulated: every payload
says so. Live candidates (``model:<id>``) need an API key and a spend cap.
"""

from __future__ import annotations

import asyncio
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi import Path as PathParam
from pydantic import BaseModel, Field

from evalkit.schemas.trajectory import Trajectory
from evals_api.deps import SettingsDep
from shadow_eval.calibration import (
    CalibrationResult,
    load_calibration,
    run_calibration,
    save_calibration,
    spec_from_experiments,
)
from shadow_eval.collector import PairRecord
from shadow_eval.execute import ExecutionError
from shadow_eval.experiment import (
    ExperimentError,
    ExperimentSpec,
    ShadowExperiment,
    ShadowExperimentSummary,
    TrafficSpec,
    list_experiments,
    load_example,
    load_experiment,
    load_pairs,
    run_experiment,
    save_experiment,
)
from shadow_eval.judge import JudgeConfig
from shadow_eval.metrics import MonitorConfig, MonitorConfigSet
from shadow_eval.online_grader import CHECK_DESCRIPTIONS
from shadow_eval.router import RouterConfig, Unit
from shadow_eval.selftest import ShadowSelfTest, load_selftest, run_selftest, save_selftest
from shadow_eval.versions import FAULT_DESCRIPTIONS, VERSIONS, AgentVersion, VersionError

router = APIRouter(prefix="/shadow-eval", tags=["shadow-eval"])

ExperimentId = Annotated[str, PathParam(pattern=r"^sx-[0-9a-f]{12}$")]


# ── overview ──────────────────────────────────────────────────────────────


class ShFault(BaseModel):
    kind: str
    description: str


class ShCheck(BaseModel):
    name: str
    description: str


class ShOverview(BaseModel):
    versions: list[AgentVersion]
    prod_version: str
    faults: list[ShFault]
    checks: list[ShCheck]
    monitors: list[MonitorConfig]
    family_alpha: float
    router_defaults: RouterConfig
    judge_defaults: JudgeConfig
    live_available: bool
    experiments: int
    latest_experiment: ShadowExperimentSummary | None
    calibration: CalibrationResult | None
    selftest: ShadowSelfTest | None


@router.get("/overview", response_model=ShOverview)
def get_overview(settings: SettingsDep) -> ShOverview:
    experiments = list_experiments(settings.data_dir)
    monitors = MonitorConfigSet()
    return ShOverview(
        versions=list(VERSIONS.values()),
        prod_version=ExperimentSpec().prod_version,
        faults=[ShFault(kind=k, description=v) for k, v in FAULT_DESCRIPTIONS.items()],
        checks=[ShCheck(name=k, description=v) for k, v in CHECK_DESCRIPTIONS.items()],
        monitors=monitors.configs(),
        family_alpha=monitors.family_alpha,
        router_defaults=RouterConfig(),
        judge_defaults=JudgeConfig(),
        live_available=settings.anthropic_api_key is not None,
        experiments=len(experiments),
        latest_experiment=experiments[0] if experiments else None,
        calibration=load_calibration(settings.data_dir),
        selftest=load_selftest(settings.data_dir),
    )


# ── experiments ───────────────────────────────────────────────────────────


class ShExperimentRequest(BaseModel):
    name: str = Field(default="", max_length=120)
    candidate_version: str = Field(default="cand-v1.5", max_length=80)
    prod_version: str = Field(default="prod-v1.4", max_length=80)
    n_requests: int = Field(default=100_000, ge=500, le=200_000)
    traffic_seed: int = Field(default=7, ge=0, le=2**31 - 1)
    rate: float = Field(default=0.05, gt=0, le=1)
    salt: str = Field(default="shadow-1", min_length=1, max_length=64)
    unit: Unit = "session"
    seed: int = Field(default=7, ge=0, le=2**31 - 1)
    quality_alpha: float = Field(default=0.02, gt=0, lt=0.5)
    quality_margin: float = Field(default=0.0, ge=0, lt=0.5)
    latency_tolerance: float = Field(default=0.10, ge=0, le=5)
    cost_tolerance: float = Field(default=0.10, ge=0, le=5)
    judge: Literal["rubric", "llm", "off"] = "rubric"
    judge_rate: float = Field(default=0.1, ge=0, le=1)
    judge_budget_usd: float = Field(default=2.0, ge=0, le=500)
    max_pairs: int | None = Field(default=None, ge=1, le=200_000)
    shadow_budget_usd: float | None = Field(default=None, gt=0, le=1000)
    stop_on_critical: bool = False


def _load(settings: SettingsDep, eid: str) -> ShadowExperiment:
    try:
        return load_experiment(settings.data_dir, eid)
    except KeyError:
        raise HTTPException(404, f"experiment {eid!r} not found") from None


@router.get("/experiments", response_model=list[ShadowExperimentSummary])
def get_experiments(settings: SettingsDep) -> list[ShadowExperimentSummary]:
    return list_experiments(settings.data_dir)


_experiment_lock = asyncio.Lock()


@router.post("/experiments", response_model=ShadowExperiment)
async def post_experiment(req: ShExperimentRequest, settings: SettingsDep) -> ShadowExperiment:
    if _experiment_lock.locked():
        raise HTTPException(409, "an experiment is already running")
    try:
        spec = ExperimentSpec(
            name=req.name,
            prod_version=req.prod_version,
            candidate_version=req.candidate_version,
            traffic=TrafficSpec(n_requests=req.n_requests, seed=req.traffic_seed),
            router=RouterConfig(rate=req.rate, salt=req.salt, unit=req.unit),
            monitors=MonitorConfigSet(
                quality_alpha=req.quality_alpha,
                quality_margin=req.quality_margin,
                latency_tolerance=req.latency_tolerance,
                cost_tolerance=req.cost_tolerance,
            ),
            judge=JudgeConfig(
                backend=req.judge, rate=req.judge_rate, budget_usd=req.judge_budget_usd
            ),
            seed=req.seed,
            max_pairs=req.max_pairs,
            shadow_budget_usd=req.shadow_budget_usd,
            stop_on_critical=req.stop_on_critical,
        )
    except (ValueError, VersionError) as exc:
        raise HTTPException(422, str(exc)) from None
    live = any(v.startswith("model:") for v in (spec.prod_version, spec.candidate_version)) or (
        spec.judge.backend == "llm" and spec.judge.rate > 0
    )
    if live and settings.anthropic_api_key is None:
        raise HTTPException(
            422,
            "live candidates and the LLM judge need EVALKIT_ANTHROPIC_API_KEY; "
            "use the offline versions and the rubric judge",
        )
    async with _experiment_lock:
        try:
            result = await asyncio.to_thread(lambda: asyncio.run(run_experiment(spec, sinks=[])))
        except (ExperimentError, ExecutionError, ValueError) as exc:
            raise HTTPException(422, str(exc)) from None
        save_experiment(result, settings.data_dir)
    return result.experiment


@router.get("/experiments/{experiment_id}", response_model=ShadowExperiment)
def get_experiment(experiment_id: ExperimentId, settings: SettingsDep) -> ShadowExperiment:
    return _load(settings, experiment_id)


# ── paired requests ───────────────────────────────────────────────────────


class ShPairPage(BaseModel):
    total: int
    offset: int
    limit: int
    rows: list[PairRecord]
    counts: dict[str, int]
    """Pairs per outcome before paging (with the failure filter applied)."""
    failures: dict[str, int]
    """Shadow-arm check failures over all pairs (for the filter menu)."""


PairOutcome = Literal["all", "win", "loss", "tie", "ungradeable", "disagree"]


@router.get("/experiments/{experiment_id}/pairs", response_model=ShPairPage)
def get_pairs(
    experiment_id: ExperimentId,
    settings: SettingsDep,
    outcome: PairOutcome = "all",
    failure: Annotated[str | None, Query(max_length=40)] = None,
    arm: Literal["prod", "shadow"] = "shadow",
    judged: bool | None = None,
    with_trajectories: bool | None = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> ShPairPage:
    try:
        pairs = load_pairs(settings.data_dir, experiment_id)
    except KeyError:
        raise HTTPException(404, f"experiment {experiment_id!r} not found") from None
    failures: dict[str, int] = {}
    for p in pairs:
        for f in getattr(p, arm).failures:
            failures[f] = failures.get(f, 0) + 1
    if failure is not None:
        pairs = [p for p in pairs if failure in getattr(p, arm).failures]
    if judged is not None:
        pairs = [p for p in pairs if (p.judge is not None) == judged]
    if with_trajectories is not None:
        pairs = [p for p in pairs if p.has_trajectories == with_trajectories]
    counts: dict[str, int] = {"win": 0, "loss": 0, "tie": 0, "ungradeable": 0}
    for p in pairs:
        counts[p.outcome] += 1
    if outcome == "disagree":
        pairs = [p for p in pairs if p.outcome in ("win", "loss")]
    elif outcome != "all":
        pairs = [p for p in pairs if p.outcome == outcome]
    return ShPairPage(
        total=len(pairs),
        offset=offset,
        limit=limit,
        rows=pairs[offset : offset + limit],
        counts=counts,
        failures=dict(sorted(failures.items(), key=lambda kv: -kv[1])),
    )


class ShExample(BaseModel):
    index: int
    request_id: str
    prod: Trajectory
    shadow: Trajectory


@router.get("/experiments/{experiment_id}/pairs/{index}/trajectories", response_model=ShExample)
def get_example(
    experiment_id: ExperimentId,
    index: Annotated[int, PathParam(ge=0)],
    settings: SettingsDep,
) -> ShExample:
    try:
        row = load_example(settings.data_dir, experiment_id, index)
    except KeyError:
        raise HTTPException(404, f"experiment {experiment_id!r} not found") from None
    if row is None:
        raise HTTPException(404, f"no stored trajectories for pair {index}")
    return ShExample.model_validate(row)


# ── calibration ───────────────────────────────────────────────────────────


class ShCalibrationRequest(BaseModel):
    replicates: int = Field(default=1000, ge=50, le=5000)
    n_pairs: int = Field(default=5000, ge=100, le=20_000)
    alpha: float = Field(default=0.02, gt=0, lt=0.5)
    look_every: int = Field(default=50, ge=1, le=1000)
    seed: int = Field(default=7, ge=0, le=2**31 - 1)
    from_aa: str | None = Field(default=None, pattern=r"^sx-[0-9a-f]{12}$")
    """Measure the A/A discordance on this stored experiment."""
    from_regression: str | None = Field(default=None, pattern=r"^sx-[0-9a-f]{12}$")
    """Measure the regression's loss/win rates on this stored experiment."""


@router.get("/calibration", response_model=CalibrationResult)
def get_calibration(settings: SettingsDep) -> CalibrationResult:
    result = load_calibration(settings.data_dir)
    if result is None:
        raise HTTPException(404, "no calibration study has been run; POST /calibration/run")
    return result


_calibration_lock = asyncio.Lock()


@router.post("/calibration/run", response_model=CalibrationResult)
async def post_calibration(req: ShCalibrationRequest, settings: SettingsDep) -> CalibrationResult:
    if _calibration_lock.locked():
        raise HTTPException(409, "a calibration study is already running")
    aa = _load(settings, req.from_aa) if req.from_aa else None
    reg = _load(settings, req.from_regression) if req.from_regression else None
    try:
        spec = spec_from_experiments(
            aa,
            reg,
            replicates=req.replicates,
            n_pairs=req.n_pairs,
            alpha=req.alpha,
            look_every=req.look_every,
            seed=req.seed,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    async with _calibration_lock:
        result = await asyncio.to_thread(run_calibration, spec)
        save_calibration(result, settings.data_dir)
    return result


# ── self-test ─────────────────────────────────────────────────────────────


@router.get("/selftest", response_model=ShadowSelfTest)
def get_selftest(settings: SettingsDep) -> ShadowSelfTest:
    result = load_selftest(settings.data_dir)
    if result is None:
        raise HTTPException(404, "no self-test has been run; POST /selftest/run")
    return result


_selftest_lock = asyncio.Lock()


@router.post("/selftest/run", response_model=ShadowSelfTest)
async def post_selftest(settings: SettingsDep, quick: bool = True) -> ShadowSelfTest:
    if _selftest_lock.locked():
        raise HTTPException(409, "the self-test is already running")
    async with _selftest_lock:
        result = await asyncio.to_thread(
            lambda: run_selftest(quick=quick, data_dir=settings.data_dir)
        )
        save_selftest(result, settings.data_dir)
    return result
