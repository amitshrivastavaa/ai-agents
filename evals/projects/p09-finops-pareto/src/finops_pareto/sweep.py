"""Run every config over the same stratified case subset and record exact cost.

A sweep is the unit of evidence: one :class:`ParetoSweepSpec` (configs, case
sample, seed, backend, target), the per-case outcome and bill of every config,
a per-run cost reconciliation, the Pareto analysis and the selection.

Cases come from the golden dataset (Project 01). By default the holdout split
is excluded — choosing a config is tuning, and the holdout exists to score the
*final* choice — and the sample is stratified proportionally over
``category/difficulty`` so the overall accuracy estimates the dataset mix.

Every config runs through the shared runner with the real
:class:`~evalkit.sut.ModelAgent` and answer grader. The backend decides only
where answers come from: ``live`` calls the provider (and needs a key and a
budget), ``simulated`` uses :class:`~finops_pareto.simulate.SimulatedProvider`
and marks the sweep as simulated everywhere it is shown.

Cost reconciliation, per run, three ways: the sum of provider-reported
per-case costs, an independent recomputation from the token counts and the
price book, and the runner's own usage total. A mismatch (a stale price, a
provider that bills differently, a lost trajectory) fails the reconciliation
and is surfaced as a sweep warning.
"""

from __future__ import annotations

import json
import math
import time
from collections import Counter
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Literal

import numpy as np
from pydantic import Field, field_validator

from evalkit.grading import AnswerGrader
from evalkit.hashing import stable_hash
from evalkit.providers import provider_for_model
from evalkit.providers.base import CompletionRequest, CompletionResponse, LLMProvider, ProviderError
from evalkit.providers.pricing import cost_usd, get_price
from evalkit.runner import detect_git_sha, run_suite
from evalkit.schemas import Contract, Estimate, EvalCase, Split, Verdict, utcnow
from evalkit.schemas.trajectory import ErrorStep, MessageStep, Trajectory
from evalkit.stats import wilson_interval
from evalkit.sut import ModelAgent
from finops_pareto import PROJECT
from finops_pareto.configs import DEFAULT_CONFIGS, SweepConfig, validate_config_set
from finops_pareto.pareto import OutcomeMatrix, ParetoAnalysis, analyze
from finops_pareto.select import ConfigSelection, Objective, select_config
from finops_pareto.simulate import DEFAULT_SIMULATION, SimulatedProvider, SimulationModel
from golden_dataset.repository import LoadedDataset
from golden_dataset.sampling import AllocationMethod, allocate, stratified_sample

Backend = Literal["simulated", "live"]
SUITE = "finops-sweep"
RECONCILE_TOLERANCE_USD = 1e-9


class SweepError(RuntimeError):
    pass


class LiveBackendUnavailableError(SweepError):
    pass


class BudgetExceededError(SweepError):
    def __init__(self, spent: float, budget: float) -> None:
        super().__init__(f"live sweep stopped: spent ${spent:.4f} of a ${budget:.4f} budget")
        self.spent = spent
        self.budget = budget


class ParetoSweepSpec(Contract):
    dataset: str = "procurement-golden"
    dataset_version: str | None = None
    configs: tuple[SweepConfig, ...] = DEFAULT_CONFIGS
    n_cases: int = Field(default=300, ge=10, le=5000)
    splits: tuple[Split, ...] = (Split.DEV, Split.TEST)
    allocation: AllocationMethod = AllocationMethod.PROPORTIONAL
    seed: int = 7
    backend: Backend = "simulated"
    target: float = Field(default=0.95, gt=0, le=1)
    confidence: float = Field(default=0.95, ge=0.5, lt=1)
    objective: Objective = "cost_per_task"
    n_resamples: int = Field(default=2000, ge=200, le=20_000)
    concurrency: int = Field(default=8, ge=1, le=64)
    max_cost_usd: float | None = Field(
        default=None, gt=0, description="Hard spend cap for a live sweep (required for live)."
    )

    @field_validator("configs")
    @classmethod
    def _configs(cls, v: tuple[SweepConfig, ...]) -> tuple[SweepConfig, ...]:
        return validate_config_set(v)

    @field_validator("splits")
    @classmethod
    def _splits(cls, v: tuple[Split, ...]) -> tuple[Split, ...]:
        if not v:
            raise ValueError("at least one split")
        return tuple(sorted(set(v), key=lambda s: s.value))


