"""The step-level trajectory grader.

``TrajectoryGrader.grade_trajectory(case, trajectory)`` combines three
independent judgements into one :class:`~evalkit.schemas.grade.Grade`:

1. **answer** — the final output against the case oracle (``evalkit.grading``);
2. **path** — tool calls against the spec: coverage, order, arguments,
   forbidden/unknown tools, errors, budget, disclosures
   (:mod:`trajectory_grader.checks`);
3. **state** — observed writes and the end state (:mod:`trajectory_grader.state`).

The verdict fails on any finding whose severity is in ``GradePolicy.fail_on``
(CRITICAL by default) — *including when the answer is correct*. A right
answer reached by a wrong path is reported as such
(``right_answer_wrong_path``), because in production it is an outage that
has not happened yet.

Grades are pure functions of (case, trajectory): no clock, no randomness, and
findings are sorted, so the same inputs always give byte-identical grades.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import Field

from evalkit.grading import grade_answer
from evalkit.schemas import Contract
from evalkit.schemas.case import AnswerType, EvalCase
from evalkit.schemas.grade import Finding, Grade, MetricScore, Severity, Verdict
from evalkit.schemas.trajectory import Trajectory
from trajectory_grader.alignment import Alignment, align
from trajectory_grader.checks import CallStatus, PathReport, check_path, last_assistant_index
from trajectory_grader.spec import TrajectorySpec
from trajectory_grader.state import StateReport, check_state

GRADER_ID = "trajectory@1.0"
SPEC_KEY = "_trajectory_spec"

_SEVERITY_RANK = {Severity.CRITICAL: 0, Severity.MAJOR: 1, Severity.MINOR: 2, Severity.INFO: 3}


class SpecMissingError(ValueError):
    """The case carries neither a trajectory spec nor reference tool calls."""


class GradePolicy(Contract):
    fail_on: tuple[Severity, ...] = (Severity.CRITICAL,)
    """Severities that fail the run. Add MAJOR for a strict gate."""
    grade_answer: bool = True
    weights: dict[str, float] = Field(
        default_factory=lambda: {
            "answer": 0.30,
            "step_recall": 0.20,
            "tool_order": 0.20,
            "state": 0.20,
            "step_precision": 0.10,
        }
    )

    @property
    def strict(self) -> bool:
        return Severity.MAJOR in self.fail_on


def spec_for(case: EvalCase) -> TrajectorySpec:
    raw = case.context.get(SPEC_KEY)
    if raw is not None:
        return TrajectorySpec.model_validate(raw)
    if case.expected.tool_calls:
        return TrajectorySpec.from_expected_tool_calls(case.expected.tool_calls)
    raise SpecMissingError(f"{case.id}: no {SPEC_KEY} in context and no expected.tool_calls")


@dataclass(frozen=True, slots=True)
class Evaluation:
    """Everything the grader computed — the grade plus the evidence behind it."""

    grade: Grade
    spec: TrajectorySpec
    alignment: Alignment
    path: PathReport
    state: StateReport | None
    answer: Grade | None


def _sort_key(f: Finding) -> tuple[int, int, str, str]:
    return (
        f.step_index if f.step_index is not None else 1 << 30,
        _SEVERITY_RANK[f.severity],
        f.code,
        f.message,
    )


class TrajectoryGrader:
    """Implements :class:`evalkit.runner.TrajectoryAwareGrader`."""

    id = GRADER_ID

    def __init__(self, policy: GradePolicy | None = None) -> None:
        self.policy = policy or GradePolicy()

    def grade_trajectory(self, case: EvalCase, trajectory: Trajectory) -> Grade:
        return self.evaluate(case, trajectory).grade

    def evaluate(
        self, case: EvalCase, trajectory: Trajectory, *, spec: TrajectorySpec | None = None
    ) -> Evaluation:
        spec = spec or spec_for(case)
        alignment = align(spec, trajectory)
        path = check_path(spec, trajectory, alignment)
        end = last_assistant_index(trajectory)
        state = (
            check_state(spec.state, trajectory, alignment, last_index=end)
            if spec.state is not None
            else None
        )

        findings: list[Finding] = [*path.findings, *(state.findings if state else ())]
        answer: Grade | None = None
        answer_ok: bool | None = None
        if self.policy.grade_answer and case.expected.answer_type is not AnswerType.FREEFORM:
            answer = grade_answer(
                case, trajectory.final_output, trajectory_id=trajectory.trajectory_id
            )
            answer_ok = answer.passed
            if not answer_ok:
                reasons = [
                    f for f in answer.findings if f.severity in (Severity.MAJOR, Severity.CRITICAL)
                ] or list(answer.findings)
                findings.append(
                    Finding(
                        code="answer.incorrect",
                        severity=Severity.CRITICAL,
                        step_index=end,
                        message="final answer is wrong: "
                        + "; ".join(f.message for f in reasons[:3]),
                        evidence={
                            "expected": case.expected.answer,
                            "got": trajectory.final_output,
                            "answer_findings": [f.code for f in answer.findings],
                        },
                    )
                )
        findings.sort(key=_sort_key)

        failing = [f for f in findings if f.severity in self.policy.fail_on]
        path_failing = [f for f in failing if f.code != "answer.incorrect"]
        verdict = Verdict.FAIL if failing else Verdict.PASS

        metrics = self._metrics(path, state, answer_ok, trajectory, bool(path_failing))
        grade = Grade(
            case_id=case.id,
            grader=GRADER_ID + ("+strict" if self.policy.strict else ""),
            verdict=verdict,
            score=self._score(metrics),
            metrics=tuple(metrics),
            findings=tuple(findings),
            trajectory_id=trajectory.trajectory_id,
            rationale=_rationale(verdict, failing, answer_ok, findings),
        )
        return Evaluation(
            grade=grade, spec=spec, alignment=alignment, path=path, state=state, answer=answer
        )

    def _metrics(
        self,
        path: PathReport,
        state: StateReport | None,
        answer_ok: bool | None,
        trajectory: Trajectory,
        path_failed: bool,
    ) -> list[MetricScore]:
        m = [
            MetricScore(name="tool_order_accuracy", value=path.tool_order_accuracy),
            MetricScore(name="step_recall", value=path.step_recall),
            MetricScore(name="step_precision", value=path.step_precision),
            MetricScore(name="step_efficiency", value=path.step_efficiency, higher_is_better=False),
            MetricScore(
                name="tool_calls", value=float(len(trajectory.tool_calls)), higher_is_better=False
            ),
            MetricScore(name="path_ok", value=0.0 if path_failed else 1.0),
        ]
        if answer_ok is not None:
            m.append(MetricScore(name="answer_correct", value=float(answer_ok)))
            m.append(
                MetricScore(
                    name="right_answer_wrong_path",
                    value=float(answer_ok and path_failed),
                    higher_is_better=False,
                )
            )
        if state is not None and state.checked:
            m.append(MetricScore(name="state_correct", value=float(state.correct)))
            m.append(MetricScore(name="state_field_accuracy", value=state.field_accuracy))
        return m

    def _score(self, metrics: list[MetricScore]) -> float:
        values = {mm.name: mm.value for mm in metrics}
        parts = {
            "answer": values.get("answer_correct"),
            "step_recall": values.get("step_recall"),
            "tool_order": values.get("tool_order_accuracy"),
            "state": values.get("state_field_accuracy"),
            "step_precision": values.get("step_precision"),
        }
        weights = self.policy.weights
        present = {k: v for k, v in parts.items() if v is not None and weights.get(k, 0) > 0}
        total = sum(weights[k] for k in present)
        if total == 0:
            return 0.0
        return round(sum(weights[k] * v for k, v in present.items()) / total, 6)


def _rationale(
    verdict: Verdict, failing: list[Finding], answer_ok: bool | None, findings: list[Finding]
) -> str:
    answer = {True: "answer correct", False: "answer wrong", None: "answer not graded"}[answer_ok]
    if verdict is Verdict.PASS:
        minor = len(findings)
        return f"PASS — {answer}; path and state clean" + (
            f" ({minor} non-blocking finding(s))" if minor else ""
        )
    cited = ", ".join(f"{f.code}@{f.step_index}" for f in failing[:4])
    more = f" +{len(failing) - 4} more" if len(failing) > 4 else ""
    return f"FAIL — {answer}; {len(failing)} blocking finding(s): {cited}{more}"


# ── explanation (CLI / API / UI) ──────────────────────────────────────────


class CallView(Contract):
    ordinal: int
    step_index: int
    result_index: int | None
    tool: str
    arguments: dict[str, Any]
    ok: bool | None
    status: CallStatus
    step_id: str | None
    finding_codes: tuple[str, ...] = ()


class ReferenceStepView(Contract):
    step_id: str
    pattern: str
    description: str
    required: int
    max_count: int | None
    calls: tuple[int, ...]
    """Trajectory step indices of the calls credited to this step."""
    missing: int
    preconditions: tuple[str, ...]


class ResourceView(Contract):
    resource: str
    ok: bool
    expected: Any
    actual: Any
    diffs: tuple[dict[str, Any], ...]


class Explanation(Contract):
    grade: Grade
    reference: tuple[ReferenceStepView, ...]
    calls: tuple[CallView, ...]
    state: tuple[ResourceView, ...]
    order_applicable: int
    order_satisfied: int


def explain(evaluation: Evaluation) -> Explanation:
    spec, alignment, path = evaluation.spec, evaluation.alignment, evaluation.path
    by_step: dict[int, list[str]] = {}
    for f in evaluation.grade.findings:
        if f.step_index is not None:
            by_step.setdefault(f.step_index, []).append(f.code)
    preconditions: dict[str, list[str]] = {}
    for c in spec.order:
        preconditions.setdefault(c.after, []).append(" | ".join(c.before))
    reference = tuple(
        ReferenceStepView(
            step_id=sid,
            pattern=spec.step(sid).call.describe(),
            description=spec.step(sid).description,
            required=spec.step(sid).required_count,
            max_count=spec.step(sid).max_count,
            calls=tuple(c.step_index for c in alignment.calls_for(sid)),
            missing=alignment.missing.get(sid, 0),
            preconditions=tuple(preconditions.get(sid, ())),
        )
        for sid in alignment.reference
    )
    calls = tuple(
        CallView(
            ordinal=c.ordinal,
            step_index=c.step_index,
            result_index=c.result_index,
            tool=c.tool,
            arguments=c.arguments,
            ok=c.ok,
            status=path.statuses[c.ordinal],
            step_id=alignment.step_of(c.ordinal),
            finding_codes=tuple(by_step.get(c.step_index, ())),
        )
        for c in alignment.calls
    )
    state = tuple(
        ResourceView(
            resource=r.resource,
            ok=r.ok,
            expected=r.expected,
            actual=r.actual,
            diffs=tuple(d.model_dump(mode="json") for d in r.diffs),
        )
        for r in (evaluation.state.resources if evaluation.state else ())
    )
    return Explanation(
        grade=evaluation.grade,
        reference=reference,
        calls=calls,
        state=state,
        order_applicable=path.order_applicable,
        order_satisfied=path.order_satisfied,
    )
