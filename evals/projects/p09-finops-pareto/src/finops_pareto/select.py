"""Pick the cheapest config that *provably* meets an accuracy target.

The rule is deliberately conservative: a config is eligible only when the
**lower bound** of its accuracy interval is at or above the target. A config
whose point estimate clears the target but whose interval does not is not
"probably fine" — on this sample it is indistinguishable from one that misses
the target, and choosing it is how a cost cut turns into a quality incident.

The report therefore shows both choices: the safe one (CI lower bound) and the
naive one (point estimate), flags when they differ, and for every config the
sample would need to grow for the bound to clear the target if its accuracy
held, so "collect more cases" is a concrete number rather than advice.
"""

from __future__ import annotations

from typing import Literal

import numpy as np
from pydantic import Field

from evalkit.schemas import Contract
from evalkit.stats import mcnemar_exact, paired_bootstrap_delta, wilson_interval
from finops_pareto.pareto import OutcomeMatrix, ParetoAnalysis

Objective = Literal["cost_per_task", "cost_per_correct_task"]
RejectionReason = Literal["no_graded_cases", "point_below_target", "lower_bound_below_target"]


class SelectionRejection(Contract):
    config_id: str
    reason: RejectionReason
    accuracy: float
    lower: float
    cases_needed: int | None = Field(
        description="Graded cases at which the lower bound would clear the target if the "
        "observed accuracy held; None when the point estimate itself is below target."
    )


class PairedComparison(Contract):
    """``b`` relative to ``a`` on the cases both graded."""

    a: str
    b: str
    n: int
    accuracy_delta: float
    accuracy_delta_lower: float
    accuracy_delta_upper: float
    mcnemar_p: float
    only_a_correct: int
    only_b_correct: int
    cost_per_task_delta: float
    cost_ratio: float | None


class ConfigSelection(Contract):
    target: float = Field(gt=0, le=1)
    confidence: float
    objective: Objective
    chosen: str | None
    eligible: list[str]
    """Eligible configs, cheapest first by the objective."""
    naive_choice: str | None
    """What point-estimate selection would have picked."""
    naive_is_unsafe: bool
    rejections: list[SelectionRejection]
    most_accurate: str | None
    saving_vs_most_accurate: float | None
    """Fractional per-task saving of the chosen config against the most accurate one."""
    versus_most_accurate: PairedComparison | None
    explanation: str


def cases_needed(
    accuracy: float, target: float, confidence: float, limit: int = 200_000
) -> int | None:
    """Smallest n at which ``wilson(accuracy·n, n).lower ≥ target`` (None if unreachable)."""
    if accuracy <= target:
        return None
    lo, hi = 1, 1
    while hi <= limit and wilson_interval(round(accuracy * hi), hi, confidence).lower < target:
        lo, hi = hi, hi * 2
    if hi > limit:
        return None
    while lo < hi:
        mid = (lo + hi) // 2
        if wilson_interval(round(accuracy * mid), mid, confidence).lower >= target:
            hi = mid
        else:
            lo = mid + 1
    return hi


def compare(m: OutcomeMatrix, a: str, b: str, *, seed: int = 0) -> PairedComparison:
    ia, ib = m.row(a), m.row(b)
    both = ~np.isnan(m.correct[ia]) & ~np.isnan(m.correct[ib])
    ca, cb = m.correct[ia][both], m.correct[ib][both]
    delta = paired_bootstrap_delta(ca.tolist(), cb.tolist(), seed=seed, n_resamples=4000)
    mc = mcnemar_exact([bool(x) for x in ca], [bool(x) for x in cb])
    cost_a = float(np.nanmean(m.cost[ia][both])) if both.any() else 0.0
    cost_b = float(np.nanmean(m.cost[ib][both])) if both.any() else 0.0
    return PairedComparison(
        a=a,
        b=b,
        n=int(both.sum()),
        accuracy_delta=delta.delta,
        accuracy_delta_lower=delta.lower,
        accuracy_delta_upper=delta.upper,
        mcnemar_p=mc.p_value,
        only_a_correct=mc.only_a,
        only_b_correct=mc.only_b,
        cost_per_task_delta=cost_b - cost_a,
        cost_ratio=cost_b / cost_a if cost_a > 0 else None,
    )