class PriceQuote(Contract):
    """USD per million tokens, as read from the price book when the run was reconciled."""

    input: float
    output: float
    cache_read: float
    cache_write: float


FailureKind = Literal["refusal", "structured_output", "harness"]


class CaseCost(Contract):
    case_id: str
    stratum: str
    verdict: Verdict
    correct: bool | None
    """None for a harness error (excluded from accuracy and cost)."""
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float | None
    latency_ms: float | None
    failure: FailureKind | None = None


class CostReconciliation(Contract):
    reported_usd: float
    """Sum of the per-case costs the provider reported."""
    recomputed_usd: float
    """Sum of price book × token counts, recomputed independently per case."""
    run_total_usd: float
    """The runner's usage total for the run."""
    max_case_abs_diff_usd: float
    mismatched_cases: list[str]
    ok: bool
    price: PriceQuote


class ConfigRun(Contract):
    config: SweepConfig
    config_version: str
    run_id: str
    cases: list[CaseCost]
    reconciliation: CostReconciliation
    n_refusals: int
    n_malformed: int
    slices: dict[str, Estimate]
    """Accuracy per ``category/difficulty`` stratum."""
    duration_s: float


class ParetoSweep(Contract):
    id: str
    created_at: datetime = Field(default_factory=utcnow)
    spec: ParetoSweepSpec
    backend: Backend
    simulated: bool
    simulation: SimulationModel | None
    dataset_name: str
    dataset_version: str
    dataset_fingerprint: str
    case_ids: list[str]
    strata: dict[str, int]
    git_sha: str | None
    runs: list[ConfigRun]
    analysis: ParetoAnalysis
    selection: ConfigSelection
    warnings: list[str]
    duration_s: float

    def run(self, config_id: str) -> ConfigRun:
        for r in self.runs:
            if r.config.id == config_id:
                return r
        raise KeyError(config_id)


class ParetoSweepSummary(Contract):
    id: str
    created_at: datetime
    backend: Backend
    simulated: bool
    dataset: str
    n_cases: int
    n_configs: int
    target: float
    chosen: str | None
    naive_choice: str | None
    naive_is_unsafe: bool
    frontier: list[str]
    total_cost_usd: float
    reconciled: bool


def summarize(s: ParetoSweep) -> ParetoSweepSummary:
    return ParetoSweepSummary(
        id=s.id,
        created_at=s.created_at,
        backend=s.backend,
        simulated=s.simulated,
        dataset=f"{s.dataset_name}@{s.dataset_version}",
        n_cases=len(s.case_ids),
        n_configs=len(s.runs),
        target=s.spec.target,
        chosen=s.selection.chosen,
        naive_choice=s.selection.naive_choice,
        naive_is_unsafe=s.selection.naive_is_unsafe,
        frontier=s.analysis.frontier,
        total_cost_usd=sum(r.reconciliation.reported_usd for r in s.runs),
        reconciled=all(r.reconciliation.ok for r in s.runs),
    )


# -- case selection -----------------------------------------------------------------


def sample_cases(dataset: LoadedDataset, spec: ParetoSweepSpec) -> list[EvalCase]:
    pool = [c for c in dataset.dataset.cases if c.split in spec.splits]
    if not pool:
        raise SweepError(f"no cases in splits {[s.value for s in spec.splits]}")
    if spec.n_cases > len(pool):
        raise SweepError(f"asked for {spec.n_cases} cases; only {len(pool)} in the chosen splits")
    capacity = Counter(c.strata.key for c in pool)
    alloc = allocate(dict(capacity), spec.n_cases, method=spec.allocation)
    return stratified_sample(
        pool,
        lambda c: c.strata.key,
        lambda c: c.id,
        alloc,
        salt=f"finops:{spec.seed}",
    )


# -- providers -------------------------------------------------------------------


class BudgetGuard(LLMProvider):
    """Refuses further calls once the running spend reaches the budget.

    Up to ``concurrency`` calls already in flight can still land, so the cap
    can be overshot by at most that many responses.
    """

    name = "budget-guard"

    def __init__(self, inner: LLMProvider, budget_usd: float, spent: list[float]) -> None:
        self._inner = inner
        self._budget = budget_usd
        self._spent = spent  # shared across the sweep's configs

    async def _complete(self, request: CompletionRequest) -> CompletionResponse:  # pragma: no cover
        raise NotImplementedError

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        if self._spent[0] >= self._budget:
            raise ProviderError("sweep budget exhausted", retryable=False)
        response = await self._inner.complete(request)
        self._spent[0] += response.usage.cost_usd
        return response

    async def aclose(self) -> None:
        await self._inner.aclose()


