"""Replay golden cases against the agent code in the current checkout.

For each golden case the repository agent is constructed fresh from the
checkout under test (``EVALKIT_AGENTS_ROOT`` or the enclosing repository),
its model client replaced by a :class:`~regression_gate.cassette.CassetteClient`
loaded with that case's recorded exchanges. The trajectory it produces is
graded by the Project 02 grader against the suite's frozen spec.

The baseline side of a comparison is built the same way from the goldens
themselves (:func:`baseline_from_golden`): their recorded trajectories are
re-graded with the *current* grader, so a grader upgrade never shows up as an
agent regression.
"""

from __future__ import annotations

import asyncio
import gzip
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import Field

from evalkit.hashing import canonical_json
from evalkit.runner import detect_git_sha
from evalkit.schemas import Contract
from evalkit.schemas.case import EvalCase
from evalkit.schemas.grade import Grade, Severity, Verdict
from evalkit.schemas.trajectory import Trajectory
from evalkit.sut.protocol import RunContext
from evalkit.sut.repo_agents import agents_root
from regression_gate.cassette import CassetteClient, CassetteMissError, ClientFactory, Divergence
from regression_gate.golden import (
    GoldenCase,
    GoldenStore,
    behavior_digest,
    golden_dataset,
    normalize_trajectory,
)
from trajectory_grader.agents import AgentSpecError, DriverSpec, build_agent
from trajectory_grader.grader import GRADER_ID, GradePolicy, TrajectoryGrader

OnDivergence = Literal["driver", "fail"]
CaseStatus = Literal["ok", "unreplayable", "error"]


class FindingRef(Contract):
    code: str
    severity: Severity
    step_index: int | None = None


class ReplayOutcome(Contract):
    case_id: str
    pack: str
    stratum: str
    tags: tuple[str, ...]
    status: CaseStatus
    """``ok``: graded; ``unreplayable``: the cassette diverged and no driver could take
    over; ``error``: the agent or harness raised (counted as a failure)."""
    verdict: Verdict
    score: float = 0.0
    answer_correct: bool | None = None
    state_correct: bool | None = None
    step_recall: float = 0.0
    step_precision: float = 0.0
    findings: tuple[FindingRef, ...] = ()
    divergence: Divergence | None = None
    fallback_turns: int = 0
    digest: str | None = None
    """Behaviour digest of the trajectory (``None`` when there is none)."""
    runs: int = 1
    agreeing: int = 1
    """Runs whose verdict matches the reported one (flake control)."""
    flaky: bool = False
    error: str | None = None

    @property
    def passed(self) -> bool:
        return self.status == "ok" and self.verdict is Verdict.PASS


class ReplayResult(Contract):
    kind: Literal["golden", "replay"]
    label: str
    golden: str
    golden_fingerprint: str
    suite: str
    suite_fingerprint: str
    driver: str
    """The golden's approved driver; also the fallback after a divergence."""
    on_divergence: OnDivergence = "driver"
    live: bool = False
    grader: str
    strict: bool
    repeats: int = 1
    agent_versions: dict[str, str] = Field(default_factory=dict)
    prompt_versions: dict[str, str] = Field(default_factory=dict)
    git_sha: str | None = None
    created_at: datetime
    outcomes: tuple[ReplayOutcome, ...]

    def by_id(self) -> dict[str, ReplayOutcome]:
        return {o.case_id: o for o in self.outcomes}


def _metric(grade: Grade, name: str) -> float | None:
    for m in grade.metrics:
        if m.name == name:
            return m.value
    return None


def _outcome(
    golden: GoldenCase,
    grade: Grade | None,
    trajectory: Trajectory | None,
    *,
    status: CaseStatus,
    divergence: Divergence | None = None,
    fallback_turns: int = 0,
    error: str | None = None,
) -> ReplayOutcome:
    base = {
        "case_id": golden.case_id,
        "pack": golden.pack,
        "stratum": golden.stratum,
        "tags": golden.tags,
        "status": status,
        "divergence": divergence,
        "fallback_turns": fallback_turns,
        "error": error,
        "digest": behavior_digest(trajectory) if trajectory is not None else None,
    }
    if grade is None:
        return ReplayOutcome(**base, verdict=Verdict.ERROR)
    answer = _metric(grade, "answer_correct")
    state = _metric(grade, "state_correct")
    return ReplayOutcome(
        **base,
        verdict=grade.verdict,
        score=grade.score,
        answer_correct=None if answer is None else answer >= 1.0,
        state_correct=None if state is None else state >= 1.0,
        step_recall=_metric(grade, "step_recall") or 0.0,
        step_precision=_metric(grade, "step_precision") or 0.0,
        findings=tuple(
            FindingRef(code=f.code, severity=f.severity, step_index=f.step_index)
            for f in grade.findings
        ),
    )


