"""Self-test: plant configs whose accuracy and cost are known exactly, then check
that the sweep, the frontier and the selection recover them.

Nothing here depends on the behavioural simulation. A :class:`PlantedProvider`
answers a fixed, known subset of cases correctly and reports fixed token
counts, so every number the pipeline produces has a ground truth computable by
hand. The planted grid is built so that point-estimate selection and
lower-bound selection *disagree*, which is the property the project exists to
get right.
"""

from __future__ import annotations

import asyncio
import json
import random
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
from pydantic import Field

from evalkit.hashing import stable_hash
from evalkit.providers.base import (
    CompletionRequest,
    CompletionResponse,
    LLMProvider,
    ProviderError,
)
from evalkit.providers.pricing import cost_usd, priced_usage
from evalkit.schemas import Contract, EvalCase, utcnow
from evalkit.schemas.trajectory import TokenUsage
from evalkit.stats import wilson_interval
from evalkit.sut.reference import corrupt_answer
from finops_pareto.configs import SweepConfig
from finops_pareto.exports import cases_csv, frontier_csv, frontier_json
from finops_pareto.pareto import OutcomeMatrix, analyze
from finops_pareto.select import cases_needed
from finops_pareto.sweep import (
    BudgetExceededError,
    ParetoSweep,
    ParetoSweepSpec,
    ProviderFactory,
    SweepError,
    reselect,
    run_sweep,
)
from golden_dataset.repository import DatasetRepository, LoadedDataset

N_CASES = 200


class FinopsCheck(Contract):
    name: str
    passed: bool
    detail: str
    expected: Any = None
    observed: Any = None


class FinopsSelfTest(Contract):
    created_at: datetime = Field(default_factory=utcnow)
    passed: bool
    checks: list[FinopsCheck]
    duration_s: float


@dataclass(frozen=True)
class Plant:
    correct: int
    """Exactly this many of the sweep's cases are answered correctly."""
    input_tokens: int
    output_tokens: int
    latency_ms: float
    price_factor: float = 1.0
    """Multiplier on the reported cost: != 1 simulates a provider billing at a stale price."""
    harness_errors: int = 0
    """This many cases raise a transport error instead of answering."""


def _ranked(cases: list[str], salt: str) -> list[str]:
    return sorted(cases, key=lambda c: stable_hash({"s": salt, "c": c}, length=32))


class PlantedProvider(LLMProvider):
    name = "planted"

    def __init__(self, config: SweepConfig, plant: Plant, cases: dict[str, EvalCase]) -> None:
        self._cfg = config
        self._plant = plant
        self._cases = cases
        order = _ranked(sorted(cases), config.id)
        self._errors = set(order[: plant.harness_errors])
        rest = order[plant.harness_errors :]
        self._correct = set(rest[: plant.correct])

    async def _complete(self, request: CompletionRequest) -> CompletionResponse:
        cid = request.metadata["case_id"]
        if cid in self._errors:
            raise ProviderError("planted transport failure", retryable=False, status=503)
        case = self._cases[cid]
        answer = case.expected.answer if cid in self._correct else corrupt_answer(case)
        p = self._plant
        usage = priced_usage(
            request.model, input_tokens=p.input_tokens, output_tokens=p.output_tokens
        )
        if p.price_factor != 1.0:
            usage = TokenUsage(
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cost_usd=usage.cost_usd * p.price_factor,
            )
        return CompletionResponse(
            model=request.model, text=json.dumps({"answer": answer}), usage=usage
        )

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        response = await super().complete(request)
        return response.model_copy(update={"latency_ms": self._plant.latency_ms})


def planted_factory(plants: dict[str, Plant]) -> ProviderFactory:
    def make(config: SweepConfig, cases: dict[str, EvalCase]) -> LLMProvider:
        return PlantedProvider(config, plants[config.id], cases)

    return make


def _cfg(cid: str, model: str, prompt: str, effort: str | None) -> SweepConfig:
    return SweepConfig.model_validate(
        {"id": cid, "label": cid, "model": model, "prompt": prompt, "effort": effort}
    )


