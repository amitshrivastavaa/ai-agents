"""Project 09 — FinOps Pareto: cost/accuracy frontier and CI-safe config selection.

* sweeps (``POST /sweeps``): run every config (model × prompt × effort) on the
  same stratified golden-dataset sample, with exact per-case cost and a
  three-way cost reconciliation per run;
* the frontier: non-dominated configs, frontier probabilities and a
  best-accuracy-within-budget band from a paired bootstrap;
* selection: the cheapest config whose accuracy *lower bound* clears the
  target, re-computable for any target without new model calls;
* the paired case explorer, and exports (JSON, CSV, per-case CSV, PNG);
* the planted-truth self-test.

Without an API key every sweep uses the simulated backend and is labelled
simulated in every payload.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi import Path as PathParam
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel, Field

from evalkit.providers.pricing import get_price, known_models
from evalkit.schemas import Estimate, Split
from evals_api.deps import SettingsDep
from finops_pareto.configs import DEFAULT_CONFIGS, PROMPTS, SweepConfig
from finops_pareto.exports import cases_csv, frontier_csv, frontier_json, frontier_png
from finops_pareto.pareto import ConfigEstimates, FrontierBandPoint
from finops_pareto.select import ConfigSelection, Objective
from finops_pareto.selftest import FinopsSelfTest, load_selftest, run_selftest, save_selftest
from finops_pareto.simulate import DEFAULT_SIMULATION, SimulationModel
from finops_pareto.sweep import (
    Backend,
    CostReconciliation,
    FailureKind,
    ParetoSweep,
    ParetoSweepSpec,
    ParetoSweepSummary,
    SweepError,
    list_sweeps,
    load_sweep,
    reselect,
    run_sweep,
    save_sweep,
)
from golden_dataset.repository import DatasetNotFoundError, DatasetRepository

router = APIRouter(prefix="/finops-pareto", tags=["finops-pareto"])

SweepId = Annotated[str, PathParam(pattern=r"^fp-[0-9a-f]{12}$")]


# ── overview ──────────────────────────────────────────────────────────────


class FpPrice(BaseModel):
    model: str
    input: float
    output: float
    cache_read: float
    cache_write: float
    simulated_behaviour: bool
    """Whether the offline simulation can stand in for this model."""


class FpPrompt(BaseModel):
    id: str
    version: str
    description: str
    text_hash: str
    system: str


class FpConfigOut(BaseModel):
    config: SweepConfig
    version: str
    spec: str


class FpOverview(BaseModel):
    default_configs: list[FpConfigOut]
    prompts: list[FpPrompt]
    prices: list[FpPrice]
    simulation: SimulationModel
    live_available: bool
    sweeps: int
    latest_sweep: ParetoSweepSummary | None
    selftest: FinopsSelfTest | None


def _config_out(c: SweepConfig) -> FpConfigOut:
    return FpConfigOut(config=c, version=c.version, spec=c.spec)


@router.get("/overview", response_model=FpOverview)
def get_overview(settings: SettingsDep) -> FpOverview:
    sweeps = list_sweeps(settings.data_dir)
    prices = []
    for m in known_models():
        p = get_price(m)
        prices.append(
            FpPrice(
                model=m,
                input=p.input,
                output=p.output,
                cache_read=p.cache_read,
                cache_write=p.cache_write,
                simulated_behaviour=m in DEFAULT_SIMULATION.models,
            )
        )
    return FpOverview(
        default_configs=[_config_out(c) for c in DEFAULT_CONFIGS],
        prompts=[
            FpPrompt(
                id=p.id,
                version=p.version,
                description=p.description,
                text_hash=p.text_hash,
                system=p.system,
            )
            for p in PROMPTS.values()
        ],
        prices=prices,
        simulation=DEFAULT_SIMULATION,
        live_available=settings.anthropic_api_key is not None,
        sweeps=len(sweeps),
        latest_sweep=sweeps[0] if sweeps else None,
        selftest=load_selftest(settings.data_dir),
    )


# ── sweeps ────────────────────────────────────────────────────────────────


class FpSweepRequest(BaseModel):
    configs: list[SweepConfig] | None = Field(
        default=None, description="Defaults to the built-in five-config grid."
    )
    n_cases: int = Field(default=300, ge=20, le=380)
    splits: list[Split] = Field(default_factory=lambda: [Split.DEV, Split.TEST])
    seed: int = Field(default=7, ge=0, le=2**31 - 1)
    target: float = Field(default=0.95, gt=0, le=1)
    confidence: float = Field(default=0.95, ge=0.5, lt=1)
    objective: Objective = "cost_per_task"
    backend: Backend = "simulated"
    max_cost_usd: float | None = Field(default=None, gt=0, le=1000)
    n_resamples: int = Field(default=2000, ge=200, le=5000)


class FpConfigResult(BaseModel):
    config: SweepConfig
    version: str
    spec: str
    run_id: str
    estimates: ConfigEstimates
    reconciliation: CostReconciliation
    n_refusals: int
    n_malformed: int
    slices: dict[str, Estimate]
    on_frontier: bool
    dominated_by: list[str]
    duration_s: float


class FpSweepView(BaseModel):
    id: str
    created_at: datetime
    spec: ParetoSweepSpec
    backend: Backend
    simulated: bool
    simulation: SimulationModel | None
    dataset_name: str
    dataset_version: str
    dataset_fingerprint: str
    n_cases: int
    strata: dict[str, int]
    git_sha: str | None
    configs: list[FpConfigResult]
    frontier: list[str]
    band: list[FrontierBandPoint]
    confidence: float
    n_resamples: int
    selection: ConfigSelection
    total_cost_usd: float
    warnings: list[str]
    duration_s: float


def _view(s: ParetoSweep) -> FpSweepView:
    a = s.analysis
    return FpSweepView(
        id=s.id,
        created_at=s.created_at,
        spec=s.spec,
        backend=s.backend,
        simulated=s.simulated,
        simulation=s.simulation,
        dataset_name=s.dataset_name,
        dataset_version=s.dataset_version,
        dataset_fingerprint=s.dataset_fingerprint,
        n_cases=len(s.case_ids),
        strata=s.strata,
        git_sha=s.git_sha,
        configs=[
            FpConfigResult(
                config=r.config,
                version=r.config_version,
                spec=r.config.spec,
                run_id=r.run_id,
                estimates=a.estimates[r.config.id],
                reconciliation=r.reconciliation,
                n_refusals=r.n_refusals,
                n_malformed=r.n_malformed,
                slices=r.slices,
                on_frontier=r.config.id in a.frontier,
                dominated_by=a.dominated_by.get(r.config.id, []),
                duration_s=r.duration_s,
            )
            for r in s.runs
        ],
        frontier=a.frontier,
        band=a.band,
        confidence=a.confidence,
        n_resamples=a.n_resamples,
        selection=s.selection,
        total_cost_usd=sum(r.reconciliation.reported_usd for r in s.runs),
        warnings=s.warnings,
        duration_s=s.duration_s,
    )


def _load(settings: SettingsDep, sweep_id: str) -> ParetoSweep:
    try:
        return load_sweep(settings.data_dir, sweep_id)
    except KeyError:
        raise HTTPException(404, f"sweep {sweep_id!r} not found") from None


@router.get("/sweeps", response_model=list[ParetoSweepSummary])
def get_sweeps(settings: SettingsDep) -> list[ParetoSweepSummary]:
    return list_sweeps(settings.data_dir)


_sweep_lock = asyncio.Lock()


@router.post("/sweeps", response_model=FpSweepView)
async def post_sweep(req: FpSweepRequest, settings: SettingsDep) -> FpSweepView:
    if _sweep_lock.locked():
        raise HTTPException(409, "a sweep is already running")
    if req.backend == "live" and settings.anthropic_api_key is None:
        raise HTTPException(
            422, "live sweeps need EVALKIT_ANTHROPIC_API_KEY; use the simulated backend"
        )
    try:
        spec = ParetoSweepSpec(
            configs=tuple(req.configs) if req.configs else DEFAULT_CONFIGS,
            n_cases=req.n_cases,
            splits=tuple(req.splits),
            seed=req.seed,
            target=req.target,
            confidence=req.confidence,
            objective=req.objective,
            backend=req.backend,
            max_cost_usd=req.max_cost_usd,
            n_resamples=req.n_resamples,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    async with _sweep_lock:
        try:
            ds = DatasetRepository(settings.data_dir).load(spec.dataset, spec.dataset_version)
            sweep = await asyncio.to_thread(lambda: asyncio.run(run_sweep(spec, ds)))
        except (SweepError, DatasetNotFoundError, ValueError) as exc:
            raise HTTPException(422, str(exc)) from None
        save_sweep(sweep, settings.data_dir)
    return _view(sweep)


@router.get("/sweeps/{sweep_id}", response_model=FpSweepView)
def get_sweep(sweep_id: SweepId, settings: SettingsDep) -> FpSweepView:
    return _view(_load(settings, sweep_id))


@router.get("/sweeps/{sweep_id}/select", response_model=ConfigSelection)
def get_selection(
    sweep_id: SweepId,
    settings: SettingsDep,
    target: Annotated[float, Query(gt=0, le=1)] = 0.95,
    objective: Objective | None = None,
) -> ConfigSelection:
    return reselect(_load(settings, sweep_id), target=target, objective=objective)


# ── paired case explorer ────────────────────────────────────────────────────


class FpCaseCell(BaseModel):
    correct: bool | None
    cost_usd: float | None
    latency_ms: float | None
    input_tokens: int
    output_tokens: int
    failure: FailureKind | None


class FpCaseRow(BaseModel):
    case_id: str
    stratum: str
    outcomes: dict[str, FpCaseCell]
    n_correct: int
    split: bool
    """Configs disagree on this case (some right, some wrong)."""


class FpCasePage(BaseModel):
    total: int
    offset: int
    limit: int
    rows: list[FpCaseRow]
    strata: list[str]


CaseFilter = Literal["all", "split", "all_wrong", "failures"]


@router.get("/sweeps/{sweep_id}/cases", response_model=FpCasePage)
def get_cases(
    sweep_id: SweepId,
    settings: SettingsDep,
    show: CaseFilter = "all",
    stratum: Annotated[str | None, Query(max_length=80)] = None,
    wrong_for: Annotated[str | None, Query(max_length=48)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> FpCasePage:
    s = _load(settings, sweep_id)
    ids = [r.config.id for r in s.runs]
    if wrong_for is not None and wrong_for not in ids:
        raise HTTPException(422, f"unknown config {wrong_for!r}; one of {ids}")
    by_case: dict[str, dict[str, FpCaseCell]] = {cid: {} for cid in s.case_ids}
    strata: dict[str, str] = {}
    for r in s.runs:
        for c in r.cases:
            strata[c.case_id] = c.stratum
            by_case[c.case_id][r.config.id] = FpCaseCell(
                correct=c.correct,
                cost_usd=c.cost_usd,
                latency_ms=c.latency_ms,
                input_tokens=c.input_tokens,
                output_tokens=c.output_tokens,
                failure=c.failure,
            )
    rows = []
    for cid in s.case_ids:
        cells = by_case[cid]
        graded = [x.correct for x in cells.values() if x.correct is not None]
        n_ok = sum(1 for g in graded if g)
        row = FpCaseRow(
            case_id=cid,
            stratum=strata[cid],
            outcomes=cells,
            n_correct=n_ok,
            split=0 < n_ok < len(graded),
        )
        if stratum and row.stratum != stratum:
            continue
        if wrong_for and cells[wrong_for].correct is not False:
            continue
        if show == "split" and not row.split:
            continue
        if show == "all_wrong" and (n_ok or not graded):
            continue
        if show == "failures" and not any(x.failure for x in cells.values()):
            continue
        rows.append(row)
    return FpCasePage(
        total=len(rows),
        offset=offset,
        limit=limit,
        rows=rows[offset : offset + limit],
        strata=sorted(set(strata.values())),
    )


# ── exports ────────────────────────────────────────────────────────────────


def _filename(s: ParetoSweep, name: str) -> dict[str, str]:
    return {"Content-Disposition": f'attachment; filename="{s.id}-{name}"'}


@router.get("/sweeps/{sweep_id}/frontier.json", response_class=PlainTextResponse)
def export_json(sweep_id: SweepId, settings: SettingsDep) -> PlainTextResponse:
    s = _load(settings, sweep_id)
    return PlainTextResponse(
        frontier_json(s), media_type="application/json", headers=_filename(s, "frontier.json")
    )


@router.get("/sweeps/{sweep_id}/frontier.csv", response_class=PlainTextResponse)
def export_csv(sweep_id: SweepId, settings: SettingsDep) -> PlainTextResponse:
    s = _load(settings, sweep_id)
    return PlainTextResponse(
        frontier_csv(s), media_type="text/csv", headers=_filename(s, "frontier.csv")
    )


@router.get("/sweeps/{sweep_id}/cases.csv", response_class=PlainTextResponse)
def export_cases(sweep_id: SweepId, settings: SettingsDep) -> PlainTextResponse:
    s = _load(settings, sweep_id)
    return PlainTextResponse(cases_csv(s), media_type="text/csv", headers=_filename(s, "cases.csv"))


@router.get(
    "/sweeps/{sweep_id}/frontier.png",
    response_class=Response,
    responses={200: {"content": {"image/png": {}}}},
)
def export_png(sweep_id: SweepId, settings: SettingsDep) -> Response:
    s = _load(settings, sweep_id)
    return Response(frontier_png(s), media_type="image/png", headers=_filename(s, "frontier.png"))


# ── self-test ────────────────────────────────────────────────────────────────


@router.get("/selftest", response_model=FinopsSelfTest)
def get_selftest(settings: SettingsDep) -> FinopsSelfTest:
    result = load_selftest(settings.data_dir)
    if result is None:
        raise HTTPException(404, "no self-test has been run; POST /selftest/run")
    return result


_selftest_lock = asyncio.Lock()


@router.post("/selftest/run", response_model=FinopsSelfTest)
async def post_selftest(settings: SettingsDep) -> FinopsSelfTest:
    if _selftest_lock.locked():
        raise HTTPException(409, "the self-test is already running")
    async with _selftest_lock:
        result = await asyncio.to_thread(run_selftest, settings.data_dir)
        save_selftest(result, settings.data_dir)
    return result