def _grader(strict: bool) -> TrajectoryGrader:
    fail_on = (Severity.CRITICAL, Severity.MAJOR) if strict else (Severity.CRITICAL,)
    return TrajectoryGrader(GradePolicy(fail_on=fail_on))


def baseline_from_golden(
    store: GoldenStore, *, strict: bool = False, label: str = "golden"
) -> ReplayResult:
    """The approved side of a comparison: golden trajectories, re-graded now."""
    _, cases = golden_dataset(store)
    grader = _grader(strict)
    outcomes = tuple(
        _outcome(
            g, grader.grade_trajectory(cases[g.case_id], g.trajectory), g.trajectory, status="ok"
        )
        for g in store.cases
    )
    m = store.manifest
    return ReplayResult(
        kind="golden",
        label=label,
        golden=m.name,
        golden_fingerprint=m.fingerprint,
        suite=f"{m.suite}@{m.suite_version}",
        suite_fingerprint=m.suite_fingerprint,
        driver=m.driver,
        grader=GRADER_ID,
        strict=strict,
        agent_versions=m.agent_versions,
        prompt_versions=m.prompt_versions,
        git_sha=m.git_sha,
        created_at=m.created_at,
        outcomes=outcomes,
    )


class _Run(Contract):
    status: CaseStatus
    trajectory: Trajectory | None = None
    grade: Grade | None = None
    divergence: Divergence | None = None
    fallback_turns: int = 0
    error: str | None = None


def _fallback_factories(
    driver: DriverSpec, *, on_divergence: OnDivergence, live: bool
) -> dict[str, ClientFactory | None]:
    packs = ("compliance", "procurement")
    if on_divergence == "fail" or (driver.is_live and not live):
        return dict.fromkeys(packs, None)
    factories = driver.client_factories()
    return {p: factories.get(p) for p in packs}


