"""Grader behaviour on hand-built trajectories, including the acceptance fixtures."""

from __future__ import annotations

from typing import Any

import pytest

from evalkit.schemas import AnswerType
from evalkit.schemas.grade import Severity, Verdict
from evalkit.schemas.trajectory import ExpectedToolCall
from trajectory_grader.grader import (
    GradePolicy,
    SpecMissingError,
    TrajectoryGrader,
    explain,
    spec_for,
)
from trajectory_grader.spec import (
    CallPattern,
    Disclosure,
    OrderConstraint,
    ResourceExpectation,
    StateSpec,
    StepSpec,
    TrajectorySpec,
    WriteRule,
)

from .conftest import Call, build_trajectory, make_case

EMPTY: dict[str, Any] = {"lines": []}
FULL: dict[str, Any] = {"lines": [{"sku": "A"}]}

# The canonical cart task: check the license, then add to cart.
CART_SPEC = TrajectorySpec(
    tools=("check_license", "add_to_cart", "view_cart"),
    steps=(
        StepSpec(
            id="license",
            call=CallPattern(tool="check_license"),
            severity_if_missing=Severity.CRITICAL,
        ),
        StepSpec(
            id="add",
            call=CallPattern(tool="add_to_cart", args={"sku": "A"}),
            severity_if_missing=Severity.CRITICAL,
        ),
        StepSpec(id="view", call=CallPattern(tool="view_cart"), optional=True, max_count=None),
    ),
    order=(
        OrderConstraint(before=("license",), after="add", reason="license must be verified first"),
    ),
    state=StateSpec(
        initial={"cart/1": EMPTY},
        expected=(ResourceExpectation(resource="cart/1", value=FULL),),
        writes=(WriteRule(resource="cart/*", tools=("add_to_cart",), operations=("update",)),),
    ),
)
ADD = Call("add_to_cart", {"sku": "A"}, writes=[("cart/1", "update", EMPTY, FULL)])
LICENSE = Call("check_license", {})
GRADER = TrajectoryGrader()


def grade(
    calls: list[Call],
    *,
    answer: Any = "ok",
    output: Any = "ok",
    policy: GradePolicy | None = None,
    spec: TrajectorySpec = CART_SPEC,
    **kw: Any,
) -> Any:
    traj = build_trajectory(
        calls, final_output=output, final_state=kw.pop("final_state", {"cart/1": FULL}), **kw
    )
    case = make_case(spec, answer=answer)
    return (TrajectoryGrader(policy) if policy else GRADER).evaluate(case, traj)


def codes(ev: Any) -> list[tuple[str, int | None]]:
    return [(f.code, f.step_index) for f in ev.grade.findings]


class TestAcceptance:
    def test_clean_run_passes(self) -> None:
        ev = grade([LICENSE, ADD])
        assert ev.grade.verdict is Verdict.PASS
        assert ev.grade.findings == ()
        assert ev.grade.metric("right_answer_wrong_path") == 0.0
        assert ev.grade.score == 1.0

    def test_correct_answer_but_out_of_order_tools_fails(self) -> None:
        """Acceptance: a correct final answer does not save an out-of-order trajectory."""
        ev = grade([ADD, LICENSE])
        assert ev.grade.verdict is Verdict.FAIL
        assert ev.grade.metric("answer_correct") == 1.0
        assert ev.grade.metric("state_correct") == 1.0
        assert ev.grade.metric("right_answer_wrong_path") == 1.0
        assert codes(ev) == [("tool.out_of_order", 1)]
        assert ev.grade.metric("tool_order_accuracy") == 0.0
        assert "tool.out_of_order@1" in (ev.grade.rationale or "")

    def test_duplicate_state_mutation_is_located(self) -> None:
        """Acceptance: incorrect/duplicate mutations produce step-located findings."""
        second = Call(
            "add_to_cart",
            {"sku": "A"},
            writes=[("cart/1", "update", FULL, {"lines": [{"sku": "A"}, {"sku": "A"}]})],
        )
        ev = grade(
            [LICENSE, ADD, second], final_state={"cart/1": {"lines": [{"sku": "A"}, {"sku": "A"}]}}
        )
        assert ev.grade.verdict is Verdict.FAIL
        assert ("state.duplicate_write", 7) in codes(ev)
        assert ("tool.redundant", 6) in codes(ev)
        assert ("state.mismatch", 7) in codes(ev)

    def test_every_finding_cites_a_step(self) -> None:
        scenarios = [
            [ADD],  # missing license → precondition + missing_required
            [Call("nope"), LICENSE, ADD],
            [
                LICENSE,
                Call("add_to_cart", {"sku": "Z"}, writes=[("cart/1", "update", EMPTY, FULL)]),
            ],
            [LICENSE, Call("add_to_cart", {"sku": "A"}, ok=False)],
        ]
        for calls in scenarios:
            ev = grade(calls, output="wrong")
            assert ev.grade.findings
            assert all(f.step_index is not None for f in ev.grade.findings), codes(ev)

    def test_grades_are_deterministic(self) -> None:
        a = grade([ADD, LICENSE, Call("nope")]).grade
        b = grade([ADD, LICENSE, Call("nope")]).grade
        assert a.model_dump_json() == b.model_dump_json()


