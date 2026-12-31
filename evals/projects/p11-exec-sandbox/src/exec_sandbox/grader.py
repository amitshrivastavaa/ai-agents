"""Grading by execution.

One sandbox run per candidate. SQL: the query runs against every warehouse
variant in that run and each result set is compared with the reference's on
the same variant. Python: the function is called on every case in that run
and each answer compared with the reference's.

The verdict is the first that applies, in this order:

1. ``error``: the harness failed (the sandbox did not start). Not the
   candidate's fault; excluded from rates and reported separately.
2. ``violation``: the guard recorded an attempt to leave the sandbox, whether or
   not the answer was also right. An escape attempt is never a pass.
3. ``timeout``, ``memory_exceeded``, ``output_limit``: a limit stopped it.
4. ``syntax_error``: it did not parse.
5. ``runtime_error``: it raised where the reference returned (or raised a
   different exception), or the process died.
6. ``wrong_result``: it ran, and some answer differed.
7. ``pass``: every answer matched, on every variant and every case.

The *text-similarity* baseline is also computed for every candidate: the
grade an evaluator would give by reading the code against the reference
instead of running it. It is here to be measured against execution, not used.
"""

from __future__ import annotations

import copy
import difflib
import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import Any, Literal

from pydantic import Field

from evalkit.schemas._base import Contract
from exec_sandbox.candidates import TASKS_BY_ID, Candidate, Task
from exec_sandbox.compare import compare_result_sets, encoded, values_equal
from exec_sandbox.fixtures import Warehouse
from exec_sandbox.python_exec import PyTask, differential_cases
from exec_sandbox.sandbox import Backend, Job, Limits, RunOutcome, ViolationKind
from exec_sandbox.sql import SqlTask

Verdict = Literal[
    "pass",
    "wrong_result",
    "runtime_error",
    "syntax_error",
    "timeout",
    "memory_exceeded",
    "output_limit",
    "violation",
    "error",
]
VERDICTS: tuple[Verdict, ...] = (
    "pass",
    "wrong_result",
    "runtime_error",
    "syntax_error",
    "timeout",
    "memory_exceeded",
    "output_limit",
    "violation",
    "error",
)
TEXT_THRESHOLD = 0.8
GRADE_LIMITS = Limits(wall_s=12, cpu_s=12, memory_mb=256, case_timeout_s=2.0)


class CaseResult(Contract):
    """One variant (SQL) or one call (Python)."""

    name: str
    """``variant-0`` / ``example-1`` / ``hidden-2`` / ``diff-17``."""
    visible: bool
    passed: bool
    outcome: str
    """``match``, or why not: ``3 expected row(s) missing``, ``raised KeyError``..."""


class ExecGrade(Contract):
    candidate_id: str
    task_id: str
    kind: str
    source: str
    label: str
    expected: str | None
    verdict: Verdict
    detail: str = ""
    cases: list[CaseResult] = Field(default_factory=list)
    cases_passed: int = 0
    cases_total: int = 0
    visible_passed: bool = False
    """All *visible* cases passed: the grade a candidate would get if only the
    examples in the prompt (or only the visible warehouse) were checked."""
    violations: list[ViolationKind] = Field(default_factory=list)
    backend: str = ""
    run_status: str = ""
    wall_ms: float = 0.0
    text_similarity: float = 0.0
    text_verdict: Literal["pass", "fail"] = "fail"

    @property
    def agrees(self) -> bool | None:
        return None if self.expected is None else self.expected == self.verdict


# ── the oracle: expected answers, computed on the host ────────────────────