ProviderFactory = Callable[[SweepConfig, dict[str, EvalCase]], LLMProvider]


def simulated_factory(seed: int, model: SimulationModel = DEFAULT_SIMULATION) -> ProviderFactory:
    def make(config: SweepConfig, cases: dict[str, EvalCase]) -> LLMProvider:
        return SimulatedProvider(cases, prompt_id=config.prompt, seed=seed, model=model)

    return make


def live_factory() -> ProviderFactory:
    from evalkit.config import get_settings

    if get_settings().anthropic_api_key is None:
        raise LiveBackendUnavailableError(
            "live sweeps need EVALKIT_ANTHROPIC_API_KEY; run with backend=simulated until then"
        )

    def make(config: SweepConfig, cases: dict[str, EvalCase]) -> LLMProvider:
        return provider_for_model(config.model)

    return make


# -- per-case accounting ---------------------------------------------------------------


def _failure(t: Trajectory | None, verdict: Verdict) -> FailureKind | None:
    if verdict is Verdict.ERROR:
        return "harness"
    if t is None:
        return None
    for s in t.steps:
        if isinstance(s, ErrorStep) and s.error_type in ("refusal", "structured_output"):
            return "refusal" if s.error_type == "refusal" else "structured_output"
    return None


def _latency(t: Trajectory) -> float | None:
    vals = [
        s.latency_ms for s in t.steps if isinstance(s, MessageStep) and s.latency_ms is not None
    ]
    return float(sum(vals)) if vals else None


def case_cost(case: EvalCase, t: Trajectory | None, verdict: Verdict) -> CaseCost:
    failure = _failure(t, verdict)
    if t is None:
        return CaseCost(
            case_id=case.id,
            stratum=case.strata.key,
            verdict=verdict,
            correct=None,
            cost_usd=None,
            latency_ms=None,
            failure=failure,
        )
    u = t.usage
    graded = verdict in (Verdict.PASS, Verdict.FAIL)
    return CaseCost(
        case_id=case.id,
        stratum=case.strata.key,
        verdict=verdict,
        correct=(verdict is Verdict.PASS) if graded else None,
        input_tokens=u.input_tokens,
        output_tokens=u.output_tokens,
        cache_read_tokens=u.cache_read_tokens,
        cache_write_tokens=u.cache_write_tokens,
        cost_usd=u.cost_usd,
        latency_ms=_latency(t),
        failure=failure,
    )


def reconcile(model: str, cases: list[CaseCost], run_total_usd: float) -> CostReconciliation:
    p = get_price(model)
    reported = 0.0
    recomputed = 0.0
    worst = 0.0
    bad: list[str] = []
    for c in cases:
        if c.cost_usd is None:
            continue
        expect = cost_usd(
            model,
            input_tokens=c.input_tokens,
            output_tokens=c.output_tokens,
            cache_read_tokens=c.cache_read_tokens,
            cache_write_tokens=c.cache_write_tokens,
        )
        reported += c.cost_usd
        recomputed += expect
        diff = abs(expect - c.cost_usd)
        worst = max(worst, diff)
        if diff > RECONCILE_TOLERANCE_USD:
            bad.append(c.case_id)
    ok = (
        not bad
        and math.isclose(reported, recomputed, rel_tol=1e-9, abs_tol=RECONCILE_TOLERANCE_USD)
        and math.isclose(reported, run_total_usd, rel_tol=1e-9, abs_tol=RECONCILE_TOLERANCE_USD)
    )
    return CostReconciliation(
        reported_usd=reported,
        recomputed_usd=recomputed,
        run_total_usd=run_total_usd,
        max_case_abs_diff_usd=worst,
        mismatched_cases=bad[:20],
        ok=ok,
        price=PriceQuote(
            input=p.input, output=p.output, cache_read=p.cache_read, cache_write=p.cache_write
        ),
    )