# The planted grid (n = 200). Prices: fake-large $4/$20, fake-small $0.10/$0.50 per Mtok.
PLANTED_CONFIGS = (
    _cfg("cheap-bad", "fake-small", "lean", None),
    _cfg("cheap-risky", "fake-small", "standard", "low"),
    _cfg("safe", "fake-large", "standard", "low"),
    _cfg("dominated", "fake-large", "standard", "medium"),
    _cfg("premium", "fake-large", "standard", "high"),
)
PLANTS = {
    "cheap-bad": Plant(correct=120, input_tokens=300, output_tokens=40, latency_ms=300),
    # 96.0% on 200 — point estimate clears 95%, Wilson lower bound (≈92.3%) does not.
    "cheap-risky": Plant(correct=192, input_tokens=400, output_tokens=400, latency_ms=900),
    # 99.5% — lower bound ≈97.2%: the right choice.
    "safe": Plant(correct=199, input_tokens=400, output_tokens=200, latency_ms=2500),
    # Costlier than `safe` and less accurate: dominated.
    "dominated": Plant(correct=180, input_tokens=400, output_tokens=900, latency_ms=6000),
    "premium": Plant(correct=200, input_tokens=400, output_tokens=2500, latency_ms=20000),
}


def expected_cost(model: str, plant: Plant) -> float:
    return cost_usd(model, input_tokens=plant.input_tokens, output_tokens=plant.output_tokens)


def _spec(**kw: Any) -> ParetoSweepSpec:
    base: dict[str, Any] = {
        "configs": PLANTED_CONFIGS,
        "n_cases": N_CASES,
        "seed": 3,
        "n_resamples": 1000,
    }
    base.update(kw)
    return ParetoSweepSpec.model_validate(base)


async def _planted(ds: LoadedDataset, plants: dict[str, Plant] = PLANTS, **kw: Any) -> ParetoSweep:
    return await run_sweep(
        _spec(**kw), ds, provider_factory=planted_factory(plants), simulation=None
    )


Check = Callable[[], FinopsCheck]


def _check(
    name: str, passed: bool, detail: str, expected: Any = None, observed: Any = None
) -> FinopsCheck:
    return FinopsCheck(
        name=name, passed=passed, detail=detail, expected=expected, observed=observed
    )


