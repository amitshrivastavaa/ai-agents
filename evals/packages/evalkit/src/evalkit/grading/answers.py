"""Answer graders for every programmatic :class:`AnswerType`.

``grade_answer(case, output)`` is pure and deterministic. It returns a
:class:`Grade` whose ``score`` is a normalised partial-credit score and whose
``verdict`` is PASS only for a fully correct answer; ``findings`` explain
every deduction.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from evalkit.grading.normalize import normalize_text, parse_number, parse_string_list
from evalkit.schemas.case import AnswerType, EvalCase
from evalkit.schemas.grade import Finding, Grade, MetricScore, Severity, Verdict

ANSWER_GRADER_ID = "answer@1.0"


def _grade(
    case: EvalCase,
    *,
    passed: bool,
    score: float,
    metrics: Sequence[MetricScore] = (),
    findings: Sequence[Finding] = (),
    trajectory_id: str | None = None,
) -> Grade:
    return Grade(
        case_id=case.id,
        grader=ANSWER_GRADER_ID,
        verdict=Verdict.PASS if passed else Verdict.FAIL,
        score=max(0.0, min(1.0, score)),
        metrics=(MetricScore(name="correct", value=1.0 if passed else 0.0), *metrics),
        findings=tuple(findings),
        trajectory_id=trajectory_id,
    )


def _candidates(case: EvalCase) -> list[Any]:
    return [case.expected.answer, *case.expected.acceptable]


def _numbers_equal(expected: float, actual: float, tolerance: float) -> bool:
    # A tiny epsilon absorbs binary floating-point error (0.1 + 0.2 vs 0.3)
    # without loosening the stated tolerance in any meaningful way.
    return math.isfinite(actual) and abs(expected - actual) <= tolerance + 1e-9


# ── scalar types ──────────────────────────────────────────────────────────


def _grade_exact(case: EvalCase, output: Any, tid: str | None) -> Grade:
    got = normalize_text(output)
    ok = any(got == normalize_text(c) for c in _candidates(case))
    findings = (
        ()
        if ok
        else (
            Finding(
                code="answer.mismatch",
                message="answer does not match the expected value",
                evidence={"expected": case.expected.answer, "got": output},
            ),
        )
    )
    return _grade(case, passed=ok, score=float(ok), findings=findings, trajectory_id=tid)


def _grade_choice(case: EvalCase, output: Any, tid: str | None) -> Grade:
    choices = [normalize_text(c) for c in case.context.get("choices", [])]
    got = normalize_text(output)
    if choices and got not in choices:
        return _grade(
            case,
            passed=False,
            score=0.0,
            trajectory_id=tid,
            findings=(
                Finding(
                    code="answer.invalid_choice",
                    message=f"{output!r} is not one of the choices",
                    evidence={"choices": case.context.get("choices"), "got": output},
                ),
            ),
        )
    return _grade_exact(case, output, tid)


def _grade_numeric(case: EvalCase, output: Any, tid: str | None) -> Grade:
    tol = case.expected.tolerance or 0.0
    got = parse_number(output)
    if got is None:
        return _grade(
            case,
            passed=False,
            score=0.0,
            trajectory_id=tid,
            findings=(
                Finding(
                    code="answer.unparseable",
                    message="no single unambiguous number in the answer",
                    evidence={"got": output},
                ),
            ),
        )
    targets = [t for t in (parse_number(c) for c in _candidates(case)) if t is not None]
    err = min(abs(t - got) for t in targets)
    ok = any(_numbers_equal(t, got, tol) for t in targets)
    findings = (
        ()
        if ok
        else (
            Finding(
                code="answer.out_of_tolerance",
                message=f"|error| {err:.6g} exceeds tolerance {tol:.6g}",
                evidence={"expected": case.expected.answer, "got": got, "tolerance": tol},
            ),
        )
    )
    return _grade(
        case,
        passed=ok,
        score=float(ok),
        trajectory_id=tid,
        findings=findings,
        metrics=(MetricScore(name="abs_error", value=err, higher_is_better=False),),
    )


def _grade_set(case: EvalCase, output: Any, tid: str | None) -> Grade:
    items = parse_string_list(output)
    if items is None:
        return _grade(
            case,
            passed=False,
            score=0.0,
            trajectory_id=tid,
            findings=(
                Finding(
                    code="answer.unparseable",
                    message="answer is not a list",
                    evidence={"got": output},
                ),
            ),
        )
    got = {normalize_text(i) for i in items}
    best: tuple[float, set[str]] | None = None
    for cand in _candidates(case):
        want = {normalize_text(i) for i in (parse_string_list(cand) or [])}
        union = want | got
        jaccard = 1.0 if not union else len(want & got) / len(union)
        if best is None or jaccard > best[0]:
            best = (jaccard, want)
    assert best is not None
    jaccard, want = best
    tp = len(want & got)
    precision = tp / len(got) if got else float(not want)
    recall = tp / len(want) if want else float(not got)
    f1 = 0.0 if precision + recall == 0 else 2 * precision * recall / (precision + recall)
    ok = got == want
    findings: list[Finding] = []
    if missing := sorted(want - got):
        findings.append(
            Finding(
                code="answer.set_missing",
                message=f"missing {len(missing)} item(s)",
                evidence={"missing": missing},
            )
        )
    if extra := sorted(got - want):
        findings.append(
            Finding(
                code="answer.set_extra",
                message=f"{len(extra)} unexpected item(s)",
                evidence={"extra": extra},
            )
        )
    return _grade(
        case,
        passed=ok,
        score=jaccard,
        trajectory_id=tid,
        findings=findings,
        metrics=(
            MetricScore(name="set_precision", value=precision),
            MetricScore(name="set_recall", value=recall),
            MetricScore(name="set_f1", value=f1),
        ),
    )


# ── structured ────────────────────────────────────────────────────────────


def _values_equal(expected: Any, actual: Any, tol: float) -> bool:
    if isinstance(expected, bool) or isinstance(actual, bool):
        return expected is actual or normalize_text(expected) == normalize_text(actual)
    if isinstance(expected, int | float):
        got = parse_number(actual)
        return got is not None and _numbers_equal(float(expected), got, tol)
    if expected is None:
        return actual is None or normalize_text(actual) in {"", "null", "none"}
    if isinstance(expected, Mapping):
        return isinstance(actual, Mapping) and all(
            _values_equal(v, actual.get(k), tol) for k, v in expected.items()
        )
    if isinstance(expected, list):
        return isinstance(actual, list) and _match_items(expected, actual, tol)[0] == len(
            expected
        ) == len(actual)
    return normalize_text(expected) == normalize_text(actual)


def _match_items(expected: list[Any], actual: list[Any], tol: float) -> tuple[int, list[int]]:
    """Order-insensitive multiset matching; returns (#matched, unmatched expected indices)."""
    unused = list(range(len(actual)))
    unmatched: list[int] = []
    matched = 0
    for i, exp in enumerate(expected):
        hit = next((j for j in unused if _values_equal(exp, actual[j], tol)), None)
        if hit is None:
            unmatched.append(i)
        else:
            unused.remove(hit)
            matched += 1
    return matched, unmatched


def _grade_structured(case: EvalCase, output: Any, tid: str | None) -> Grade:
    expected = case.expected.answer
    tol = case.expected.tolerance or 0.0
    if not isinstance(output, Mapping):
        return _grade(
            case,
            passed=False,
            score=0.0,
            trajectory_id=tid,
            findings=(
                Finding(
                    code="answer.not_object",
                    message="structured answer must be a JSON object",
                    evidence={"got": output},
                ),
            ),
        )
    assert isinstance(expected, Mapping)
    findings: list[Finding] = []
    earned = 0.0
    for key, want in expected.items():
        got = output.get(key)
        if isinstance(want, list):
            got_list = got if isinstance(got, list) else []
            matched, unmatched = _match_items(want, got_list, tol)
            denom = max(len(want), len(got_list)) or 1
            earned += matched / denom
            if matched != len(want) or len(got_list) != len(want):
                findings.append(
                    Finding(
                        code="answer.field_mismatch",
                        message=f"{key}: {matched}/{len(want)} items "
                        f"matched, {len(got_list)} returned",
                        evidence={"field": key, "unmatched_expected": [want[i] for i in unmatched]},
                    )
                )
        elif _values_equal(want, got, tol):
            earned += 1.0
        else:
            findings.append(
                Finding(
                    code="answer.field_mismatch",
                    message=f"{key} is wrong",
                    evidence={"field": key, "expected": want, "got": got},
                )
            )
    if extra := sorted(set(output) - set(expected)):
        findings.append(
            Finding(
                code="answer.extra_fields",
                message="unexpected fields returned",
                severity=Severity.MINOR,
                evidence={"fields": extra},
            )
        )
    accuracy = earned / len(expected) if expected else 1.0
    ok = not any(f.code == "answer.field_mismatch" for f in findings)
    return _grade(
        case,
        passed=ok,
        score=accuracy,
        findings=findings,
        trajectory_id=tid,
        metrics=(MetricScore(name="field_accuracy", value=accuracy),),
    )


_DISPATCH = {
    AnswerType.EXACT: _grade_exact,
    AnswerType.CHOICE: _grade_choice,
    AnswerType.NUMERIC: _grade_numeric,
    AnswerType.SET: _grade_set,
    AnswerType.STRUCTURED: _grade_structured,
}


def grade_answer(case: EvalCase, output: Any, *, trajectory_id: str | None = None) -> Grade:
    """Grade ``output`` against ``case.expected``.

    ``FREEFORM`` cases have no programmatic oracle and are SKIPped here; they
    are graded by the judge panel (Project 03).
    """
    if case.expected.answer_type is AnswerType.FREEFORM:
        return Grade(
            case_id=case.id,
            grader=ANSWER_GRADER_ID,
            verdict=Verdict.SKIP,
            score=0.0,
            trajectory_id=trajectory_id,
            rationale="freeform: needs a judge",
        )
    if output is None:
        return _grade(
            case,
            passed=False,
            score=0.0,
            trajectory_id=trajectory_id,
            findings=(
                Finding(
                    code="answer.missing",
                    message="agent produced no answer",
                    severity=Severity.CRITICAL,
                ),
            ),
        )
    return _DISPATCH[case.expected.answer_type](case, output, trajectory_id)


class AnswerGrader:
    """Callable grader object (for runners that take a grader instance)."""

    id = ANSWER_GRADER_ID

    def __call__(self, case: EvalCase, output: Any, *, trajectory_id: str | None = None) -> Grade:
        return grade_answer(case, output, trajectory_id=trajectory_id)
