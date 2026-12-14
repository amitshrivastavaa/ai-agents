"""Paired comparison of a candidate replay against a baseline.

Both sides are outcomes for the *same* golden cases, so every metric is
compared case by case:

* binary metrics (tool-call accuracy, pass rate, answer and state accuracy)
  get Wilson intervals per side, an exact one-sided McNemar test for a
  regression (H1: more pass→fail than fail→pass flips) and a paired
  bootstrap interval for the difference;
* mean metrics (step recall, step precision) get bootstrap intervals and a
  one-sided paired bootstrap p-value.

A candidate case that *errored* (the PR broke the agent) counts as a failure
on every metric. A case that is *unreplayable* (the recording no longer
applies and no driver could take over) is excluded from the paired set and
reported separately: the gate's coverage rule decides what that means.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable
from math import comb
from typing import Literal

import numpy as np

from evalkit.schemas import Contract
from evalkit.schemas.grade import Severity
from evalkit.schemas.run import Estimate
from evalkit.stats import bootstrap_ci, wilson_interval
from evalkit.stats.paired import paired_bootstrap_delta
from regression_gate.cassette import DIVERGENCE_HELP, Divergence, DivergenceKind
from regression_gate.policy import BINARY_METRICS, GatePolicy, MetricName
from regression_gate.replay import ReplayOutcome, ReplayResult

_SEVERITY_RANK = {Severity.INFO: 0, Severity.MINOR: 1, Severity.MAJOR: 2, Severity.CRITICAL: 3}


class ComparisonError(ValueError):
    """The two sides cannot be compared (different goldens, suites or grading)."""


class MetricComparison(Contract):
    metric: MetricName
    kind: Literal["binary", "mean"]
    n: int
    """Paired cases with a value on both sides."""
    baseline: Estimate
    candidate: Estimate
    delta: float
    """candidate − baseline."""
    delta_lower: float
    delta_upper: float
    p_regression: float
    """One-sided p-value for H1: the candidate is worse."""
    regressions: int = 0
    """Binary: cases that went from correct to incorrect."""
    improvements: int = 0


ChangeKind = Literal["regressed", "improved", "changed", "unreplayable"]


class CaseChange(Contract):
    case_id: str
    pack: str
    stratum: str
    critical: bool
    kind: ChangeKind
    baseline_pass: bool
    candidate_pass: bool | None
    baseline_tool_ok: bool
    candidate_tool_ok: bool | None
    candidate_status: str
    codes_added: tuple[str, ...] = ()
    codes_removed: tuple[str, ...] = ()
    divergence: Divergence | None = None
    error: str | None = None


class GateStratumDelta(Contract):
    stratum: str
    n: int
    baseline: float
    candidate: float
    delta: float
    regressions: int


class DriftSummary(Contract):
    kind: DivergenceKind
    cases: int
    packs: dict[str, int]
    explanation: str
    examples: tuple[str, ...]
    """Up to three distinct divergence details."""


class Comparison(Contract):
    baseline_label: str
    candidate_label: str
    golden: str
    golden_fingerprint: str
    suite: str
    baseline_agent_versions: dict[str, str]
    candidate_agent_versions: dict[str, str]
    baseline_prompt_versions: dict[str, str]
    candidate_prompt_versions: dict[str, str]
    n_cases: int
    n_paired: int
    n_unreplayable: int
    n_errors: int
    n_flaky: int
    n_behavior_changed: int
    """Paired cases whose trajectory differs from the baseline at all (even if still passing)."""
    metrics: tuple[MetricComparison, ...]
    changes: tuple[CaseChange, ...]
    strata: tuple[GateStratumDelta, ...]
    drift: tuple[DriftSummary, ...]
    errors: tuple[str, ...]
    """Distinct error messages (up to five)."""
    flaky: tuple[str, ...]

    def metric(self, name: str) -> MetricComparison | None:
        return next((m for m in self.metrics if m.metric == name), None)


# ── per-case values ───────────────────────────────────────────────────────


def tool_calls_ok(outcome: ReplayOutcome, policy: GatePolicy) -> bool:
    """No finding at or above the policy's severity whose code is a tool-call code."""
    if outcome.status != "ok":
        return False
    floor = _SEVERITY_RANK[policy.tool_call_min_severity]
    return not any(
        f.code.startswith(policy.tool_call_codes) and _SEVERITY_RANK[f.severity] >= floor
        for f in outcome.findings
    )


def case_values(outcome: ReplayOutcome, policy: GatePolicy) -> dict[str, float | None]:
    """Each metric's value for one case; ``None`` when it does not apply to the case."""
    if outcome.status == "error":
        return {
            "tool_call_accuracy": 0.0,
            "pass_rate": 0.0,
            "answer_accuracy": 0.0,
            "state_accuracy": 0.0,
            "step_recall": 0.0,
            "step_precision": 0.0,
        }

    def flag(v: bool | None) -> float | None:
        return None if v is None else float(v)

    return {
        "tool_call_accuracy": float(tool_calls_ok(outcome, policy)),
        "pass_rate": float(outcome.passed),
        "answer_accuracy": flag(outcome.answer_correct),
        "state_accuracy": flag(outcome.state_correct),
        "step_recall": outcome.step_recall,
        "step_precision": outcome.step_precision,
    }


