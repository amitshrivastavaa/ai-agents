from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from evalkit.schemas import Grade, MetricScore, Verdict
from evalkit.stats import (
    bootstrap_ci,
    mcnemar_exact,
    paired_bootstrap_delta,
    summarize_grades,
    wilson_interval,
)


def test_wilson_known_value() -> None:
    # Reference: 8/10 at 95% → [0.4902, 0.9433] (Wilson 1927; R prop.test(correct=FALSE)).
    est = wilson_interval(8, 10)
    assert est.value == pytest.approx(0.8)
    assert est.lower == pytest.approx(0.4902, abs=1e-4)
    assert est.upper == pytest.approx(0.9433, abs=1e-4)


@given(n=st.integers(1, 5000), data=st.data())
def test_wilson_bounds_contain_point(n: int, data: st.DataObject) -> None:
    k = data.draw(st.integers(0, n))
    est = wilson_interval(k, n)
    assert 0.0 <= est.lower <= est.value <= est.upper <= 1.0


def test_wilson_rejects_bad_counts() -> None:
    with pytest.raises(ValueError, match="invalid"):
        wilson_interval(5, 3)


def test_bootstrap_is_deterministic() -> None:
    vals = [0.1, 0.5, 0.9, 0.3, 0.7]
    assert bootstrap_ci(vals, seed=7) == bootstrap_ci(vals, seed=7)
    est = bootstrap_ci(vals, seed=7)
    assert est.lower <= est.value <= est.upper


def test_mcnemar_exact() -> None:
    a = [True] * 10 + [False] * 0
    b = [False] * 10
    res = mcnemar_exact(a, b)
    assert (res.only_a, res.only_b) == (10, 0)
    assert res.p_value == pytest.approx(2 / 2**10)
    assert mcnemar_exact([True, False], [True, False]).p_value == 1.0


def test_paired_bootstrap_detects_shift() -> None:
    a = [0.5] * 200
    b = [0.6] * 200
    d = paired_bootstrap_delta(a, b, seed=1)
    assert d.delta == pytest.approx(0.1)
    assert d.p_value < 0.01


def test_summarize_excludes_errors_from_denominator() -> None:
    grades = [
        Grade(
            case_id="a",
            grader="g@1",
            verdict=Verdict.PASS,
            score=1.0,
            metrics=(MetricScore(name="acc", value=1.0),),
        ),
        Grade(
            case_id="b",
            grader="g@1",
            verdict=Verdict.FAIL,
            score=0.0,
            metrics=(MetricScore(name="acc", value=0.0),),
        ),
        Grade(case_id="c", grader="g@1", verdict=Verdict.ERROR, score=0.0),
    ]
    s = summarize_grades(grades, strata_by_case={"a": "x/easy", "b": "x/easy", "c": "y/hard"})
    assert (s.n_cases, s.n_passed, s.n_failed, s.n_errored) == (3, 1, 1, 1)
    assert s.pass_rate.n == 2
    assert s.pass_rate.value == pytest.approx(0.5)
    assert set(s.slices) == {"x/easy"}
    assert s.metrics["acc"].value == pytest.approx(0.5)
