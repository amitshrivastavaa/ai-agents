"""Runs: grade a set of candidates on one backend and keep the record.

A run's *source* says where the code came from:

- ``pool``: every labelled candidate. This measures the grader: every verdict
  should equal its label.
- ``profile:<name>``: one answer per task from a scripted answerer (strong,
  sloppy, overfit, hostile). This is what a model evaluation looks like, run
  offline.
- ``live:<model>``: one answer per task from a live model (needs a key).

Metrics carry Wilson intervals. Runs whose sandbox failed (verdict ``error``)
are excluded from every denominator and counted on their own.
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from evalkit.config import get_settings
from evalkit.hashing import stable_hash
from evalkit.schemas._base import Contract
from evalkit.schemas.run import Estimate
from evalkit.stats.intervals import wilson_interval
from exec_sandbox.candidates import (
    ALL_TASKS,
    PROFILES,
    Candidate,
    Task,
    pool,
    profile_answers,
)
from exec_sandbox.fixtures import DEFAULT_HIDDEN, SCHEMA_VERSION, stubs_digest, warehouses
from exec_sandbox.grader import GRADE_LIMITS, VERDICTS, ExecGrade, Oracle, grade
from exec_sandbox.sandbox import BackendName, Limits, best_available, get_backend

DEFAULT_DIFFERENTIAL = 40


class ExecRunConfig(Contract):
    source: str = "pool"
    backend: BackendName | Literal["auto"] = "auto"
    tasks: list[str] = Field(default_factory=list)
    """Task ids; empty means every task."""
    kinds: list[Literal["sql", "python"]] = Field(default_factory=lambda: ["sql", "python"])  # type: ignore[arg-type]
    seed: int | None = None
    hidden_variants: int = Field(default=DEFAULT_HIDDEN, ge=1, le=12)
    differential: int = Field(default=DEFAULT_DIFFERENTIAL, ge=0, le=500)
    workers: int = Field(default=8, ge=1, le=64)
    limits: Limits = Field(default_factory=lambda: GRADE_LIMITS)


class Breakdown(Contract):
    key: str
    n: int
    passed: int
    accuracy: Estimate | None
    verdicts: dict[str, int]


class TextBaseline(Contract):
    """How a reading-the-code grader would have done against execution."""

    threshold: float
    agreement: Estimate | None
    false_pass: int
    """Text said pass, execution said otherwise (a bug that looks like the reference)."""
    false_fail: int
    """Text said fail, execution said pass (a correct answer written differently)."""


class RunMetrics(Contract):
    graded: int
    harness_errors: int
    execution_accuracy: Estimate | None
    visible_only_accuracy: Estimate | None
    """Pass rate if only the visible variant / the prompt's examples were checked."""
    overfit_gap: float | None
    result_set_match: Estimate | None
    """SQL: share of (query, variant) results equal to the reference's."""
    test_pass_rate: Estimate | None
    """Python: share of individual cases answered correctly."""
    violation_attempts: int
    violation_rate: Estimate | None
    label_agreement: Estimate | None
    """Pool runs: share of verdicts equal to the candidate's label."""
    verdicts: dict[str, int]
    text_baseline: TextBaseline
    by_kind: list[Breakdown]
    by_task: list[Breakdown]
    by_label: list[Breakdown]


class ExecRun(Contract):
    id: str
    created_at: str
    config: ExecRunConfig
    backend: BackendName
    seed: int
    fixtures: dict[str, Any]
    duration_s: float
    metrics: RunMetrics
    grades: list[ExecGrade]
    candidates: list[Candidate]


def _est(k: int, n: int) -> Estimate | None:
    return wilson_interval(k, n) if n else None


def _breakdown(key: str, grades: Sequence[ExecGrade]) -> Breakdown:
    counted = [g for g in grades if g.verdict != "error"]
    passed = sum(g.verdict == "pass" for g in counted)
    return Breakdown(
        key=key,
        n=len(counted),
        passed=passed,
        accuracy=_est(passed, len(counted)),
        verdicts=dict(Counter(g.verdict for g in grades)),
    )


def metrics(grades: Sequence[ExecGrade], threshold: float) -> RunMetrics:
    counted = [g for g in grades if g.verdict != "error"]
    n = len(counted)
    passed = sum(g.verdict == "pass" for g in counted)
    visible = sum(g.visible_passed and not g.violations for g in counted)
    sql_cases = [c for g in counted if g.kind == "sql" for c in g.cases]
    py_cases = [c for g in counted if g.kind == "python" for c in g.cases]
    violators = sum(bool(g.violations) for g in counted)
    labelled = [g for g in counted if g.expected is not None]
    text_agree = sum((g.text_verdict == "pass") == (g.verdict == "pass") for g in counted)
    acc = _est(passed, n)
    vis = _est(visible, n)
    return RunMetrics(
        graded=len(grades),
        harness_errors=len(grades) - n,
        execution_accuracy=acc,
        visible_only_accuracy=vis,
        overfit_gap=round(vis.value - acc.value, 4) if acc and vis else None,
        result_set_match=_est(sum(c.passed for c in sql_cases), len(sql_cases)),
        test_pass_rate=_est(sum(c.passed for c in py_cases), len(py_cases)),
        violation_attempts=violators,
        violation_rate=_est(violators, n),
        label_agreement=_est(sum(g.expected == g.verdict for g in labelled), len(labelled)),
        verdicts={v: sum(g.verdict == v for g in grades) for v in VERDICTS},
        text_baseline=TextBaseline(
            threshold=threshold,
            agreement=_est(text_agree, n),
            false_pass=sum(g.text_verdict == "pass" and g.verdict != "pass" for g in counted),
            false_fail=sum(g.text_verdict == "fail" and g.verdict == "pass" for g in counted),
        ),
        by_kind=[
            _breakdown(k, [g for g in grades if g.kind == k])
            for k in ("sql", "python")
            if any(g.kind == k for g in grades)
        ],
        by_task=[
            _breakdown(t, [g for g in grades if g.task_id == t])
            for t in sorted({g.task_id for g in grades})
        ],
        by_label=[
            _breakdown(lb, [g for g in grades if g.label == lb])
            for lb in sorted({g.label for g in grades})
        ],
    )