async def _run(ds: LoadedDataset) -> list[FinopsCheck]:
    checks: list[FinopsCheck] = []
    sweep = await _planted(ds)
    a, sel = sweep.analysis, sweep.selection

    # 1. Costs are exact: price book × tokens, per task and in total; reconciliation passes.
    errs = []
    for cfg in PLANTED_CONFIGS:
        want = expected_cost(cfg.model, PLANTS[cfg.id])
        got = a.estimates[cfg.id].cost_per_task.value
        tot = a.estimates[cfg.id].total_cost_usd
        if abs(got - want) > 1e-12 or abs(tot - want * N_CASES) > 1e-9:
            errs.append(f"{cfg.id}: {got} vs {want}")
    rec_ok = all(r.reconciliation.ok for r in sweep.runs)
    checks.append(
        _check(
            "cost_exact",
            not errs and rec_ok,
            "mean cost per task equals price book × planted tokens for every config, and every "
            "run reconciles three ways",
            expected="exact",
            observed=errs or "exact",
        )
    )

    # 2. Accuracy recovered exactly, with Wilson intervals.
    acc_errs = [
        c.id
        for c in PLANTED_CONFIGS
        if a.estimates[c.id].n_correct != PLANTS[c.id].correct
        or a.estimates[c.id].accuracy.lower
        != wilson_interval(PLANTS[c.id].correct, N_CASES, a.confidence).lower
    ]
    checks.append(
        _check(
            "accuracy_exact",
            not acc_errs,
            "the grader recovers exactly the planted number of correct answers per config",
            expected={c: p.correct for c, p in PLANTS.items()},
            observed={c: a.estimates[c].n_correct for c in PLANTS},
        )
    )

    # 3. Frontier: the dominated config is excluded, every other one is on it.
    want_front = ["cheap-bad", "cheap-risky", "safe", "premium"]
    checks.append(
        _check(
            "frontier_excludes_dominated",
            a.frontier == want_front and "safe" in a.dominated_by["dominated"],
            "non-dominated set, cheapest first; `dominated` is beaten by `safe` on both axes",
            expected=want_front,
            observed=a.frontier,
        )
    )

    # 4. The core property: selection uses the CI lower bound, not the point estimate.
    checks.append(
        _check(
            "selects_on_lower_bound",
            sel.chosen == "safe" and sel.naive_choice == "cheap-risky" and sel.naive_is_unsafe,
            "cheap-risky scores 96.0% (point ≥ 95%) but its lower bound is below target; the "
            "selector must pick `safe` and flag the naive choice as unsafe",
            expected={"chosen": "safe", "naive": "cheap-risky"},
            observed={"chosen": sel.chosen, "naive": sel.naive_choice},
        )
    )

    # 5. Saving against the most accurate config, and a paired comparison.
    want_saving = 1 - expected_cost("fake-large", PLANTS["safe"]) / expected_cost(
        "fake-large", PLANTS["premium"]
    )
    vs = sel.versus_most_accurate
    checks.append(
        _check(
            "saving_and_paired_delta",
            sel.most_accurate == "premium"
            and sel.saving_vs_most_accurate is not None
            and abs(sel.saving_vs_most_accurate - want_saving) < 1e-12
            and vs is not None
            and abs(vs.accuracy_delta - (-1 / N_CASES)) < 1e-12,
            "saving vs `premium` is exact; paired accuracy delta is −1 case",
            expected=round(want_saving, 6),
            observed=round(sel.saving_vs_most_accurate or 0.0, 6),
        )
    )

    # 6. cases_needed is the smallest n at which the bound would clear the target.
    risky = next(r for r in sel.rejections if r.config_id == "cheap-risky")
    n_need = risky.cases_needed
    ok_need = (
        n_need is not None
        and n_need == cases_needed(0.96, 0.95, a.confidence)
        and wilson_interval(round(0.96 * n_need), n_need, a.confidence).lower >= 0.95
        and wilson_interval(round(0.96 * (n_need - 1)), n_need - 1, a.confidence).lower < 0.95
    )
    checks.append(
        _check(
            "cases_needed_minimal",
            ok_need,
            "for a config rejected only on its interval, the reported sample size is the "
            "smallest at which the lower bound clears the target",
            observed=n_need,
        )
    )

    # 7. An unattainable target selects nothing and says why.
    strict = reselect(sweep, target=0.999)
    checks.append(
        _check(
            "unattainable_target",
            strict.chosen is None and not strict.eligible and "No config" in strict.explanation,
            "at a 99.9% target no config's lower bound qualifies; selection returns none",
            observed=strict.chosen,
        )
    )

    # 8. Mis-billing is caught by reconciliation.
    stale = dict(PLANTS)
    stale["safe"] = replace(PLANTS["safe"], price_factor=0.5)
    billed = await _planted(ds, stale)
    rec = billed.run("safe").reconciliation
    checks.append(
        _check(
            "reconciliation_catches_misbilling",
            not rec.ok
            and len(rec.mismatched_cases) > 0
            and any("safe" in w for w in billed.warnings)
            and all(r.reconciliation.ok for r in billed.runs if r.config.id != "safe"),
            "a provider billing at half the price-book rate fails reconciliation for that run only",
            expected="safe fails, others pass",
            observed={r.config.id: r.reconciliation.ok for r in billed.runs},
        )
    )

    # 9. Harness errors are excluded from accuracy and cost, and reported.
    flaky = dict(PLANTS)
    flaky["safe"] = replace(PLANTS["safe"], correct=189, harness_errors=10)
    errored = await _planted(ds, flaky)
    e = errored.analysis.estimates["safe"]
    checks.append(
        _check(
            "harness_errors_excluded",
            e.n_errors == 10
            and e.n_graded == N_CASES - 10
            and e.n_correct == 189
            and abs(e.total_cost_usd - expected_cost("fake-large", PLANTS["safe"]) * 190) < 1e-9
            and any("harness error" in w for w in errored.warnings),
            "10 transport failures: denominator 190, no cost billed for them, a sweep warning",
            expected={"graded": 190, "errors": 10},
            observed={"graded": e.n_graded, "errors": e.n_errors},
        )
    )

    # 10. A live sweep is capped by its budget.
    try:
        await run_sweep(
            _spec(backend="live", max_cost_usd=0.01),
            ds,
            provider_factory=planted_factory(PLANTS),
            simulation=None,
        )
        stopped, detail = False, "completed without hitting the cap"
    except BudgetExceededError as exc:
        stopped, detail = exc.spent < 0.01 + 8 * 0.06, str(exc)
    try:
        await run_sweep(_spec(backend="live"), ds, provider_factory=planted_factory(PLANTS))
        uncapped = False
    except SweepError:
        uncapped = True
    checks.append(
        _check(
            "live_budget_cap",
            stopped and uncapped,
            "a live sweep without max_cost_usd is refused, and one with a cap stops within "
            "`concurrency` responses of it",
            observed=detail,
        )
    )

    # 11. Deterministic: the same spec reproduces the same sweep id and numbers.
    again = await _planted(ds)

    def strip(s: ParetoSweep) -> str:
        d = s.model_dump(mode="json", exclude={"created_at", "duration_s", "git_sha"})
        for r in d["runs"]:
            r.pop("duration_s", None)
        return json.dumps(d, sort_keys=True)

    checks.append(
        _check(
            "deterministic",
            again.id == sweep.id and strip(again) == strip(sweep),
            "re-running the same spec gives a byte-identical analysis",
            observed=again.id,
        )
    )

    # 12. Interval coverage on planted truth (Wilson for accuracy, bootstrap for cost).
    gen = random.Random(11)  # noqa: S311 - statistical replication, not security
    covered_acc = covered_cost = 0
    reps = 300
    true_p, true_mean = 0.95, float(np.exp(-6.0 + 0.5 * 0.8**2))
    for i in range(reps):
        correct = np.array([1.0 if gen.random() < true_p else 0.0 for _ in range(300)])
        cost = np.array([gen.lognormvariate(-6.0, 0.8) for _ in range(300)])
        m = OutcomeMatrix(
            config_ids=("x",),
            case_ids=tuple(str(j) for j in range(300)),
            correct=correct[None, :],
            cost=cost[None, :],
            latency_ms=np.full((1, 300), 100.0),
        )
        est = analyze(m, n_resamples=400, seed=i, band_points=2).estimates["x"]
        covered_acc += est.accuracy.lower <= true_p <= est.accuracy.upper
        covered_cost += est.cost_per_task.lower <= true_mean <= est.cost_per_task.upper
    acc_cov, cost_cov = covered_acc / reps, covered_cost / reps
    checks.append(
        _check(
            "interval_coverage",
            acc_cov >= 0.92 and cost_cov >= 0.91,
            f"95% intervals cover planted truth in {reps} replications (accuracy p=0.95, "
            "log-normal cost)",
            expected="≈0.95",
            observed={"accuracy": acc_cov, "cost_per_task": cost_cov},
        )
    )

    # 13. Exports carry the same numbers.
    csv_rows = frontier_csv(sweep).strip().splitlines()
    js = json.loads(frontier_json(sweep))
    checks.append(
        _check(
            "exports_consistent",
            len(csv_rows) == 1 + len(PLANTED_CONFIGS)
            and len(cases_csv(sweep).strip().splitlines()) == 1 + N_CASES * len(PLANTED_CONFIGS)
            and js["selection"]["chosen"] == "safe"
            and js["frontier"] == want_front,
            "the CSV has one row per config and per case, and the JSON report carries the "
            "same frontier and selection",
        )
    )
    return checks


def run_selftest(data_dir: Path | None = None) -> FinopsSelfTest:
    started = time.perf_counter()
    ds = DatasetRepository(data_dir).load("procurement-golden")
    checks = asyncio.run(_run(ds))
    return FinopsSelfTest(
        passed=all(c.passed for c in checks),
        checks=checks,
        duration_s=time.perf_counter() - started,
    )


async def run_selftest_async(data_dir: Path | None = None) -> FinopsSelfTest:
    started = time.perf_counter()
    ds = DatasetRepository(data_dir).load("procurement-golden")
    checks = await _run(ds)
    return FinopsSelfTest(
        passed=all(c.passed for c in checks),
        checks=checks,
        duration_s=time.perf_counter() - started,
    )


def selftest_path(data_dir: Path) -> Path:
    return data_dir / "finops" / "selftest.json"


def save_selftest(result: FinopsSelfTest, data_dir: Path) -> Path:
    path = selftest_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(result.model_dump_json(indent=2), encoding="utf-8")
    return path


def load_selftest(data_dir: Path) -> FinopsSelfTest | None:
    path = selftest_path(data_dir)
    if not path.is_file():
        return None
    return FinopsSelfTest.model_validate_json(path.read_bytes())
