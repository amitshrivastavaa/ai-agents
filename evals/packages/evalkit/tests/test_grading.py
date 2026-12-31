from __future__ import annotations

from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from evalkit.grading import grade_answer, normalize_text, parse_number, parse_string_list
from evalkit.schemas import AnswerType, EvalCase, Expected, Provenance, Strata, Verdict


def case(answer_type: AnswerType, answer: Any, **kw: Any) -> EvalCase:
    context = kw.pop("context", {})
    return EvalCase(
        id="c-001",
        input="q",
        context=context,
        expected=Expected(answer_type=answer_type, answer=answer, **kw),
        strata=Strata(category="t"),
        provenance=Provenance(source="test"),
    )


@pytest.mark.parametrize(
    ("raw", "want"),
    [("  Hello   World. ", "hello world"), ("“Block”", "block"), ("\uff21\uff22\uff23", "abc")],
)
def test_normalize_text(raw: str, want: str) -> None:
    assert normalize_text(raw) == want


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("$1,234.50", 1234.5),
        ("12.5 mg", 12.5),
        ("-3", -3.0),
        ("−3.5", -3.5),
        (7, 7.0),
        ("about 3 or 4", None),
        ("none", None),
        (True, None),
        ("3 and 3", 3.0),
    ],
)
def test_parse_number(raw: Any, want: float | None) -> None:
    assert parse_number(raw) == want


def test_parse_string_list() -> None:
    assert parse_string_list('["a", "b"]') == ["a", "b"]
    assert parse_string_list("- a\n- b") == ["a", "b"]
    assert parse_string_list("a, b; c") == ["a", "b", "c"]
    assert parse_string_list("[not json") is None
    assert parse_string_list(("x",)) == ["x"]


def test_numeric_tolerance_boundary() -> None:
    c = case(AnswerType.NUMERIC, 10.0, tolerance=0.01)
    assert grade_answer(c, 10.01).passed
    assert grade_answer(c, "10.0099").passed
    g = grade_answer(c, 10.02)
    assert g.verdict is Verdict.FAIL
    assert g.findings[0].code == "answer.out_of_tolerance"
    assert grade_answer(c, "10 or 11").findings[0].code == "answer.unparseable"


def test_choice_rejects_values_outside_choices() -> None:
    c = case(AnswerType.CHOICE, "block", context={"choices": ["pass", "warn", "block"]})
    assert grade_answer(c, "BLOCK").passed
    assert grade_answer(c, "denied").findings[0].code == "answer.invalid_choice"
    assert not grade_answer(c, "warn").passed


def test_exact_acceptable_alternatives() -> None:
    c = case(AnswerType.EXACT, "00093-0001-01", acceptable=["00093000101"])
    assert grade_answer(c, "00093000101").passed
    assert not grade_answer(c, "0093-0001-01").passed


def test_set_partial_credit() -> None:
    c = case(AnswerType.SET, ["Acme", "Globex"])
    assert grade_answer(c, ["globex", "ACME"]).passed
    g = grade_answer(c, ["Acme", "Initech"])
    assert not g.passed
    assert g.score == pytest.approx(1 / 3)
    assert g.metric("set_f1") == pytest.approx(0.5)
    assert {f.code for f in g.findings} == {"answer.set_missing", "answer.set_extra"}
    assert grade_answer(case(AnswerType.SET, []), []).passed


def test_structured_field_and_list_matching() -> None:
    want = {"po": "PO-1", "total": 30.0, "lines": [{"sku": "A", "qty": 1}, {"sku": "B", "qty": 2}]}
    c = case(AnswerType.STRUCTURED, want, tolerance=0.005)
    ok = {
        "po": "po-1",
        "total": "30.004",
        "lines": [{"sku": "b", "qty": 2}, {"sku": "A", "qty": 1}],
    }
    assert grade_answer(c, ok).passed
    bad = {"po": "PO-1", "total": 31, "lines": [{"sku": "A", "qty": 1}]}
    g = grade_answer(c, bad)
    assert not g.passed
    assert g.score == pytest.approx((1 + 0 + 0.5) / 3)
    assert grade_answer(c, "not an object").findings[0].code == "answer.not_object"
    extra = {**ok, "notes": "x"}
    g2 = grade_answer(c, extra)
    assert g2.passed  # extra fields are a MINOR finding, not a failure
    assert g2.findings[0].code == "answer.extra_fields"


def test_missing_answer_and_freeform() -> None:
    assert grade_answer(case(AnswerType.EXACT, "x"), None).findings[0].code == "answer.missing"
    ff = case(AnswerType.FREEFORM, None, rubric="be nice")
    assert grade_answer(ff, "hi").verdict is Verdict.SKIP


@given(st.floats(-1e6, 1e6, allow_nan=False), st.floats(0, 100))
def test_numeric_self_consistency(value: float, tol: float) -> None:
    assert grade_answer(case(AnswerType.NUMERIC, value, tolerance=tol), value).passed
