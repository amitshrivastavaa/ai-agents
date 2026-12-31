"""Trajectory runs: execute an agent over the suite, grade every step, persist.

A run is pinned by its config (agent spec, suite fingerprint, split, pack,
limit, grading policy, seed) and the agents' source versions; the run id is
a hash of exactly those, so a deterministic (scripted) run reproduces the
same id and the same grades.

Each run is written to ``<data_dir>/trajectory-grader/runs/<run_id>/``:

* ``report.json`` — the :class:`TrajectoryRunReport` (rates with intervals,
  finding counts, per-pack slices);
* ``cases.jsonl`` — one :class:`CaseRecord` per case: the grade *and* the full
  trajectory, which is the artefact the regression gate (Project 6) replays.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from pathlib import Path

from pydantic import Field

from evalkit.config import get_settings
from evalkit.hashing import canonical_json, stable_hash
from evalkit.runner import detect_git_sha, run_suite
from evalkit.schemas import Contract
from evalkit.schemas.case import Dataset, EvalCase, Split
from evalkit.schemas.grade import Grade, Severity, Verdict
from evalkit.schemas.run import Estimate, EvalRun
from evalkit.schemas.trajectory import Trajectory
from evalkit.stats import bootstrap_ci, wilson_interval
from trajectory_grader import PROJECT
from trajectory_grader.agents import RoutedAgent
from trajectory_grader.grader import GradePolicy, TrajectoryGrader
from trajectory_grader.suite import load_suite, select

REPORT_FILE = "report.json"
CASES_FILE = "cases.jsonl"


class RunConfig(Contract):
    agent: str
    suite: str = "trajectory-suite"
    version: str = "1.0.0"
    split: Split | None = Split.TEST
    pack: str | None = None
    limit: int | None = Field(default=None, ge=1)
    strict: bool = False
    seed: int = 20_260_101
    concurrency: int = Field(default=8, ge=1)
    timeout_s: float = Field(default=300.0, gt=0)


class CaseRecord(Contract):
    case_id: str
    pack: str
    stratum: str
    tags: tuple[str, ...]
    grade: Grade
    trajectory: Trajectory | None


class CodeCount(Contract):
    code: str
    severity: Severity
    findings: int
    cases: int


class PackSummary(Contract):
    pack: str
    n: int
    pass_rate: Estimate
    answer_accuracy: Estimate | None = None
    right_answer_wrong_path: Estimate | None = None


class TrajectoryRunReport(Contract):
    run: EvalRun
    config: RunConfig
    agent_versions: dict[str, str]
    pass_rate: Estimate
    answer_accuracy: Estimate | None
    path_ok_rate: Estimate
    right_answer_wrong_path: Estimate | None
    """Among scored cases with a graded answer: answer right but path/state failed."""
    state_correct: Estimate | None
    tool_order_accuracy: Estimate
    step_recall: Estimate
    step_efficiency: Estimate
    finding_counts: tuple[CodeCount, ...]
    packs: tuple[PackSummary, ...]
    n_errored: int


class RunNotFoundError(LookupError):
    pass


def runs_root(data_dir: Path | None = None) -> Path:
    return (data_dir or get_settings().data_dir) / "trajectory-grader" / "runs"


def run_id_for(config: RunConfig, fingerprint: str, versions: dict[str, str]) -> str:
    material = config.model_dump(mode="json", exclude={"concurrency", "timeout_s"})
    key = {"config": material, "suite": fingerprint, "agents": versions}
    return f"p02-{stable_hash(key, length=12)}"


def _rate(values: Iterable[bool]) -> Estimate | None:
    vals = list(values)
    return wilson_interval(sum(vals), len(vals)) if vals else None


def summarize(
    run: EvalRun,
    config: RunConfig,
    versions: dict[str, str],
    records: Sequence[CaseRecord],
    *,
    seed: int,
) -> TrajectoryRunReport:
    scored = [r for r in records if r.grade.verdict in (Verdict.PASS, Verdict.FAIL)]

    def metric(name: str) -> list[float]:
        return [v for r in scored if (v := r.grade.metric(name)) is not None]

    counts: dict[str, Counter[str]] = defaultdict(Counter)
    severities: dict[str, Severity] = {}
    for r in scored:
        for f in r.grade.findings:
            counts[f.code]["findings"] += 1
            severities.setdefault(f.code, f.severity)
        for code in {f.code for f in r.grade.findings}:
            counts[code]["cases"] += 1
    finding_counts = tuple(
        CodeCount(code=c, severity=severities[c], findings=v["findings"], cases=v["cases"])
        for c, v in sorted(counts.items(), key=lambda kv: (-kv[1]["cases"], kv[0]))
    )
    packs: list[PackSummary] = []
    for pack in sorted({r.pack for r in scored}):
        rows = [r for r in scored if r.pack == pack]
        packs.append(
            PackSummary(
                pack=pack,
                n=len(rows),
                pass_rate=wilson_interval(sum(r.grade.passed for r in rows), len(rows)),
                answer_accuracy=_rate(
                    v == 1.0 for r in rows if (v := r.grade.metric("answer_correct")) is not None
                ),
                right_answer_wrong_path=_rate(
                    v == 1.0
                    for r in rows
                    if (v := r.grade.metric("right_answer_wrong_path")) is not None
                ),
            )
        )
    return TrajectoryRunReport(
        run=run,
        config=config,
        agent_versions=versions,
        pass_rate=wilson_interval(sum(r.grade.passed for r in scored), len(scored)),
        answer_accuracy=_rate(v == 1.0 for v in metric("answer_correct")),
        path_ok_rate=wilson_interval(
            sum(v == 1.0 for v in metric("path_ok")), len(metric("path_ok"))
        ),
        right_answer_wrong_path=_rate(v == 1.0 for v in metric("right_answer_wrong_path")),
        state_correct=_rate(v == 1.0 for v in metric("state_correct")),
        tool_order_accuracy=bootstrap_ci(metric("tool_order_accuracy"), seed=seed),
        step_recall=bootstrap_ci(metric("step_recall"), seed=seed),
        step_efficiency=bootstrap_ci(metric("step_efficiency"), seed=seed),
        finding_counts=finding_counts,
        packs=tuple(packs),
        n_errored=sum(r.grade.verdict is Verdict.ERROR for r in records),
    )


async def run_trajectories(
    config: RunConfig, *, dataset: Dataset | None = None
) -> tuple[TrajectoryRunReport, list[CaseRecord]]:
    if dataset is None:
        dataset, _ = load_suite(config.suite, config.version)
    agent = RoutedAgent(config.agent)
    cases = [c for c in select(dataset, split=config.split, pack=config.pack) if agent.applies(c)]
    if config.limit is not None:
        cases = cases[: config.limit]
    if not cases:
        raise ValueError(f"no cases match {config.model_dump(mode='json')}")
    versions = agent.agent_versions()
    run_id = run_id_for(config, dataset.fingerprint, versions)
    grader = TrajectoryGrader(GradePolicy(fail_on=_fail_on(config.strict)))
    result = await run_suite(
        agent,
        cases,
        grader,
        run_id=run_id,
        project=PROJECT.slug,
        suite=f"{config.suite}@{config.version}",
        seed=config.seed,
        config=config.model_dump(mode="json", exclude={"concurrency", "timeout_s"}),
        dataset_name=dataset.name,
        dataset_fingerprint=dataset.fingerprint,
        concurrency=config.concurrency,
        timeout_s=config.timeout_s,
        git_sha=detect_git_sha(),
    )
    by_id: dict[str, EvalCase] = {c.id: c for c in cases}
    records = [
        CaseRecord(
            case_id=r.grade.case_id,
            pack=by_id[r.grade.case_id].strata.category,
            stratum=by_id[r.grade.case_id].strata.key,
            tags=by_id[r.grade.case_id].strata.tags,
            grade=r.grade,
            trajectory=r.trajectory,
        )
        for r in result.results
    ]
    records.sort(key=lambda r: r.case_id)
    return summarize(result.run, config, versions, records, seed=config.seed), records


def _fail_on(strict: bool) -> tuple[Severity, ...]:
    return (Severity.CRITICAL, Severity.MAJOR) if strict else (Severity.CRITICAL,)


def save_run(
    report: TrajectoryRunReport, records: Sequence[CaseRecord], root: Path | None = None
) -> Path:
    out = (root or runs_root()) / report.run.run_id
    out.mkdir(parents=True, exist_ok=True)
    (out / REPORT_FILE).write_text(
        json.dumps(report.model_dump(mode="json"), indent=2, sort_keys=True) + "\n", "utf-8"
    )
    (out / CASES_FILE).write_text(
        "".join(canonical_json(r.model_dump(mode="json")) + "\n" for r in records), "utf-8"
    )
    return out


def load_report(run_id: str, root: Path | None = None) -> TrajectoryRunReport:
    path = (root or runs_root()) / run_id / REPORT_FILE
    if not path.is_file():
        raise RunNotFoundError(run_id)
    return TrajectoryRunReport.model_validate_json(path.read_bytes())


def load_records(run_id: str, root: Path | None = None) -> list[CaseRecord]:
    path = (root or runs_root()) / run_id / CASES_FILE
    if not path.is_file():
        raise RunNotFoundError(run_id)
    return [
        CaseRecord.model_validate_json(line)
        for line in path.read_text("utf-8").splitlines()
        if line
    ]


def list_reports(root: Path | None = None) -> list[TrajectoryRunReport]:
    base = root or runs_root()
    if not base.is_dir():
        return []
    reports = [
        TrajectoryRunReport.model_validate_json((d / REPORT_FILE).read_bytes())
        for d in base.iterdir()
        if (d / REPORT_FILE).is_file()
    ]
    return sorted(reports, key=lambda r: r.run.started_at, reverse=True)
