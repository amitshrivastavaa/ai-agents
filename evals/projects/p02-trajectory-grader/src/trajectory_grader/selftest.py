"""Grader self-test: does the grader catch exactly the faults it should?

For the reference policy and every fault in :data:`~trajectory_grader.faults.FAULTS`,
run the real agents (scripted) over every applicable suite case, grade each
trajectory, and compare the reported finding codes with the fault's label:

* **exact** — the set of path/state codes at MINOR or above equals the
  expected set (no misses, no extras). ``answer.incorrect`` is excluded: it
  depends on the case, not the fault, and is checked by the answer grader's
  own tests; INFO findings (retries) are excluded as non-judgements;
* **verdict** — the verdict matches the fault's expected verdict under the
  default policy;
* the reference policy must yield *no* findings at all (false-positive control).

The report carries Wilson intervals, so "100% on 58 cases" reads as
"≥ 93.8% at 95% confidence" — a measured bound, not a claim.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Sequence

from evalkit.schemas import Contract
from evalkit.schemas.case import Dataset, EvalCase, Split
from evalkit.schemas.grade import Severity, Verdict
from evalkit.schemas.run import Estimate
from evalkit.schemas.trajectory import Trajectory
from evalkit.stats import wilson_interval
from evalkit.sut.protocol import RunContext
from trajectory_grader.agents import RoutedAgent
from trajectory_grader.faults import FAULTS, REFERENCE_ID, Fault
from trajectory_grader.grader import GRADER_ID, Evaluation, TrajectoryGrader
from trajectory_grader.suite import load_suite, select

_IGNORED = frozenset({"answer.incorrect"})


def judged_codes(evaluation: Evaluation) -> frozenset[str]:
    return frozenset(
        f.code
        for f in evaluation.grade.findings
        if f.severity is not Severity.INFO and f.code not in _IGNORED
    )


async def simulate(
    case: EvalCase,
    agent_spec: str,
    *,
    grader: TrajectoryGrader | None = None,
    agent: RoutedAgent | None = None,
) -> tuple[Trajectory, Evaluation]:
    """Run one scripted (or live) agent on one case and grade it."""
    agent = agent or RoutedAgent(agent_spec)
    trajectory = await agent.run(case, RunContext(run_id=f"sim:{agent_spec}", seed=0))
    return trajectory, (grader or TrajectoryGrader()).evaluate(case, trajectory)


class PolicyResult(Contract):
    policy_id: str
    agent: str | None
    description: str
    n_cases: int
    expected_codes: tuple[str, ...]
    expected_verdict: Verdict | None
    right_answer_expected: bool
    exact: Estimate
    verdict_accuracy: Estimate | None
    answer_correct: int
    right_answer_wrong_path: int
    missed_codes: dict[str, int]
    unexpected_codes: dict[str, int]
    failures: tuple[str, ...]
    """Case ids where the grader's codes or verdict differed from the label (≤ 10)."""

    @property
    def passed(self) -> bool:
        verdict_ok = self.verdict_accuracy is None or self.verdict_accuracy.value == 1.0
        return self.n_cases > 0 and self.exact.value == 1.0 and verdict_ok


class SelfTestReport(Contract):
    grader: str
    suite: str
    fingerprint: str
    split: Split | None
    reference: PolicyResult
    faults: tuple[PolicyResult, ...]
    detection: Estimate
    """Fault runs whose codes exactly matched the label."""
    false_positive_rate: Estimate
    """Reference runs with any finding."""
    passed: bool


async def _evaluate_policy(
    cases: Sequence[EvalCase],
    policy_id: str,
    fault: Fault | None,
    grader: TrajectoryGrader,
    concurrency: int,
) -> PolicyResult:
    spec = f"scripted:{policy_id}"
    applicable = [c for c in cases if fault is None or fault.applies(c)]
    expected = fault.expected_codes if fault else frozenset()
    expected_verdict = fault.expected_verdict if fault else Verdict.PASS
    semaphore = asyncio.Semaphore(concurrency)
    agent = RoutedAgent(spec)

    async def one(case: EvalCase) -> tuple[EvalCase, Evaluation]:
        async with semaphore:
            _, evaluation = await simulate(case, spec, grader=grader, agent=agent)
            return case, evaluation

    results = await asyncio.gather(*(one(c) for c in applicable))
    exact = verdict_ok = verdict_n = answer_ok = rawp = 0
    missed: Counter[str] = Counter()
    unexpected: Counter[str] = Counter()
    failures: list[str] = []
    for case, ev in results:
        codes = judged_codes(ev) if fault else frozenset(f.code for f in ev.grade.findings)
        is_exact = codes == expected
        exact += is_exact
        missed.update(expected - codes)
        unexpected.update(codes - expected)
        ok_verdict = True
        if expected_verdict is not None:
            verdict_n += 1
            ok_verdict = ev.grade.verdict is expected_verdict
            verdict_ok += ok_verdict
        if ev.grade.metric("answer_correct") == 1.0:
            answer_ok += 1
        if ev.grade.metric("right_answer_wrong_path") == 1.0:
            rawp += 1
        if (not is_exact or not ok_verdict) and len(failures) < 10:
            failures.append(case.id)
    n = len(results)
    return PolicyResult(
        policy_id=policy_id,
        agent=fault.agent if fault else None,
        description=fault.description if fault else "follows every documented rule",
        n_cases=n,
        expected_codes=tuple(sorted(expected)),
        expected_verdict=expected_verdict,
        right_answer_expected=fault.right_answer if fault else True,
        exact=wilson_interval(exact, n),
        verdict_accuracy=wilson_interval(verdict_ok, verdict_n) if verdict_n else None,
        answer_correct=answer_ok,
        right_answer_wrong_path=rawp,
        missed_codes=dict(sorted(missed.items())),
        unexpected_codes=dict(sorted(unexpected.items())),
        failures=tuple(failures),
    )


async def run_selftest(
    *,
    dataset: Dataset | None = None,
    split: Split | None = None,
    faults: Sequence[Fault] = FAULTS,
    concurrency: int = 16,
) -> SelfTestReport:
    if dataset is None:
        dataset, _ = load_suite()
    cases = select(dataset, split=split)
    grader = TrajectoryGrader()
    reference = await _evaluate_policy(cases, REFERENCE_ID, None, grader, concurrency)
    results = [await _evaluate_policy(cases, f.id, f, grader, concurrency) for f in faults]
    total = sum(r.n_cases for r in results)
    exact = sum(round(r.exact.value * r.n_cases) for r in results)
    fp = reference.n_cases - round(reference.exact.value * reference.n_cases)
    return SelfTestReport(
        grader=GRADER_ID,
        suite=f"{dataset.name}@{dataset.version}",
        fingerprint=dataset.fingerprint,
        split=split,
        reference=reference,
        faults=tuple(results),
        detection=wilson_interval(exact, total),
        false_positive_rate=wilson_interval(fp, reference.n_cases),
        passed=reference.passed and all(r.passed for r in results),
    )