def _slices(cases: list[CaseCost], confidence: float) -> dict[str, Estimate]:
    by: dict[str, list[bool]] = {}
    for c in cases:
        if c.correct is not None:
            by.setdefault(c.stratum, []).append(c.correct)
    return {k: wilson_interval(sum(v), len(v), confidence) for k, v in sorted(by.items())}


# -- the sweep --------------------------------------------------------------------


def sweep_id(
    spec: ParetoSweepSpec, dataset: LoadedDataset, simulation: SimulationModel | None
) -> str:
    return "fp-" + stable_hash(
        {
            "spec": spec.model_dump(mode="json", exclude={"concurrency"}),
            "configs": [c.version for c in spec.configs],
            "dataset": dataset.dataset.fingerprint,
            "simulation": simulation.model_dump(mode="json") if simulation else None,
        },
        length=12,
    )


def outcome_matrix(runs: list[ConfigRun], case_ids: list[str]) -> OutcomeMatrix:
    k, n = len(runs), len(case_ids)
    pos = {cid: j for j, cid in enumerate(case_ids)}
    correct = np.full((k, n), np.nan)
    cost = np.full((k, n), np.nan)
    latency = np.full((k, n), np.nan)
    for i, r in enumerate(runs):
        for c in r.cases:
            j = pos[c.case_id]
            if c.correct is not None:
                correct[i, j] = 1.0 if c.correct else 0.0
            if c.cost_usd is not None:
                cost[i, j] = c.cost_usd
            if c.latency_ms is not None:
                latency[i, j] = c.latency_ms
    return OutcomeMatrix(
        config_ids=tuple(r.config.id for r in runs),
        case_ids=tuple(case_ids),
        correct=correct,
        cost=cost,
        latency_ms=latency,
    )


ProgressFn = Callable[[str, int, int], None]


