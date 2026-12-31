"""The suites' own labels hold when checked on the host, without a sandbox."""

from __future__ import annotations

import copy
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from exec_sandbox.compare import compare_result_sets, encoded, values_equal
from exec_sandbox.fixtures import warehouses
from exec_sandbox.python_exec import PY_TASKS, PyTask, differential_cases
from exec_sandbox.sql import SQL_TASKS, SqlTask


def _rows(path: Path, sql: str) -> list[list[Any]]:
    con = sqlite3.connect(path)
    try:
        return [list(r) for r in con.execute(sql)]
    finally:
        con.close()


@pytest.mark.parametrize("task", SQL_TASKS, ids=lambda t: t.id)
def test_sql_alternatives_match_and_bugs_differ(task: SqlTask, data_dir: Path) -> None:
    ws = warehouses(4, 3)
    refs = [_rows(w.path, task.reference) for w in ws]
    assert any(refs), "the reference returns nothing on every variant"
    assert task.alternatives
    assert task.bugs
    for alt in task.alternatives:
        for w, ref in zip(ws, refs, strict=True):
            assert compare_result_sets(
                _rows(w.path, alt.code), ref, ordered=task.ordered, digits=task.digits
            ), (alt.note, w.variant)
    for bug in task.bugs:
        same = [
            bool(
                compare_result_sets(
                    _rows(w.path, bug.code), ref, ordered=task.ordered, digits=task.digits
                )
            )
            for w, ref in zip(ws, refs, strict=True)
        ]
        assert not all(same), f"bug {bug.label} is indistinguishable from the reference"


def _call(fn: Any, args: list[Any]) -> dict[str, Any]:
    try:
        return {"ok": encoded(fn(*copy.deepcopy(args)))}
    except Exception as exc:
        return {"error": type(exc).__name__}


def _same(a: dict[str, Any], b: dict[str, Any], strict: bool) -> bool:
    if "error" in a or "error" in b:
        return a.get("error") == b.get("error")
    return values_equal(a["ok"], b["ok"], strict_sequences=strict)


@pytest.mark.parametrize("task", PY_TASKS, ids=lambda t: t.id)
def test_python_alternatives_match_and_bugs_differ(task: PyTask) -> None:
    ref = task.reference_fn()
    cases = [*task.examples, *task.hidden, *differential_cases(task, 99, 60)]
    want = [_call(ref, list(a)) for a in cases]
    assert task.alternatives
    assert task.bugs
    for w in (*task.alternatives, *task.bugs):
        scope: dict[str, Any] = {}
        exec(compile(w.code, w.label, "exec"), scope)
        got = [_call(scope[task.entry], list(a)) for a in cases]
        same = [_same(g, x, task.strict_sequences) for g, x in zip(got, want, strict=True)]
        if w.expect == "pass":
            assert all(same), (w.note, cases[same.index(False)])
        else:
            assert not all(same), f"bug {w.label} is indistinguishable from the reference"


def test_differential_cases_are_seeded() -> None:
    t = PY_TASKS[0]
    assert differential_cases(t, 1, 10) == differential_cases(t, 1, 10)
    assert differential_cases(t, 1, 10) != differential_cases(t, 2, 10)


def test_prompts_show_examples_but_not_hidden_cases() -> None:
    for t in PY_TASKS:
        p = t.prompt()
        assert t.entry in p
        assert "Examples:" in p
        for args in t.hidden:
            call = f"{t.entry}({', '.join(repr(a) for a in args)})"
            assert call not in p
    for s in SQL_TASKS:
        assert "purchase_orders" in s.prompt()
        assert s.question in s.prompt()


def test_task_ids_are_unique() -> None:
    ids = [t.id for t in (*SQL_TASKS, *PY_TASKS)]
    assert len(ids) == len(set(ids))