async def replay(
    store: GoldenStore,
    *,
    strict: bool = False,
    repeats: int = 1,
    on_divergence: OnDivergence = "driver",
    live: bool = False,
    concurrency: int = 8,
    timeout_s: float = 120.0,
    label: str = "candidate",
    case_ids: Sequence[str] | None = None,
) -> tuple[ReplayResult, dict[str, Trajectory]]:
    """Replay every golden case ``repeats`` times; majority-vote the verdict per case."""
    if repeats < 1:
        raise ValueError("repeats must be >= 1")
    _, cases = golden_dataset(store)
    # Preflight: a missing or misconfigured checkout is a harness error (exit 2),
    # not 280 failing cases that would read as a regression (exit 1).
    agents_root()
    m = store.manifest
    driver = DriverSpec(m.driver)
    if live and not driver.is_live:
        raise AgentSpecError("--live only applies to goldens captured from a model:<id> driver")
    fallbacks = _fallback_factories(driver, on_divergence=on_divergence, live=live)
    grader = _grader(strict)
    ctx = RunContext(run_id="replay", seed=0, timeout_s=timeout_s)
    semaphore = asyncio.Semaphore(concurrency)
    versions: dict[str, str] = {}
    prompts: dict[str, str] = {}
    wanted = None if case_ids is None else set(case_ids)
    goldens = [g for g in store.cases if wanted is None or g.case_id in wanted]

    async def run_once(golden: GoldenCase, case: EvalCase) -> _Run:
        cassette = CassetteClient(golden.exchanges, fallback=fallbacks.get(golden.pack))
        try:
            agent = build_agent(golden.pack, lambda: cassette, model=m.model, label=m.model)
            versions[golden.pack] = agent.identity.version
            prompts[golden.pack] = agent.identity.prompt_version or ""
            async with semaphore:
                raw = await asyncio.wait_for(agent.run(case, ctx), timeout=timeout_s)
        except CassetteMissError as exc:
            return _Run(status="unreplayable", divergence=exc.divergence)
        except TimeoutError:
            return _Run(
                status="error",
                divergence=cassette.divergence,
                fallback_turns=cassette.fallback_turns,
                error=f"timed out after {timeout_s:g}s",
            )
        except Exception as exc:  # the PR broke the agent: a failure, not a gate crash
            return _Run(
                status="error",
                divergence=cassette.divergence,
                fallback_turns=cassette.fallback_turns,
                error=f"{type(exc).__name__}: {exc}",
            )
        trajectory = normalize_trajectory(raw, trajectory_id=f"replay:{golden.case_id}")
        return _Run(
            status="ok",
            trajectory=trajectory,
            grade=grader.grade_trajectory(case, trajectory),
            divergence=cassette.finish(),
            fallback_turns=cassette.fallback_turns,
        )

    async def run_case(golden: GoldenCase) -> tuple[ReplayOutcome, Trajectory | None]:
        case = cases[golden.case_id]
        runs = [await run_once(golden, case) for _ in range(repeats)]
        chosen, agreeing = _majority(runs)
        outcome = _outcome(
            golden,
            chosen.grade,
            chosen.trajectory,
            status=chosen.status,
            divergence=chosen.divergence,
            fallback_turns=chosen.fallback_turns,
            error=chosen.error,
        )
        digests = {behavior_digest(r.trajectory) if r.trajectory else r.status for r in runs}
        outcome = outcome.model_copy(
            update={
                "runs": repeats,
                "agreeing": agreeing,
                "flaky": agreeing < repeats or len(digests) > 1,
            }
        )
        return outcome, chosen.trajectory

    results = await asyncio.gather(*(run_case(g) for g in goldens))
    outcomes = tuple(sorted((o for o, _ in results), key=lambda o: o.case_id))
    trajectories = {o.case_id: t for o, t in results if t is not None}
    return (
        ReplayResult(
            kind="replay",
            label=label,
            golden=m.name,
            golden_fingerprint=m.fingerprint,
            suite=f"{m.suite}@{m.suite_version}",
            suite_fingerprint=m.suite_fingerprint,
            driver=m.driver,
            on_divergence=on_divergence,
            live=live,
            grader=GRADER_ID,
            strict=strict,
            repeats=repeats,
            agent_versions=dict(sorted(versions.items())),
            prompt_versions=dict(sorted(prompts.items())),
            git_sha=detect_git_sha(),
            created_at=datetime.now(UTC).replace(microsecond=0),
            outcomes=outcomes,
        ),
        trajectories,
    )


def _verdict_of(run: _Run) -> Verdict:
    if run.status != "ok" or run.grade is None:
        return Verdict.ERROR if run.status == "error" else Verdict.SKIP
    return run.grade.verdict


def _majority(runs: Sequence[_Run]) -> tuple[_Run, int]:
    """The representative run and how many runs agree with its verdict.

    Ties resolve to the *worse* verdict (fail before pass), so a coin-flip
    case cannot sneak a pass through the gate.
    """
    counts = Counter(_verdict_of(r) for r in runs)
    rank = {Verdict.ERROR: 0, Verdict.SKIP: 1, Verdict.FAIL: 2, Verdict.PASS: 3}
    verdict = max(counts, key=lambda v: (counts[v], -rank[v]))
    chosen = next(r for r in runs if _verdict_of(r) is verdict)
    return chosen, counts[verdict]


# ── persistence of replay results and trajectories ────────────────────────


def write_result(result: ReplayResult, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(result.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return path


def read_result(path: Path) -> ReplayResult:
    return ReplayResult.model_validate_json(path.read_bytes())


def write_trajectories(trajectories: dict[str, Trajectory], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(
        canonical_json(trajectories[k].model_dump(mode="json")) + "\n" for k in sorted(trajectories)
    )
    path.write_bytes(gzip.compress(body.encode(), compresslevel=6, mtime=0))
    return path


def read_trajectories(path: Path) -> dict[str, Trajectory]:
    if not path.is_file():
        return {}
    lines = gzip.decompress(path.read_bytes()).decode("utf-8").splitlines()
    out = {}
    for line in lines:
        if line:
            t = Trajectory.model_validate_json(line)
            out[t.case_id] = t
    return out