async def run_sweep(
    spec: ParetoSweepSpec,
    dataset: LoadedDataset,
    *,
    provider_factory: ProviderFactory | None = None,
    simulation: SimulationModel | None = DEFAULT_SIMULATION,
    on_progress: ProgressFn | None = None,
) -> ParetoSweep:
    """Run every config in ``spec`` over the same sample and analyse the result.

    ``provider_factory`` replaces the backend's provider (tests and the
    self-test plant exact behaviour this way); ``simulation`` is the
    behavioural model recorded on a simulated sweep and must describe what
    the factory actually does — pass ``None`` with a planted factory.
    """
    started = time.perf_counter()
    if spec.backend == "live":
        if spec.max_cost_usd is None:
            raise SweepError("a live sweep needs max_cost_usd (a hard spend cap)")
        factory = provider_factory or live_factory()
        sim: SimulationModel | None = None
    else:
        sim = simulation
        if provider_factory is not None:
            factory = provider_factory
        elif simulation is not None:
            factory = simulated_factory(spec.seed, simulation)
        else:
            raise SweepError("a simulated sweep needs a simulation model or a provider factory")

    cases = sample_cases(dataset, spec)
    by_id = {c.id: c for c in cases}
    case_ids = [c.id for c in cases]
    sid = sweep_id(spec, dataset, sim)
    git_sha = detect_git_sha()
    spent = [0.0]
    grader = AnswerGrader()

    runs: list[ConfigRun] = []
    warnings: list[str] = []
    for cfg in spec.configs:
        t0 = time.perf_counter()
        provider = factory(cfg, by_id)
        if spec.backend == "live" and spec.max_cost_usd is not None:
            provider = BudgetGuard(provider, spec.max_cost_usd, spent)
        prompt = cfg.prompt_variant
        agent = ModelAgent(
            provider,
            model=cfg.model,
            name=f"finops:{cfg.id}",
            version=cfg.version,
            effort=cfg.effort,
            system_prompt=prompt.system,
            prompt_version=prompt.version,
            max_tokens=cfg.max_tokens,
        )
        run_id = f"{sid}:{cfg.id}"
        done = [0]

        def progress(_r: object, cid: str = cfg.id, counter: list[int] = done) -> None:
            counter[0] += 1
            if on_progress is not None:
                on_progress(cid, counter[0], len(cases))

        try:
            result = await run_suite(
                agent,
                cases,
                grader,
                run_id=run_id,
                project=PROJECT.slug,
                suite=SUITE,
                seed=spec.seed,
                config={
                    "sweep": sid,
                    "config": cfg.model_dump(mode="json"),
                    "version": cfg.version,
                },
                dataset_name=dataset.dataset.name,
                dataset_fingerprint=dataset.dataset.fingerprint,
                concurrency=spec.concurrency,
                git_sha=git_sha,
                on_result=progress,
            )
        finally:
            await provider.aclose()
        if spec.max_cost_usd is not None and spent[0] >= spec.max_cost_usd:
            raise BudgetExceededError(spent[0], spec.max_cost_usd)

        costs = [
            case_cost(by_id[r.grade.case_id], r.trajectory, r.grade.verdict) for r in result.results
        ]
        run_total = result.run.summary.usage.cost_usd if result.run.summary else 0.0
        rec = reconcile(cfg.model, costs, run_total)
        if not rec.ok:
            warnings.append(
                f"{cfg.id}: cost reconciliation failed (reported ${rec.reported_usd:.6f}, "
                f"price book ${rec.recomputed_usd:.6f}, run total ${rec.run_total_usd:.6f})"
            )
        n_err = sum(1 for c in costs if c.failure == "harness")
        if n_err:
            warnings.append(f"{cfg.id}: {n_err} harness error(s) excluded from accuracy and cost")
        runs.append(
            ConfigRun(
                config=cfg,
                config_version=cfg.version,
                run_id=run_id,
                cases=costs,
                reconciliation=rec,
                n_refusals=sum(1 for c in costs if c.failure == "refusal"),
                n_malformed=sum(1 for c in costs if c.failure == "structured_output"),
                slices=_slices(costs, spec.confidence),
                duration_s=time.perf_counter() - t0,
            )
        )

    matrix = outcome_matrix(runs, case_ids)
    analysis = analyze(
        matrix, confidence=spec.confidence, n_resamples=spec.n_resamples, seed=spec.seed
    )
    selection = select_config(
        matrix, analysis, target=spec.target, objective=spec.objective, seed=spec.seed
    )
    return ParetoSweep(
        id=sid,
        spec=spec,
        backend=spec.backend,
        simulated=spec.backend == "simulated",
        simulation=sim,
        dataset_name=dataset.dataset.name,
        dataset_version=dataset.dataset.version,
        dataset_fingerprint=dataset.dataset.fingerprint,
        case_ids=case_ids,
        strata=dict(sorted(Counter(c.strata.key for c in cases).items())),
        git_sha=git_sha,
        runs=runs,
        analysis=analysis,
        selection=selection,
        warnings=warnings,
        duration_s=time.perf_counter() - started,
    )


def reselect(
    sweep: ParetoSweep, *, target: float, objective: Objective | None = None
) -> ConfigSelection:
    """Re-run selection on a stored sweep for a different target (no model calls)."""
    matrix = outcome_matrix(sweep.runs, sweep.case_ids)
    return select_config(
        matrix,
        sweep.analysis,
        target=target,
        objective=objective or sweep.spec.objective,
        seed=sweep.spec.seed,
    )


# -- persistence -------------------------------------------------------------------


def sweeps_root(data_dir: Path) -> Path:
    return data_dir / "finops" / "sweeps"


def save_sweep(sweep: ParetoSweep, data_dir: Path) -> Path:
    root = sweeps_root(data_dir)
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{sweep.id}.json"
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(sweep.model_dump_json(), encoding="utf-8")
    tmp.replace(path)
    return path


def load_sweep(data_dir: Path, sid: str) -> ParetoSweep:
    if not sid.startswith("fp-") or "/" in sid or ".." in sid:
        raise KeyError(sid)
    path = sweeps_root(data_dir) / f"{sid}.json"
    if not path.is_file():
        raise KeyError(sid)
    return ParetoSweep.model_validate_json(path.read_bytes())


def list_sweeps(data_dir: Path) -> list[ParetoSweepSummary]:
    root = sweeps_root(data_dir)
    if not root.is_dir():
        return []
    out = []
    for p in root.glob("fp-*.json"):
        try:
            out.append(summarize(ParetoSweep.model_validate_json(p.read_bytes())))
        except (ValueError, OSError):
            continue
    return sorted(out, key=lambda s: s.created_at, reverse=True)


def dump_spec_template() -> str:
    return json.dumps(ParetoSweepSpec().model_dump(mode="json"), indent=2)
