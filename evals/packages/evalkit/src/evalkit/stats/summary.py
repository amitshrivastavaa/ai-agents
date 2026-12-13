"""Turn a list of grades into a :class:`RunSummary`."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping

from evalkit.schemas.grade import Grade, Verdict
from evalkit.schemas.run import RunSummary
from evalkit.schemas.trajectory import TokenUsage
from evalkit.stats.intervals import bootstrap_ci, wilson_interval


def summarize_grades(
    grades: Iterable[Grade],
    *,
    strata_by_case: Mapping[str, str] | None = None,
    usage: TokenUsage | None = None,
    confidence: float = 0.95,
    seed: int = 0,
) -> RunSummary:
    """Aggregate grades with intervals.

    Errored grades are excluded from the pass-rate denominator (they measure
    the harness, not the agent) but are counted and surfaced separately so a
    flaky harness can never silently inflate a score.
    """
    grades = list(grades)
    passed = sum(g.verdict is Verdict.PASS for g in grades)
    failed = sum(g.verdict is Verdict.FAIL for g in grades)
    errored = sum(g.verdict is Verdict.ERROR for g in grades)
    scored = passed + failed

    metric_values: dict[str, list[float]] = defaultdict(list)
    for g in grades:
        if g.verdict in (Verdict.PASS, Verdict.FAIL):
            for m in g.metrics:
                metric_values[m.name].append(m.value)

    slices: dict[str, list[bool]] = defaultdict(list)
    if strata_by_case:
        for g in grades:
            key = strata_by_case.get(g.case_id)
            if key is not None and g.verdict in (Verdict.PASS, Verdict.FAIL):
                slices[key].append(g.passed)

    return RunSummary(
        n_cases=len(grades),
        n_passed=passed,
        n_failed=failed,
        n_errored=errored,
        pass_rate=wilson_interval(passed, scored, confidence),
        metrics={
            name: bootstrap_ci(vals, confidence=confidence, seed=seed)
            for name, vals in sorted(metric_values.items())
        },
        slices={
            key: wilson_interval(sum(v), len(v), confidence) for key, v in sorted(slices.items())
        },
        usage=usage or TokenUsage(),
    )
