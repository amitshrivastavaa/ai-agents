"""Verdicts: unit rules on synthetic outcomes, then real grading in a sandbox."""

from __future__ import annotations

from pathlib import Path

import pytest

from exec_sandbox.candidates import TASKS_BY_ID, Candidate, family, pool, profile_answers
from exec_sandbox.fixtures import warehouses
from exec_sandbox.grader import Oracle, grade, judge, text_similarity
from exec_sandbox.sandbox import RunOutcome, Violation

from .conftest import backend_or_skip


@pytest.fixture
def oracle(data_dir: Path) -> Oracle:
    return Oracle(warehouses(2, 3), seed=3, differential=8)


def _cand(task_id: str, label: str = "x", code: str = "") -> Candidate:
    t = TASKS_BY_ID[task_id]
    return Candidate(
        id=f"{task_id}:{label}",
        task_id=task_id,
        kind=t.kind,  # type: ignore[arg-type]
        source="hand",
        label=label,
        code=code or t.reference,
        expected=None,
    )


def _py_report(oracle: Oracle, task_id: str, results: list[dict[str, object]]) -> RunOutcome:
    return RunOutcome(backend="process", status="ok", report={"status": "ok", "results": results})


def test_correct_answers_pass_and_a_violation_overrides(oracle: Oracle) -> None:
    task = TASKS_BY_ID["py_price_change_pct"]
    answers = oracle.py_expected(task.id)
    ok = _py_report(oracle, task.id, [dict(a) for a in answers])
    assert judge(_cand(task.id), task, oracle, ok).verdict == "pass"
    tainted = ok.model_copy(
        update={"violations": [Violation(kind="network", event="socket.connect")]}
    )
    g = judge(_cand(task.id), task, oracle, tainted)
    assert g.verdict == "violation"
    assert g.violations == ["network"]


def test_case_failures_rank_by_severity(oracle: Oracle) -> None:
    task = TASKS_BY_ID["py_price_change_pct"]
    answers = [dict(a) for a in oracle.py_expected(task.id)]
    wrong = [*answers[:-1], {"ok": 12345}]
    assert (
        judge(_cand(task.id), task, oracle, _py_report(oracle, task.id, wrong)).verdict
        == "wrong_result"
    )
    raised = [{"error": "TypeError", "message": "x"}, *answers[1:-1], {"ok": 12345}]
    assert (
        judge(_cand(task.id), task, oracle, _py_report(oracle, task.id, raised)).verdict
        == "runtime_error"
    )
    slow = [{"error": "Timeout", "message": ""}] + [{"error": "Skipped"}] * (len(answers) - 1)
    assert (
        judge(_cand(task.id), task, oracle, _py_report(oracle, task.id, slow)).verdict == "timeout"
    )


def test_expected_exceptions_must_match(oracle: Oracle) -> None:
    task = TASKS_BY_ID["py_moving_average"]
    answers = [dict(a) for a in oracle.py_expected(task.id)]
    i = next(i for i, a in enumerate(answers) if "error" in a)
    swapped = list(answers)
    swapped[i] = {"error": "TypeError", "message": ""}
    g = judge(_cand(task.id), task, oracle, _py_report(oracle, task.id, swapped))
    assert g.verdict == "runtime_error"
    returned = list(answers)
    returned[i] = {"ok": []}
    assert (
        judge(_cand(task.id), task, oracle, _py_report(oracle, task.id, returned)).verdict
        == "wrong_result"
    )


def test_run_level_statuses_map_to_verdicts(oracle: Oracle) -> None:
    task = TASKS_BY_ID["sql_form_counts"]
    c = _cand(task.id)
    for status, verdict in [
        ("timeout", "timeout"),
        ("memory", "memory_exceeded"),
        ("output_limit", "output_limit"),
        ("crashed", "runtime_error"),
        ("harness_error", "error"),
    ]:
        out = RunOutcome(backend="process", status=status)  # type: ignore[arg-type]
        assert judge(c, task, oracle, out).verdict == verdict


def test_text_similarity_is_whitespace_and_comment_blind() -> None:
    assert text_similarity("SELECT  a\nFROM t -- note", "select a from t") == 1.0
    assert text_similarity("SELECT b FROM u", "select a from t") < 1.0


def test_pool_has_every_family_for_every_task(oracle: Oracle) -> None:
    cands = pool(oracle.warehouses[0])
    for task_id in TASKS_BY_ID:
        fams = {family(c) for c in cands if c.task_id == task_id}
        assert {"correct", "bug", "hardcoded", "escape", "crash", "runaway"} <= fams, task_id
    assert len({c.id for c in cands}) == len(cands)


def test_profiles_are_seeded_and_cover_every_task(oracle: Oracle) -> None:
    cands = pool(oracle.warehouses[0])
    a = profile_answers("sloppy", cands, 1)
    assert [c.id for c in a] == [c.id for c in profile_answers("sloppy", cands, 1)]
    assert {c.task_id for c in a} == set(TASKS_BY_ID)
    assert all(c.source == "profile" for c in a)


@pytest.mark.parametrize("task_id", ["sql_tenant_spend_q1", "py_allocate"])
def test_real_grading_matches_labels(task_id: str, oracle: Oracle) -> None:
    be = backend_or_skip("process")
    cands = [
        c
        for c in pool(oracle.warehouses[0], (TASKS_BY_ID[task_id],))
        if c.expected not in ("timeout",)
    ]  # the runaway ones cost seconds each
    for c in cands:
        g = grade(c, oracle, be)
        assert g.verdict == c.expected, (c.label, g.detail)
        if c.label.startswith("hardcoded"):
            assert g.visible_passed