def _blocking_codes(outcome: ReplayOutcome) -> set[str]:
    return {f.code for f in outcome.findings if f.severity in (Severity.MAJOR, Severity.CRITICAL)}


# ── statistics ────────────────────────────────────────────────────────────


def mcnemar_one_sided(regressions: int, improvements: int) -> float:
    """Exact P(X ≥ regressions) for X ~ Binomial(regressions + improvements, ½)."""
    n = regressions + improvements
    if n == 0 or regressions == 0:
        return 1.0
    tail: float = sum(comb(n, i) for i in range(regressions, n + 1)) / 2**n
    return min(1.0, tail)


def _bootstrap_one_sided(base: np.ndarray, cand: np.ndarray, resamples: int, seed: int) -> float:
    """One-sided paired bootstrap p-value for H1: mean(cand − base) < 0."""
    diffs = cand - base
    point = float(diffs.mean())
    if point >= 0 or diffs.size == 0:
        return 1.0
    gen = np.random.default_rng(seed)
    means = diffs[gen.integers(0, diffs.size, size=(resamples, diffs.size))].mean(axis=1)
    # Shift to H0 (mean 0): how often is a null draw at least as low as observed?
    return float(((means - point) <= point).mean())


def _compare_metric(
    metric: MetricName,
    pairs: list[tuple[float, float]],
    policy: GatePolicy,
) -> MetricComparison:
    base = np.asarray([a for a, _ in pairs], dtype=float)
    cand = np.asarray([b for _, b in pairs], dtype=float)
    n = len(pairs)
    seed = policy.seed
    delta = paired_bootstrap_delta(
        base.tolist(), cand.tolist(), n_resamples=policy.bootstrap_resamples, seed=seed
    )
    if metric in BINARY_METRICS:
        regressions = int(((base == 1) & (cand == 0)).sum())
        improvements = int(((base == 0) & (cand == 1)).sum())
        return MetricComparison(
            metric=metric,
            kind="binary",
            n=n,
            baseline=wilson_interval(int(base.sum()), n),
            candidate=wilson_interval(int(cand.sum()), n),
            delta=delta.delta,
            delta_lower=delta.lower,
            delta_upper=delta.upper,
            p_regression=mcnemar_one_sided(regressions, improvements),
            regressions=regressions,
            improvements=improvements,
        )
    return MetricComparison(
        metric=metric,
        kind="mean",
        n=n,
        baseline=bootstrap_ci(base.tolist(), n_resamples=policy.bootstrap_resamples, seed=seed),
        candidate=bootstrap_ci(cand.tolist(), n_resamples=policy.bootstrap_resamples, seed=seed),
        delta=delta.delta,
        delta_lower=delta.lower,
        delta_upper=delta.upper,
        p_regression=_bootstrap_one_sided(base, cand, policy.bootstrap_resamples, seed),
        regressions=int((cand < base).sum()),
        improvements=int((cand > base).sum()),
    )


# ── the comparison ────────────────────────────────────────────────────────


def check_comparable(baseline: ReplayResult, candidate: ReplayResult) -> None:
    if baseline.golden_fingerprint != candidate.golden_fingerprint:
        raise ComparisonError(
            f"baseline and candidate replay different goldens "
            f"({baseline.golden_fingerprint} vs {candidate.golden_fingerprint})"
        )
    if baseline.suite_fingerprint != candidate.suite_fingerprint:
        raise ComparisonError("baseline and candidate were graded against different suites")
    if baseline.strict != candidate.strict:
        raise ComparisonError("baseline and candidate were graded with different strictness")
    if baseline.grader != candidate.grader:
        raise ComparisonError(
            f"baseline and candidate used different graders ({baseline.grader} vs "
            f"{candidate.grader}); re-grade both with the same version"
        )


def _change(b: ReplayOutcome, c: ReplayOutcome, policy: GatePolicy) -> CaseChange | None:
    critical = policy.is_critical(b.tags)
    b_tool = tool_calls_ok(b, policy)
    common = {
        "case_id": b.case_id,
        "pack": b.pack,
        "stratum": b.stratum,
        "critical": critical,
        "baseline_pass": b.passed,
        "baseline_tool_ok": b_tool,
        "candidate_status": c.status,
        "divergence": c.divergence,
        "error": c.error,
    }
    if c.status == "unreplayable":
        return CaseChange(
            **common, kind="unreplayable", candidate_pass=None, candidate_tool_ok=None
        )
    c_tool = tool_calls_ok(c, policy)
    added = tuple(sorted(_blocking_codes(c) - _blocking_codes(b)))
    removed = tuple(sorted(_blocking_codes(b) - _blocking_codes(c)))
    worse = (b.passed and not c.passed) or (b_tool and not c_tool)
    better = (not b.passed and c.passed) or (not b_tool and c_tool)
    if worse:
        kind: ChangeKind = "regressed"
    elif better:
        kind = "improved"
    elif c.digest != b.digest or added or removed:
        kind = "changed"
    else:
        return None
    return CaseChange(
        **common,
        kind=kind,
        candidate_pass=c.passed,
        candidate_tool_ok=c_tool,
        codes_added=added,
        codes_removed=removed,
    )