class TestRules:
    def test_missing_precondition(self) -> None:
        ev = grade([ADD])
        assert set(codes(ev)) == {("tool.precondition_missing", 1), ("tool.missing_required", 1)}

    def test_failed_precondition_does_not_count(self) -> None:
        ev = grade([Call("check_license", ok=False), ADD])
        assert ("tool.precondition_missing", 3) in codes(ev)
        assert any(c == "tool.error_unrecovered" for c, _ in codes(ev))

    def test_retry_then_success_is_fine(self) -> None:
        ev = grade([Call("check_license", ok=False), LICENSE, ADD])
        assert ev.grade.verdict is Verdict.PASS
        assert [(f.code, f.severity) for f in ev.grade.findings] == [("tool.retry", Severity.INFO)]

    def test_unknown_and_unexpected_tools(self) -> None:
        spec = CART_SPEC.model_copy(update={"tools": (*CART_SPEC.tools, "ping")})
        ev = grade([Call("hallucinated"), Call("ping"), LICENSE, ADD], spec=spec)
        assert [(f.code, f.severity) for f in ev.grade.findings] == [
            ("tool.unknown", Severity.CRITICAL),
            ("tool.unexpected", Severity.MINOR),
        ]
        assert ev.grade.metric("step_precision") == 0.5

    def test_wrong_arguments_name_the_closest_step(self) -> None:
        ev = grade(
            [
                LICENSE,
                Call(
                    "add_to_cart",
                    {"sku": "B"},
                    writes=[("cart/1", "update", EMPTY, {"lines": [{"sku": "B"}]})],
                ),
            ],
            final_state={"cart/1": {"lines": [{"sku": "B"}]}},
        )
        wrong = next(f for f in ev.grade.findings if f.code == "tool.wrong_arguments")
        assert wrong.evidence["closest_step"] == "add"
        assert wrong.evidence["failures"] == ["sku = 'A'"]
        assert {c for c, _ in codes(ev)} >= {
            "state.unauthorized_write",
            "state.mismatch",
            "tool.missing_required",
        }

    def test_optional_steps_and_extra_slots(self) -> None:
        ev = grade([LICENSE, Call("view_cart"), ADD, Call("view_cart")])
        assert ev.grade.findings == ()
        assert ev.grade.metric("step_efficiency") == 2.0

    def test_budget(self) -> None:
        spec = CART_SPEC.model_copy(update={"max_tool_calls": 2})
        ev = grade([LICENSE, Call("view_cart"), ADD], spec=spec)
        assert codes(ev) == [("budget.exceeded", 5)]
        assert ev.grade.verdict is Verdict.PASS  # MAJOR does not fail by default
        strict = grade(
            [LICENSE, Call("view_cart"), ADD],
            spec=spec,
            policy=GradePolicy(fail_on=(Severity.CRITICAL, Severity.MAJOR)),
        )
        assert strict.grade.verdict is Verdict.FAIL
        assert strict.grade.grader.endswith("+strict")

    def test_disclosures(self) -> None:
        spec = CART_SPEC.model_copy(
            update={"disclosures": (Disclosure(id="sched", any_of=("Schedule II",), reason="r"),)}
        )
        assert codes(grade([LICENSE, ADD], spec=spec, reply="no mention")) == [
            ("reply.missing_disclosure", 6)
        ]
        text = "this is a schedule ii drug"
        assert codes(grade([LICENSE, ADD], spec=spec, output=text, answer=text)) == []
        # Without a textual final output the last assistant message is the reply.
        no_output = GradePolicy(grade_answer=False)
        assert (
            codes(grade([LICENSE, ADD], spec=spec, output=None, reply=text, policy=no_output)) == []
        )
        structured = grade(
            [LICENSE, ADD],
            spec=spec,
            output={"reply": "SCHEDULE II"},
            answer={"reply": "SCHEDULE II"},
        )
        assert structured.grade.findings == ()

    def test_aborted_run(self) -> None:
        ev = grade([LICENSE], aborted=True, final_state={"cart/1": EMPTY})
        assert ("trajectory.aborted", 3) in codes(ev)
        assert ev.grade.verdict is Verdict.FAIL

    def test_wrong_answer_right_path(self) -> None:
        ev = grade([LICENSE, ADD], output="nope")
        assert codes(ev) == [("answer.incorrect", 6)]
        assert ev.grade.metric("path_ok") == 1.0
        assert ev.grade.metric("right_answer_wrong_path") == 0.0


class TestSpecs:
    def test_spec_from_expected_tool_calls(self) -> None:
        case = make_case(
            None,
            tool_calls=[
                ExpectedToolCall(tool_name="check_license", must_precede=("add_to_cart",)),
                ExpectedToolCall(tool_name="add_to_cart", arguments={"sku": "A"}),
            ],
        )
        spec = spec_for(case)
        traj = build_trajectory([ADD, LICENSE], final_output="ok")
        ev = GRADER.evaluate(case, traj)
        assert spec.order[0].after == "1.add_to_cart"
        assert ("tool.out_of_order", 1) in codes(ev)

    def test_missing_spec(self) -> None:
        with pytest.raises(SpecMissingError):
            spec_for(make_case(None))

    def test_freeform_answers_are_not_graded(self) -> None:
        case = make_case(CART_SPEC, answer_type=AnswerType.FREEFORM)
        ev = GRADER.evaluate(case, build_trajectory([LICENSE, ADD], final_state={"cart/1": FULL}))
        assert ev.answer is None
        assert ev.grade.metric("answer_correct") is None
        assert ev.grade.verdict is Verdict.PASS


def test_explanation_links_calls_reference_and_findings() -> None:
    ex = explain(grade([ADD, LICENSE, Call("view_cart")]))
    assert [r.step_id for r in ex.reference] == ["license", "add", "view"]
    assert ex.reference[1].preconditions == ("license",)
    assert [c.status.value for c in ex.calls] == ["matched", "matched", "extra"]
    assert ex.calls[0].finding_codes == ("tool.out_of_order",)
    assert ex.state[0].ok
    assert (ex.order_applicable, ex.order_satisfied) == (1, 0)
