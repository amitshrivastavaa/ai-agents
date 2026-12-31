"""Run an agent over a set of cases, grade every case and record the run.

The runner owns the cross-cutting concerns every suite needs, so projects
don't re-implement them:

* bounded concurrency and a per-case timeout;
* classifying failures — agent failures are graded FAIL by the grader, while
  harness failures (exceptions, timeouts) become ``Verdict.ERROR`` and are
  excluded from the pass-rate denominator;
* summary statistics with intervals, per-stratum slices and token cost;
* the run fingerprint (config hash, seed, dataset fingerprint, git SHA) and
  optional persistence to a :class:`RunStore`.
"""

from __future__ import annotations

import asyncio
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from evalkit.hashing import stable_hash
from evalkit.logging import get_logger
from evalkit.schemas._base import utcnow
from evalkit.schemas.case import EvalCase
from evalkit.schemas.grade import Grade, Verdict
from evalkit.schemas.run import EvalRun, RunStatus
from evalkit.schemas.trajectory import TokenUsage, Trajectory
from evalkit.stats import summarize_grades
from evalkit.storage.store import CaseResult, RunStore
from evalkit.sut.protocol import AgentUnderTest, RunContext

GraderFn = Callable[..., Grade]
"""Grades a final output: ``grader(case, output, trajectory_id=...) -> Grade``."""


@runtime_checkable
class TrajectoryAwareGrader(Protocol):
    """A grader that needs the whole trajectory (step-level grading), not just the output."""

    id: str

    def grade_trajectory(self, case: EvalCase, trajectory: Trajectory) -> Grade: ...


LOG = get_logger("evalkit.runner")


@dataclass(frozen=True, slots=True)
class SuiteResult:
    run: EvalRun
    results: tuple[CaseResult, ...]

    @property
    def grades(self) -> tuple[Grade, ...]:
        return tuple(r.grade for r in self.results)


def detect_git_sha(cwd: Path | None = None) -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"],  # noqa: S607
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


def _error_grade(case: EvalCase, grader_id: str, message: str) -> Grade:
    return Grade(
        case_id=case.id, grader=grader_id, verdict=Verdict.ERROR, score=0.0, rationale=message
    )


async def run_suite(
    agent: AgentUnderTest,
    cases: Sequence[EvalCase],
    grader: GraderFn | TrajectoryAwareGrader,
    *,
    run_id: str,
    project: str,
    suite: str,
    seed: int,
    config: dict[str, Any] | None = None,
    dataset_name: str | None = None,
    dataset_fingerprint: str | None = None,
    concurrency: int = 8,
    timeout_s: float = 300.0,
    store: RunStore | None = None,
    git_sha: str | None = None,
    on_result: Callable[[CaseResult], None] | None = None,
) -> SuiteResult:
    if concurrency < 1:
        raise ValueError("concurrency must be >= 1")
    grader_id = str(getattr(grader, "id", getattr(grader, "__name__", "grader")))
    config = {**(config or {}), "grader": grader_id, "timeout_s": timeout_s}
    run = EvalRun(
        run_id=run_id,
        project=project,
        suite=suite,
        dataset_name=dataset_name,
        dataset_fingerprint=dataset_fingerprint,
        agent=agent.identity,
        config=config,
        config_hash=stable_hash(config),
        seed=seed,
        git_sha=git_sha,
        status=RunStatus.RUNNING,
    )
    if store is not None:
        store.save_run(run)

    semaphore = asyncio.Semaphore(concurrency)
    ctx = RunContext(run_id=run_id, seed=seed, timeout_s=timeout_s)

    async def one(case: EvalCase) -> CaseResult:
        async with semaphore:
            trajectory: Trajectory | None = None
            try:
                trajectory = await asyncio.wait_for(agent.run(case, ctx), timeout=timeout_s)
                if isinstance(grader, TrajectoryAwareGrader):
                    grade = grader.grade_trajectory(case, trajectory)
                else:
                    grade = grader(
                        case, trajectory.final_output, trajectory_id=trajectory.trajectory_id
                    )
            except TimeoutError:
                grade = _error_grade(case, grader_id, f"timed out after {timeout_s:g}s")
            except Exception as exc:  # harness failure: record, never crash the suite
                LOG.warning("case_error", case_id=case.id, error=repr(exc))
                grade = _error_grade(case, grader_id, f"{type(exc).__name__}: {exc}")
            result = CaseResult(grade=grade, trajectory=trajectory)
            if on_result is not None:
                on_result(result)
            return result

    try:
        results = tuple(await asyncio.gather(*(one(c) for c in cases)))
    except BaseException as exc:
        if store is not None:
            store.save_run(
                run.model_copy(
                    update={
                        "status": RunStatus.CANCELLED
                        if isinstance(exc, asyncio.CancelledError)
                        else RunStatus.FAILED,
                        "finished_at": utcnow(),
                        "error": repr(exc),
                    }
                )
            )
        raise

    usage = TokenUsage()
    for r in results:
        if r.trajectory is not None:
            usage = usage + r.trajectory.usage
    summary = summarize_grades(
        [r.grade for r in results],
        strata_by_case={c.id: c.strata.key for c in cases},
        usage=usage,
        seed=seed,
    )
    run = run.model_copy(
        update={
            "status": RunStatus.SUCCEEDED,
            "finished_at": utcnow(),
            "summary": summary,
        }
    )
    if store is not None:
        store.add_results(run_id, results)
        store.save_run(run)
    return SuiteResult(run=run, results=results)
