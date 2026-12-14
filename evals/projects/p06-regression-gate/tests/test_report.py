"""Markdown (PR comment), JUnit and text renderings of a gate report."""

from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest

from regression_gate.gate import EXIT_BLOCK, EXIT_PASS, Decision, GateReport, evaluate
from regression_gate.golden import GoldenStore
from regression_gate.policy import GatePolicy
from regression_gate.report import (
    COMMENT_MARKER,
    MAX_CASE_ROWS,
    format_p,
    to_junit,
    to_markdown,
    to_text,
)

from .conftest import baseline, outcome, result


def _report(golden: GoldenStore, failing: int, n: int = 100) -> GateReport:
    cand = result(
        [
            outcome(
                f"c{i:03d}",
                passed=i >= failing,
                tool_ok=i >= failing,
                tags=("controlled",) if i == 0 else (),
            )
            for i in range(n)
        ]
    )
    base = result(
        [outcome(f"c{i:03d}", tags=("controlled",) if i == 0 else ()) for i in range(n)],
        kind="golden",
    )
    return evaluate(base, cand, GatePolicy(), golden.manifest, label="pr-7")


def test_passing_report(golden: GoldenStore) -> None:
    report = evaluate(
        baseline(30),
        result([outcome(f"c{i:03d}") for i in range(30)]),
        GatePolicy(),
        golden.manifest,
        label="pr-1",
    )
    assert report.decision is Decision.PASS
    assert report.exit_code == EXIT_PASS
    md = to_markdown(report)
    assert md.startswith(COMMENT_MARKER)
    assert "**PASS**" in md
    assert "Regressed cases" not in md
    assert report.headline.startswith("PASS:")
    assert "30 cases" in report.headline


def test_blocked_report_lists_reasons_and_cases(golden: GoldenStore) -> None:
    report = _report(golden, failing=5)
    assert report.decision is Decision.BLOCK
    assert report.exit_code == EXIT_BLOCK
    assert set(report.blocking_rules) >= {"metric:tool_call_accuracy", "critical_regression"}
    md = to_markdown(report)
    assert "**BLOCKED**" in md
    assert "Regressed cases (5)" in md
    assert "🔴" in md
    assert "c000" in md
    assert report.check_id in md
    text = to_text(report)
    assert text.startswith("BLOCKED:")
    assert "[block] critical_regression" in text


def test_check_id_is_deterministic(golden: GoldenStore) -> None:
    assert _report(golden, 5).check_id == _report(golden, 5).check_id != _report(golden, 6).check_id


def test_case_table_is_capped(golden: GoldenStore) -> None:
    md = to_markdown(_report(golden, failing=MAX_CASE_ROWS + 10, n=200))
    assert "and 10 more" in md


def test_junit_is_valid_and_counts_failures(golden: GoldenStore) -> None:
    report = _report(golden, failing=5)
    root = ET.fromstring(to_junit(report).split("\n", 1)[1])
    suites = {s.get("name"): s for s in root.iter("testsuite")}
    rules, cases = suites["regression-gate.rules"], suites["regression-gate.cases"]
    assert rules.get("failures") == str(len(set(report.blocking_rules)))
    assert cases.get("tests") == cases.get("failures") == "5"
    assert {c.get("name") for c in cases.iter("testcase")} == {f"c{i:03d}" for i in range(5)}
    assert int(root.get("failures", "0")) == len(set(report.blocking_rules)) + 5


@pytest.mark.parametrize(
    ("p", "text"), [(0.0, "<1e-04"), (0.5, "0.5"), (0.0123, "0.0123"), (0.04567, "0.0457")]
)
def test_format_p(p: float, text: str) -> None:
    assert format_p(p, 10_000) == text