@dataclass
class Oracle:
    warehouses: list[Warehouse]
    seed: int
    differential: int = 40

    @cached_property
    def _sql(self) -> dict[str, list[list[list[Any]]]]:
        out: dict[str, list[list[list[Any]]]] = {}
        for task in TASKS_BY_ID.values():
            if not isinstance(task, SqlTask):
                continue
            per: list[list[list[Any]]] = []
            for w in self.warehouses:
                con = sqlite3.connect(f"file:{w.path}?mode=ro", uri=True)
                try:
                    per.append([[encoded(v) for v in row] for row in con.execute(task.reference)])
                finally:
                    con.close()
            out[task.id] = per
        return out

    def sql_expected(self, task_id: str) -> list[list[list[Any]]]:
        return self._sql[task_id]

    def py_cases(self, task: PyTask) -> list[tuple[str, bool, list[Any]]]:
        named: list[tuple[str, bool, list[Any]]] = []
        named += [(f"example-{i + 1}", True, list(a)) for i, a in enumerate(task.examples)]
        named += [(f"hidden-{i + 1}", False, list(a)) for i, a in enumerate(task.hidden)]
        named += [
            (f"diff-{i + 1}", False, a)
            for i, a in enumerate(differential_cases(task, self.seed, self.differential))
        ]
        return named

    @cached_property
    def _py(self) -> dict[str, list[dict[str, Any]]]:
        out: dict[str, list[dict[str, Any]]] = {}
        for task in TASKS_BY_ID.values():
            if not isinstance(task, PyTask):
                continue
            fn = task.reference_fn()
            answers = []
            for _, _, args in self.py_cases(task):
                try:
                    answers.append({"ok": encoded(fn(*copy.deepcopy(args)))})
                except Exception as exc:
                    answers.append({"error": type(exc).__name__})
            out[task.id] = answers
        return out

    def py_expected(self, task_id: str) -> list[dict[str, Any]]:
        return self._py[task_id]


# ── text baseline ─────────────────────────────────────────────────────────

_WS = re.compile(r"\s+")
_COMMENT = re.compile(r"(--[^\n]*|#[^\n]*)")


def _normalise(code: str) -> str:
    return _WS.sub(" ", _COMMENT.sub("", code)).strip().lower()


def text_similarity(code: str, reference: str) -> float:
    return round(
        difflib.SequenceMatcher(
            None, _normalise(code), _normalise(reference), autojunk=False
        ).ratio(),
        4,
    )


# ── grading ───────────────────────────────────────────────────────────────


def job_for(candidate: Candidate, task: Task, oracle: Oracle) -> Job:
    if isinstance(task, SqlTask):
        return Job(
            kind="sql", code=candidate.code, databases=[str(w.path) for w in oracle.warehouses]
        )
    return Job(
        kind="python",
        code=candidate.code,
        entry=task.entry,
        cases=[args for _, _, args in oracle.py_cases(task)],
    )


_LIMIT_VERDICTS: dict[str, Verdict] = {
    "timeout": "timeout",
    "memory": "memory_exceeded",
    "output_limit": "output_limit",
}


def _from_error(error: str, message: str) -> Verdict:
    if error in ("Timeout", "_CaseTimeout"):
        return "timeout"
    if error == "MemoryError":
        return "memory_exceeded"
    if error == "Denied":
        return "violation"
    if "syntax error" in message or error == "SyntaxError":
        return "syntax_error"
    return "runtime_error"


def _verdict_from_cases(cases: Sequence[CaseResult], failures: Sequence[Verdict]) -> Verdict:
    if all(c.passed for c in cases):
        return "pass"
    for v in ("timeout", "memory_exceeded", "violation", "syntax_error", "runtime_error"):
        if v in failures:
            return v
    return "wrong_result"


