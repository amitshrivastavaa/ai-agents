"""Paired comparison statistics and the gate's decision rules (synthetic outcomes)."""

from __future__ import annotations

from math import comb
from pathlib import Path

import pytest

from regression_gate.compare import ComparisonError, compare, mcnemar_one_sided, tool_calls_ok
from regression_gate.gate import Decision, decide
from regression_gate.policy import PACKAGED_POLICY, GatePolicy, MetricRule, load_policy

from .conftest import baseline, outcome, result


def candidate_with(n: int, *, failing: int, critical: int = 0, **kw: object) -> list:
    rows = []
    for i in range(n):
        tags = ("controlled",) if i < critical else ()
        rows.append(
            outcome(f"c{i:03d}", passed=i >= failing, tool_ok=i >= failing, tags=tags, **kw)
        )  # type: ignore[arg-type]
    return rows


def gate(base, cand, policy: GatePolicy | None = None):  # type: ignore[no-untyped-def]
    policy = policy or GatePolicy()
    comparison = compare(base, result(cand), policy)
    decision, reasons = decide(comparison, policy)
    return comparison, decision, {r.rule: r for r in reasons}


# ── statistics ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("b", "c"), [(0, 0), (0, 5), (3, 0), (4, 2), (10, 10)])
def test_mcnemar_one_sided_matches_binomial_tail(b: int, c: int) -> None:
    n = b + c
    expected = 1.0 if b == 0 else sum(comb(n, i) for i in range(b, n + 1)) / 2**n
    assert mcnemar_one_sided(b, c) == pytest.approx(expected)


def test_identical_runs_have_zero_delta() -> None:
    comparison, decision, reasons = gate(baseline(50), candidate_with(50, failing=0))
    assert decision is Decision.PASS
    assert not reasons
    m = comparison.metric("tool_call_accuracy")
    assert m is not None
    assert m.delta == 0
    assert m.p_regression == 1.0
    assert comparison.n_paired == 50
    assert not comparison.changes


# ── the 2 pp threshold ────────────────────────────────────────────────────


def test_drop_of_exactly_the_limit_passes_and_one_more_case_blocks() -> None:
    # 100 cases: 2 regressions = exactly 2.0 pp (allowed), 3 = 3.0 pp (blocked).
    _, ok, reasons = gate(baseline(100), candidate_with(100, failing=2))
    assert ok is Decision.PASS
    assert reasons["regressions"].level == "warn"
    _, blocked, reasons = gate(baseline(100), candidate_with(100, failing=3))
    assert blocked is Decision.BLOCK
    assert reasons["metric:tool_call_accuracy"].level == "block"
    assert "3 regressed" in reasons["metric:tool_call_accuracy"].message


def test_improvements_never_block() -> None:
    base = result([outcome(f"c{i:03d}", passed=i >= 10, tool_ok=i >= 10) for i in range(50)])
    comparison, decision, _ = gate(base, candidate_with(50, failing=0))
    assert decision is Decision.PASS
    m = comparison.metric("pass_rate")
    assert m is not None
    assert m.improvements == 10
    assert m.delta == pytest.approx(0.2)
    assert {c.kind for c in comparison.changes} == {"improved"}


def test_require_significance_demotes_a_noisy_drop_to_a_warning() -> None:
    policy = GatePolicy(require_significance=True, min_paired=1)
    # 3 regressions and 2 improvements out of 20: a 5 pp drop, but p ≈ 0.5.
    base = result(
        [outcome(f"c{i:03d}", passed=i not in (3, 4), tool_ok=i not in (3, 4)) for i in range(20)]
    )
    cand = [
        outcome(f"c{i:03d}", passed=i not in (0, 1, 2), tool_ok=i not in (0, 1, 2))
        for i in range(20)
    ]
    _, decision, reasons = gate(base, cand, policy)
    assert decision is Decision.PASS
    assert reasons["metric:tool_call_accuracy"].level == "warn"
    assert "not significant" in reasons["metric:tool_call_accuracy"].message


def test_warn_rules_do_not_block() -> None:
    policy = GatePolicy(
        rules=(MetricRule(metric="tool_call_accuracy", max_drop=0.5, action="warn"),)
    )
    _, decision, reasons = gate(baseline(30), candidate_with(30, failing=30), policy)
    assert decision is Decision.PASS
    assert reasons["metric:tool_call_accuracy"].level == "warn"


# ── other rules ───────────────────────────────────────────────────────────