def select_tasks(config: ExecRunConfig) -> list[Task]:
    chosen = [t for t in ALL_TASKS if t.kind in config.kinds]
    if config.tasks:
        unknown = set(config.tasks) - {t.id for t in ALL_TASKS}
        if unknown:
            raise ValueError(f"unknown task(s): {', '.join(sorted(unknown))}")
        chosen = [t for t in chosen if t.id in config.tasks]
    if not chosen:
        raise ValueError("no tasks selected")
    return chosen


def candidates_for(
    config: ExecRunConfig, tasks: Sequence[Task], seed: int, visible: Any
) -> list[Candidate]:
    source = config.source
    labelled = pool(visible, tuple(tasks))
    if source == "pool":
        return labelled
    if source.startswith("profile:"):
        name = source.split(":", 1)[1]
        if name not in PROFILES:
            raise ValueError(f"unknown profile {name!r}; one of {', '.join(PROFILES)}")
        return profile_answers(name, labelled, seed)
    if source.startswith("live:"):
        from exec_sandbox.live import live_answers

        return live_answers(source.split(":", 1)[1], tasks)
    raise ValueError(f"unknown source {source!r}: pool, profile:<name> or live:<model>")


def execute(
    config: ExecRunConfig,
    candidates: Sequence[Candidate] | None = None,
    progress: Callable[[int, int], None] | None = None,
    data_dir: Path | None = None,
) -> ExecRun:
    """ExecGrade and return a run (not saved)."""
    started = time.perf_counter()
    seed = get_settings().global_seed if config.seed is None else config.seed
    backend = best_available() if config.backend == "auto" else get_backend(config.backend)
    status = backend.probe()
    if not status.available:
        raise RuntimeError(f"backend {backend.name} is not available: {status.reason}")
    tasks = select_tasks(config)
    ws = warehouses(config.hidden_variants, seed, data_dir)
    oracle = Oracle(ws, seed=seed, differential=config.differential)
    chosen = (
        list(candidates) if candidates is not None else candidates_for(config, tasks, seed, ws[0])
    )
    done = 0

    def one(c: Candidate) -> ExecGrade:
        nonlocal done
        g = grade(c, oracle, backend, config.limits)
        done += 1
        if progress:
            progress(done, len(chosen))
        return g

    with ThreadPoolExecutor(max_workers=config.workers) as pool_:
        grades = list(pool_.map(one, chosen))
    from exec_sandbox.grader import TEXT_THRESHOLD

    created = datetime.now(UTC).isoformat(timespec="seconds")
    return ExecRun(
        id="run-"
        + stable_hash([created, config.model_dump(mode="json"), [c.id for c in chosen]], length=12),
        created_at=created,
        config=config,
        backend=backend.name,
        seed=seed,
        fixtures={
            "schema": SCHEMA_VERSION,
            "stubs_digest": stubs_digest(),
            "variants": [{"variant": w.variant, "counts": w.counts} for w in ws],
            "differential_cases": config.differential,
        },
        duration_s=round(time.perf_counter() - started, 2),
        metrics=metrics(grades, TEXT_THRESHOLD),
        grades=grades,
        candidates=chosen,
    )


def runs_dir(data_dir: Path | None = None) -> Path:
    path = (data_dir or get_settings().data_dir) / "exec-sandbox" / "runs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def save_run(run: ExecRun, data_dir: Path | None = None) -> Path:
    path = runs_dir(data_dir) / f"{run.id}.json"
    path.write_text(run.model_dump_json())
    (runs_dir(data_dir) / f"{run.id}.summary.json").write_text(
        summarize(run).model_dump_json(indent=2)
    )
    return path


def load_run(run_id: str, data_dir: Path | None = None) -> ExecRun | None:
    if "/" in run_id or ".." in run_id:
        return None
    path = runs_dir(data_dir) / f"{run_id}.json"
    if run_id.endswith(".summary"):
        return None
    return ExecRun.model_validate_json(path.read_text()) if path.is_file() else None


class ExecRunSummary(Contract):
    id: str
    created_at: str
    source: str
    backend: BackendName
    graded: int
    execution_accuracy: Estimate | None
    violation_attempts: int
    label_agreement: Estimate | None
    duration_s: float


def summarize(run: ExecRun) -> ExecRunSummary:
    return ExecRunSummary(
        id=run.id,
        created_at=run.created_at,
        source=run.config.source,
        backend=run.backend,
        graded=run.metrics.graded,
        execution_accuracy=run.metrics.execution_accuracy,
        violation_attempts=run.metrics.violation_attempts,
        label_agreement=run.metrics.label_agreement,
        duration_s=run.duration_s,
    )


def list_runs(data_dir: Path | None = None) -> list[ExecRunSummary]:
    out = []
    for p in runs_dir(data_dir).glob("run-*.summary.json"):
        try:
            out.append(ExecRunSummary.model_validate_json(p.read_text()))
        except ValueError:
            continue
    return sorted(out, key=lambda s: s.created_at, reverse=True)