def _drift(outcomes: Iterable[ReplayOutcome]) -> tuple[DriftSummary, ...]:
    by_kind: dict[str, list[ReplayOutcome]] = defaultdict(list)
    for o in outcomes:
        if o.divergence is not None:
            by_kind[o.divergence.kind].append(o)
    order = list(DIVERGENCE_HELP)
    out = []
    for kind in sorted(by_kind, key=order.index):
        rows = by_kind[kind]
        details = list(dict.fromkeys(o.divergence.detail for o in rows if o.divergence))
        out.append(
            DriftSummary(
                kind=rows[0].divergence.kind,  # type: ignore[union-attr]
                cases=len(rows),
                packs=dict(sorted(Counter(o.pack for o in rows).items())),
                explanation=DIVERGENCE_HELP[kind],
                examples=tuple(details[:3]),
            )
        )
    return tuple(out)


def compare(baseline: ReplayResult, candidate: ReplayResult, policy: GatePolicy) -> Comparison:
    check_comparable(baseline, candidate)
    base = baseline.by_id()
    cand = candidate.by_id()
    missing = sorted(set(base) - set(cand))
    if missing:
        raise ComparisonError(f"candidate has no outcome for {len(missing)} case(s): {missing[:3]}")

    paired: list[tuple[ReplayOutcome, ReplayOutcome]] = [
        (base[k], cand[k])
        for k in sorted(base)
        if base[k].status == "ok" and cand[k].status != "unreplayable"
    ]
    metric_names: list[MetricName] = [
        "tool_call_accuracy",
        "pass_rate",
        "answer_accuracy",
        "state_accuracy",
        "step_recall",
        "step_precision",
    ]
    values = [(case_values(b, policy), case_values(c, policy)) for b, c in paired]
    metrics = []
    for name in metric_names:
        pairs = [
            (bv[name], cv[name])
            for bv, cv in values
            if bv[name] is not None and cv[name] is not None
        ]
        if pairs:
            metrics.append(_compare_metric(name, pairs, policy))  # type: ignore[arg-type]

    changes = [
        ch
        for k in sorted(base)
        if base[k].status == "ok" and (ch := _change(base[k], cand[k], policy)) is not None
    ]
    order = {"regressed": 0, "unreplayable": 1, "improved": 2, "changed": 3}
    changes.sort(key=lambda ch: (order[ch.kind], not ch.critical, ch.case_id))

    strata_pairs: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for (b, _), (bv, cv) in zip(paired, values, strict=True):
        strata_pairs[b.stratum].append(
            (bv["tool_call_accuracy"] or 0.0, cv["tool_call_accuracy"] or 0.0)
        )
    strata = tuple(
        GateStratumDelta(
            stratum=s,
            n=len(p),
            baseline=float(np.mean([a for a, _ in p])),
            candidate=float(np.mean([b for _, b in p])),
            delta=float(np.mean([b - a for a, b in p])),
            regressions=sum(1 for a, b in p if a > b),
        )
        for s, p in sorted(strata_pairs.items())
    )
    errors = tuple(
        dict.fromkeys(o.error for o in candidate.outcomes if o.status == "error" and o.error)
    )[:5]
    return Comparison(
        baseline_label=baseline.label,
        candidate_label=candidate.label,
        golden=baseline.golden,
        golden_fingerprint=baseline.golden_fingerprint,
        suite=baseline.suite,
        baseline_agent_versions=baseline.agent_versions,
        candidate_agent_versions=candidate.agent_versions,
        baseline_prompt_versions=baseline.prompt_versions,
        candidate_prompt_versions=candidate.prompt_versions,
        n_cases=len(base),
        n_paired=len(paired),
        n_unreplayable=sum(1 for o in candidate.outcomes if o.status == "unreplayable"),
        n_errors=sum(1 for o in candidate.outcomes if o.status == "error"),
        n_flaky=sum(1 for o in candidate.outcomes if o.flaky),
        n_behavior_changed=sum(1 for b, c in paired if b.digest != c.digest),
        metrics=tuple(metrics),
        changes=tuple(changes),
        strata=strata,
        drift=_drift(candidate.outcomes),
        errors=errors,
        flaky=tuple(o.case_id for o in candidate.outcomes if o.flaky),
    )