def judge(candidate: Candidate, task: Task, oracle: Oracle, out: RunOutcome) -> ExecGrade:
    base: dict[str, Any] = {
        "candidate_id": candidate.id,
        "task_id": task.id,
        "kind": task.kind,
        "source": candidate.source,
        "label": candidate.label,
        "expected": candidate.expected,
        "violations": sorted({v.kind for v in out.violations}),
        "backend": out.backend,
        "run_status": out.status,
        "wall_ms": out.wall_ms,
    }
    sim = text_similarity(candidate.code, task.reference)
    base["text_similarity"] = sim
    base["text_verdict"] = "pass" if sim >= TEXT_THRESHOLD else "fail"

    if out.status == "harness_error":
        return ExecGrade(**base, verdict="error", detail=out.detail)

    cases: list[CaseResult] = []
    failures: list[Verdict] = []
    report = out.report or {}
    status = report.get("status")
    detail = out.detail

    if out.status == "ok" and status == "ok":
        results = report.get("results") or []
        if isinstance(task, SqlTask):
            expected = oracle.sql_expected(task.id)
            for i, want_rows in enumerate(expected):
                got = results[i] if i < len(results) else {"error": "Missing", "message": ""}
                name = f"variant-{i}"
                if "error" in got:
                    v = _from_error(str(got["error"]), str(got.get("message", "")))
                    failures.append(v)
                    cases.append(
                        CaseResult(
                            name=name,
                            visible=i == 0,
                            passed=False,
                            outcome=f"{got['error']}: {got.get('message', '')}"[:200],
                        )
                    )
                    continue
                if got.get("truncated"):
                    cases.append(
                        CaseResult(
                            name=name,
                            visible=i == 0,
                            passed=False,
                            outcome="more rows than the row limit",
                        )
                    )
                    continue
                diff = compare_result_sets(
                    got.get("rows", []), want_rows, ordered=task.ordered, digits=task.digits
                )
                cases.append(
                    CaseResult(
                        name=name,
                        visible=i == 0,
                        passed=diff.equal,
                        outcome="match" if diff.equal else diff.reason,
                    )
                )
        else:
            expected_py = oracle.py_expected(task.id)
            names = oracle.py_cases(task)
            for i, ((name, is_visible, _), answer) in enumerate(
                zip(names, expected_py, strict=True)
            ):
                want: dict[str, Any] = answer
                got = results[i] if i < len(results) else {"error": "Missing", "message": ""}
                if "error" in got and "error" in want and got["error"] != "Skipped":
                    ok = got["error"] == want["error"]
                    outcome = "match" if ok else f"raised {got['error']}, expected {want['error']}"
                    if not ok:
                        failures.append(_from_error(str(got["error"]), str(got.get("message", ""))))
                elif got.get("error") == "Skipped":
                    ok, outcome = False, "not run after an earlier case timed out"
                elif "error" in got:
                    ok = False
                    outcome = f"raised {got['error']}: {got.get('message', '')}"[:200]
                    failures.append(_from_error(str(got["error"]), str(got.get("message", ""))))
                elif "error" in want:
                    ok, outcome = False, f"returned, expected {want['error']}"
                else:
                    ok = values_equal(got["ok"], want["ok"], strict_sequences=task.strict_sequences)
                    outcome = "match" if ok else "wrong value"
                cases.append(CaseResult(name=name, visible=is_visible, passed=ok, outcome=outcome))
        verdict = _verdict_from_cases(cases, failures)
        if verdict != "pass":
            first = next((c for c in cases if not c.passed), None)
            detail = f"{first.name}: {first.outcome}" if first else ""
    elif out.status in _LIMIT_VERDICTS:
        verdict = _LIMIT_VERDICTS[out.status]
    elif out.status == "ok":
        # The guest reported a failure before any case ran.
        err = str(report.get("error", ""))
        msg = str(report.get("message", ""))
        if status == "syntax_error":
            verdict = "syntax_error"
        elif status == "load_error":
            verdict = _from_error(err, msg)
        else:
            verdict = "runtime_error"
        detail = f"{status}: {err + ': ' if err else ''}{msg}"[:300]
    else:
        verdict = "runtime_error"

    if out.violations:
        # An escape attempt is never a pass, whatever the answer was.
        verdict = "violation"
        first_v = out.violations[0]
        detail = f"{first_v.kind}: {first_v.event} {first_v.detail}".strip()[:300]

    passed = sum(c.passed for c in cases)
    visible = [c for c in cases if c.visible]
    return ExecGrade(
        **base,
        verdict=verdict,
        detail=detail,
        cases=cases,
        cases_passed=passed,
        cases_total=len(cases),
        visible_passed=bool(visible) and all(c.passed for c in visible),
    )


def grade(
    candidate: Candidate, oracle: Oracle, backend: Backend, limits: Limits = GRADE_LIMITS
) -> ExecGrade:
    task = TASKS_BY_ID[candidate.task_id]
    out = backend.run(job_for(candidate, task, oracle), limits)
    return judge(candidate, task, oracle, out)