def test_a_single_critical_regression_blocks() -> None:
    base = result(
        [outcome(f"c{i:03d}", tags=("controlled",) if i == 0 else ()) for i in range(100)]
    )
    _, decision, reasons = gate(base, candidate_with(100, failing=1, critical=1))
    assert decision is Decision.BLOCK
    assert {r for r, v in reasons.items() if v.level == "block"} == {"critical_regression"}
    _, decision, _ = gate(
        base,
        candidate_with(100, failing=1, critical=1),
        GatePolicy(block_on_critical_regression=False),
    )
    assert decision is Decision.PASS


def test_unreplayable_cases_are_excluded_and_block_on_coverage() -> None:
    cand = [outcome(f"c{i:03d}", status="unreplayable" if i < 5 else "ok") for i in range(50)]
    comparison, decision, reasons = gate(baseline(50), cand)
    assert comparison.n_paired == 45
    assert comparison.n_unreplayable == 5
    assert decision is Decision.BLOCK
    assert reasons["coverage"].level == "block"
    _, decision, _ = gate(baseline(50), cand, GatePolicy(max_unreplayable=0.1))
    assert decision is Decision.PASS


def test_errors_count_as_failures() -> None:
    cand = [
        outcome(f"c{i:03d}", status="error" if i < 10 else "ok", error="NameError: x")
        for i in range(50)
    ]
    comparison, decision, reasons = gate(baseline(50), cand)
    m = comparison.metric("tool_call_accuracy")
    assert m is not None
    assert m.regressions == 10
    assert decision is Decision.BLOCK
    assert reasons["errors"].level == "warn"
    assert "NameError" in reasons["errors"].message


def test_too_few_comparable_cases_blocks() -> None:
    _, decision, reasons = gate(baseline(5), candidate_with(5, failing=0))
    assert decision is Decision.BLOCK
    assert set(reasons) == {"min_paired"}


def test_flaky_cases_warn_or_block_by_policy() -> None:
    cand = [outcome(f"c{i:03d}", flaky=i == 0) for i in range(30)]
    _, decision, reasons = gate(baseline(30), cand)
    assert decision is Decision.PASS
    assert reasons["flaky"].level == "warn"
    _, decision, _ = gate(baseline(30), cand, GatePolicy(block_on_flaky=True))
    assert decision is Decision.BLOCK


def test_behaviour_change_without_outcome_change_is_reported_not_gated() -> None:
    cand = [outcome(f"c{i:03d}", digest="different" if i < 3 else None) for i in range(30)]
    comparison, decision, _ = gate(baseline(30), cand)
    assert decision is Decision.PASS
    assert comparison.n_behavior_changed == 3
    assert [c.kind for c in comparison.changes] == ["changed"] * 3


def test_tool_call_accuracy_follows_the_policy_codes_and_severity() -> None:
    o = outcome("x", tool_ok=False)
    assert not tool_calls_ok(o, GatePolicy())
    assert tool_calls_ok(o, GatePolicy(tool_call_codes=("budget.",)))
    assert not tool_calls_ok(outcome("y", status="error"), GatePolicy())


def test_incomparable_inputs_are_rejected() -> None:
    with pytest.raises(ComparisonError, match="different goldens"):
        compare(baseline(30), result([outcome("c000")], fingerprint="0" * 16), GatePolicy())
    with pytest.raises(ComparisonError, match="no outcome"):
        compare(baseline(30), result([outcome("c000")]), GatePolicy())


# ── policy files ──────────────────────────────────────────────────────────


def test_packaged_policy_is_the_documented_default() -> None:
    policy = load_policy()
    assert PACKAGED_POLICY.is_file()
    assert policy == GatePolicy()
    assert policy.rules[0].metric == "tool_call_accuracy"
    assert policy.rules[0].max_drop == 0.02


def test_policy_validation(tmp_path: Path) -> None:
    bad = tmp_path / "gate.toml"
    bad.write_text(
        '[gate]\n[[gate.rules]]\nmetric = "pass_rate"\nmax_drop = 0.1\n'
        '[[gate.rules]]\nmetric = "pass_rate"\nmax_drop = 0.2\n'
    )
    with pytest.raises(ValueError, match="duplicate"):
        GatePolicy.from_toml(bad)
    bad.write_text("rules = []\n")
    with pytest.raises(ValueError, match=r"\[gate\]"):
        GatePolicy.from_toml(bad)
