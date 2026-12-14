from __future__ import annotations

from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from evalkit.schemas.trajectory import ArgMatch, ExpectedToolCall
from trajectory_grader.spec import (
    ArgPredicate,
    CallPattern,
    OrderConstraint,
    PredicateOp,
    StepSpec,
    TrajectorySpec,
    resolve_path,
)


def step(sid: str, tool: str = "t", **kw: Any) -> StepSpec:
    return StepSpec(id=sid, call=CallPattern(tool=tool, args=kw.pop("args", {})), **kw)


class TestPredicates:
    @pytest.mark.parametrize(
        ("op", "value", "args", "expected"),
        [
            (PredicateOp.EQ, 5, {"x": 5}, True),
            (PredicateOp.EQ, 5, {"x": 5.0}, True),
            (PredicateOp.EQ, 1, {"x": True}, False),  # bool is not an int here
            (PredicateOp.EQ, None, {}, True),  # absent key == expected null
            (PredicateOp.NE, "a", {"x": "b"}, True),
            (PredicateOp.IN, ["a", "b"], {"x": "b"}, True),
            (PredicateOp.NOT_IN, ["a"], {}, True),
            (PredicateOp.EXISTS, None, {"x": None}, True),
            (PredicateOp.ABSENT, None, {"x": 1}, False),
            (PredicateOp.REGEX, r"(?i).*met.*", {"x": "Metformin"}, True),
            (PredicateOp.REGEX, r"met", {"x": 3}, False),
            (PredicateOp.LT, 3, {"x": 2}, True),
            (PredicateOp.GE, 3, {"x": "9"}, False),
            (PredicateOp.GT, 3, {}, False),
        ],
    )
    def test_ops(self, op: PredicateOp, value: Any, args: dict[str, Any], expected: bool) -> None:
        assert ArgPredicate(path="x", op=op, value=value).test(args) is expected

    def test_nested_paths(self) -> None:
        data = {"a": {"b": [{"c": 1}, {"c": 2}]}}
        assert resolve_path(data, "a.b.1.c") == 2
        assert ArgPredicate(path="a.b.0.c", value=1).test(data)
        assert not ArgPredicate(path="a.b.9.c", op=PredicateOp.EXISTS).test(data)

    @pytest.mark.parametrize(
        ("op", "value"),
        [
            (PredicateOp.IN, "a"),
            (PredicateOp.LT, "3"),
            (PredicateOp.GT, True),
            (PredicateOp.REGEX, "("),
        ],
    )
    def test_invalid_predicates(self, op: PredicateOp, value: Any) -> None:
        with pytest.raises(ValidationError):
            ArgPredicate(path="x", op=op, value=value)

    def test_pattern_failures_and_exact(self) -> None:
        p = CallPattern(tool="add", args={"sku": "A"}, exact=True)
        assert p.matches("add", {"sku": "A"})
        assert not p.matches("other", {"sku": "A"})
        assert p.failures({"sku": "B", "qty": 2}) == ["sku = 'A'", "unexpected argument(s) ['qty']"]
        assert p.describe() == "add(sku='A')"

    @given(
        st.dictionaries(
            st.text(min_size=1, max_size=4), st.integers() | st.text(max_size=4), max_size=4
        )
    )
    def test_subset_pattern_matches_any_superset(self, extra: dict[str, Any]) -> None:
        p = CallPattern(tool="t", args={"k": 1})
        assert p.matches("t", {**extra, "k": 1})


class TestSpecValidation:
    def test_duplicate_ids(self) -> None:
        with pytest.raises(ValidationError, match="duplicate step ids"):
            TrajectorySpec(tools=("t",), steps=(step("a"), step("a")))

    def test_unknown_order_reference(self) -> None:
        with pytest.raises(ValidationError, match="unknown steps"):
            TrajectorySpec(
                tools=("t",),
                steps=(step("a"),),
                order=(OrderConstraint(before=("zz",), after="a", reason="r"),),
            )

    def test_self_precedence(self) -> None:
        with pytest.raises(ValidationError, match="cannot precede itself"):
            TrajectorySpec(
                tools=("t",),
                steps=(step("a"),),
                order=(OrderConstraint(before=("a",), after="a", reason="r"),),
            )

    def test_cycle(self) -> None:
        with pytest.raises(ValidationError, match="cycle"):
            TrajectorySpec(
                tools=("t",),
                steps=(step("a"), step("b")),
                order=(
                    OrderConstraint(before=("a",), after="b", reason="r"),
                    OrderConstraint(before=("b",), after="a", reason="r"),
                ),
            )

    def test_undeclared_tool(self) -> None:
        with pytest.raises(ValidationError, match="undeclared tool"):
            TrajectorySpec(tools=("t",), steps=(step("a", tool="nope"),))

    def test_count_range(self) -> None:
        with pytest.raises(ValidationError, match="max_count < min_count"):
            StepSpec(id="a", call=CallPattern(tool="t"), min_count=3, max_count=2)


class TestLinearisation:
    def test_stable_topological_order(self) -> None:
        spec = TrajectorySpec(
            tools=("t",),
            steps=(step("c"), step("a"), step("b")),
            order=(OrderConstraint(before=("a", "b"), after="c", reason="r"),),
        )
        assert spec.linearize() == ("a", "b", "c")
        assert spec.reference_call_count == 3

    def test_expected_tool_calls_round_trip(self) -> None:
        calls = [
            ExpectedToolCall(tool_name="search", arguments={"q": "x"}, must_precede=("add",)),
            ExpectedToolCall(tool_name="add", arguments={"sku": "A"}, arg_match=ArgMatch.EXACT),
            ExpectedToolCall(tool_name="view", arg_match=ArgMatch.IGNORE, optional=True),
        ]
        spec = TrajectorySpec.from_expected_tool_calls(
            calls, tools=("search", "add", "view", "extra")
        )
        assert spec.tools == ("search", "add", "view", "extra")
        assert [s.id for s in spec.steps] == ["0.search", "1.add", "2.view"]
        assert spec.order[0].before == ("0.search",)
        assert spec.order[0].after == "1.add"
        assert spec.step("1.add").call.exact
        assert spec.step("2.view").required_count == 0
        back = spec.to_expected_tool_calls()
        assert [c.tool_name for c in back] == ["search", "add", "view"]
        assert back[0].must_precede == ("add",)
        assert back[1].arg_match is ArgMatch.EXACT
        assert back[2].optional