def _objective_value(analysis: ParetoAnalysis, cid: str, objective: Objective) -> float:
    est = analysis.estimates[cid]
    if objective == "cost_per_correct_task":
        return est.cost_per_correct_task.value if est.cost_per_correct_task else float("inf")
    return est.cost_per_task.value


def select_config(
    m: OutcomeMatrix,
    analysis: ParetoAnalysis,
    *,
    target: float = 0.95,
    objective: Objective = "cost_per_task",
    seed: int = 0,
) -> ConfigSelection:
    if not 0 < target <= 1:
        raise ValueError("target must be in (0, 1]")
    conf = analysis.confidence
    ests = analysis.estimates

    def key(cid: str) -> tuple[float, float, str]:
        return (_objective_value(analysis, cid, objective), -ests[cid].accuracy.lower, cid)

    eligible: list[str] = []
    rejections: list[SelectionRejection] = []
    for cid in m.config_ids:
        acc = ests[cid].accuracy
        if ests[cid].n_graded == 0:
            reason: RejectionReason = "no_graded_cases"
        elif acc.lower >= target:
            eligible.append(cid)
            continue
        elif acc.value >= target:
            reason = "lower_bound_below_target"
        else:
            reason = "point_below_target"
        rejections.append(
            SelectionRejection(
                config_id=cid,
                reason=reason,
                accuracy=acc.value,
                lower=acc.lower,
                cases_needed=cases_needed(acc.value, target, conf)
                if reason == "lower_bound_below_target"
                else None,
            )
        )
    eligible.sort(key=key)
    chosen = eligible[0] if eligible else None

    naive_pool = [c for c in m.config_ids if ests[c].n_graded and ests[c].accuracy.value >= target]
    naive = min(naive_pool, key=key) if naive_pool else None
    naive_unsafe = naive is not None and naive != chosen and ests[naive].accuracy.lower < target

    graded = [c for c in m.config_ids if ests[c].n_graded]
    most_accurate = (
        max(graded, key=lambda c: (ests[c].accuracy.value, -ests[c].cost_per_task.value))
        if graded
        else None
    )
    saving = None
    versus = None
    if chosen and most_accurate and chosen != most_accurate:
        top = _objective_value(analysis, most_accurate, objective)
        if top > 0:
            saving = 1.0 - _objective_value(analysis, chosen, objective) / top
        versus = compare(m, most_accurate, chosen, seed=seed)

    pct = f"{target:.0%}"
    if chosen is None:
        best = max(graded, key=lambda c: ests[c].accuracy.lower, default=None)
        explanation = f"No config's {conf:.0%} lower bound reaches {pct}." + (
            f" Highest lower bound: {best} at {ests[best].accuracy.lower:.1%}." if best else ""
        )
    else:
        e = ests[chosen]
        explanation = (
            f"{chosen} is the cheapest config whose {conf:.0%} lower bound "
            f"({e.accuracy.lower:.1%}) is at or above {pct}."
        )
        if naive_unsafe and naive is not None:
            explanation += (
                f" Point-estimate selection would pick {naive} "
                f"({ests[naive].accuracy.value:.1%}), but its lower bound is "
                f"{ests[naive].accuracy.lower:.1%}."
            )
    return ConfigSelection(
        target=target,
        confidence=conf,
        objective=objective,
        chosen=chosen,
        eligible=eligible,
        naive_choice=naive,
        naive_is_unsafe=naive_unsafe,
        rejections=rejections,
        most_accurate=most_accurate,
        saving_vs_most_accurate=saving,
        versus_most_accurate=versus,
        explanation=explanation,
    )
