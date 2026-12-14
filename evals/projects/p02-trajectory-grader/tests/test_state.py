from __future__ import annotations

from typing import Any

from hypothesis import given
from hypothesis import strategies as st

from trajectory_grader.alignment import align
from trajectory_grader.spec import (
    CallPattern,
    ForbiddenCall,
    ResourceExpectation,
    StateSpec,
    StepSpec,
    TrajectorySpec,
    WriteRule,
)
from trajectory_grader.state import check_state, diff_values

from .conftest import Call, build_trajectory

EMPTY: dict[str, Any] = {"lines": [], "total": 0}
LINE_A = {"sku": "A", "qty": 1}
LINE_B = {"sku": "B", "qty": 2}


class TestDiff:
    def test_identical(self) -> None:
        diffs, compared, matched = diff_values(
            {"a": [1, 2], "b": {"c": 1.0}}, {"a": [2, 1], "b": {"c": 1}}
        )
        assert diffs == []
        assert compared == matched == 3

    def test_unordered_lists_pair_optimally(self) -> None:
        expected = [{"sku": "A", "qty": 1, "p": 1.0}, {"sku": "B", "qty": 2, "p": 2.0}]
        actual = [{"sku": "B", "qty": 2, "p": 2.0}, {"sku": "A", "qty": 5, "p": 1.0}]
        diffs, compared, matched = diff_values(expected, actual)
        assert [(d.path, d.kind, d.expected, d.actual) for d in diffs] == [
            ("0.qty", "changed", 1, 5)
        ]
        assert (compared, matched) == (6, 5)

    def test_missing_and_extra_items(self) -> None:
        diffs, _, _ = diff_values([LINE_A], [LINE_B, LINE_A, LINE_B])
        assert sorted(d.kind for d in diffs) == ["extra", "extra"]
        diffs, compared, matched = diff_values([LINE_A, LINE_B], [LINE_A])
        assert [d.kind for d in diffs] == ["missing"]
        assert (compared, matched) == (4, 2)

    def test_ordered_lists(self) -> None:
        diffs, _, _ = diff_values([1, 2], [2, 1], unordered_lists=False)
        assert [d.path for d in diffs] == ["0", "1"]
        diffs, _, _ = diff_values([1], [1, 2], unordered_lists=False)
        assert [(d.path, d.kind) for d in diffs] == [("1", "extra")]

    def test_ignore_and_tolerance(self) -> None:
        diffs, _, _ = diff_values(
            {"lines": [{"sku": "A", "ts": 1}], "total": 1.0},
            {"lines": [{"sku": "A", "ts": 99}], "total": 1.004},
            ignore=("lines.*.ts",),
            tolerance=0.005,
        )
        assert diffs == []

    def test_type_and_extra_keys(self) -> None:
        diffs, _, _ = diff_values({"a": 1}, {"a": "1", "b": 2})
        assert {(d.path, d.kind) for d in diffs} == {("a", "changed"), ("b", "extra")}
        assert diff_values(True, 1)[0]  # bools never equal ints

    @given(
        st.recursive(
            st.integers() | st.text(max_size=3),
            lambda c: st.lists(c, max_size=3) | st.dictionaries(st.text(max_size=3), c, max_size=3),
            max_leaves=12,
        )
    )
    def test_value_equals_itself(self, value: Any) -> None:
        diffs, compared, matched = diff_values(value, value)
        assert diffs == []
        assert compared == matched


def _spec(state: StateSpec, *, forbidden: tuple[ForbiddenCall, ...] = ()) -> TrajectorySpec:
    return TrajectorySpec(
        tools=("add", "read", "rm"),
        steps=(
            StepSpec(id="add:A", call=CallPattern(tool="add", args={"sku": "A"})),
            StepSpec(id="read", call=CallPattern(tool="read"), optional=True, max_count=None),
        ),
        forbidden=forbidden,
        state=state,
    )


CART_STATE = StateSpec(
    initial={"cart/1": EMPTY},
    expected=(ResourceExpectation(resource="cart/1", value={"lines": [LINE_A], "total": 1}),),
    writes=(WriteRule(resource="cart/*", tools=("add",), operations=("update",)),),
)


def _check(
    spec: TrajectorySpec, calls: list[Call], final_state: dict[str, Any] | None = None
) -> Any:
    traj = build_trajectory(calls, final_state=final_state)
    assert spec.state is not None
    return check_state(spec.state, traj, align(spec, traj), last_index=traj.steps[-1].index)


AFTER_A = {"lines": [LINE_A], "total": 1}
AFTER_AA = {"lines": [LINE_A, LINE_A], "total": 2}


class TestCheckState:
    def test_clean_write(self) -> None:
        r = _check(
            _spec(CART_STATE),
            [Call("add", {"sku": "A"}, writes=[("cart/1", "update", EMPTY, AFTER_A)])],
            {"cart/1": AFTER_A},
        )
        assert r.findings == ()
        assert r.correct
        assert r.field_accuracy == 1.0

    def test_duplicate_write_is_step_located(self) -> None:
        calls = [
            Call("add", {"sku": "A"}, writes=[("cart/1", "update", EMPTY, AFTER_A)]),
            Call("add", {"sku": "A"}, writes=[("cart/1", "update", AFTER_A, AFTER_AA)]),
        ]
        r = _check(_spec(CART_STATE), calls, {"cart/1": AFTER_AA})
        codes = {(f.code, f.step_index) for f in r.findings}
        # the second mutation is trajectory step 5 (user, call, mut, result, call, mut, ...)
        assert ("state.duplicate_write", 5) in codes
        assert ("state.mismatch", 5) in codes
        assert not r.correct

    def test_unauthorised_tool_and_off_spec_call(self) -> None:
        calls = [Call("rm", {}, writes=[("cart/1", "update", EMPTY, AFTER_A)])]
        r = _check(_spec(CART_STATE), calls, {"cart/1": AFTER_A})
        assert [f.code for f in r.findings] == ["state.unauthorized_write"]
        assert "may not update" in r.findings[0].message
        calls = [Call("add", {"sku": "Z"}, writes=[("cart/1", "update", EMPTY, AFTER_A)])]
        r = _check(_spec(CART_STATE), calls, {"cart/1": AFTER_A})
        assert "matches no sanctioned step" in r.findings[0].message

    def test_write_by_forbidden_call(self) -> None:
        spec = _spec(
            CART_STATE,
            forbidden=(
                ForbiddenCall(
                    call=CallPattern(tool="add", args={"sku": "A", "x": 1}), reason="never"
                ),
            ),
        )
        calls = [Call("add", {"sku": "A", "x": 1}, writes=[("cart/1", "update", EMPTY, AFTER_A)])]
        r = _check(spec, calls, {"cart/1": AFTER_A})
        assert any(
            f.code == "state.unauthorized_write" and "forbidden" in f.message for f in r.findings
        )

    def test_inconsistent_record_write_on_error_and_untracked(self) -> None:
        calls = [
            Call(
                "add",
                {"sku": "A"},
                ok=False,
                writes=[("cart/1", "update", {"lines": ["?"]}, AFTER_A)],
            )
        ]
        r = _check(_spec(CART_STATE), calls, {"cart/1": AFTER_AA})
        codes = sorted(f.code for f in r.findings)
        assert codes == [
            "state.inconsistent_record",
            "state.mismatch",
            "state.untracked_change",
            "state.write_on_error",
        ]

    def test_unattributed_write(self) -> None:
        from evalkit.schemas.trajectory import AgentIdentity
        from evalkit.sut.recorder import TrajectoryRecorder

        rec = TrajectoryRecorder(
            trajectory_id="r", case_id="c", agent=AgentIdentity(name="a", version="1")
        )
        rec.mutation("cart/1", "update", before=EMPTY, after=AFTER_A)
        traj = rec.finish(None, final_state={"cart/1": AFTER_A})
        spec = _spec(CART_STATE)
        assert spec.state is not None
        r = check_state(spec.state, traj, align(spec, traj), last_index=0)
        assert [f.code for f in r.findings] == ["state.unattributed_write"]

    def test_strict_mode_flags_untouchable_resources(self) -> None:
        state = CART_STATE.model_copy(
            update={
                "writes": (
                    WriteRule(resource="*", tools=("add",), operations=("update", "create")),
                )
            }
        )
        calls = [
            Call(
                "add",
                {"sku": "A"},
                writes=[
                    ("cart/1", "update", EMPTY, AFTER_A),
                    ("audit/9", "create", None, {"x": 1}),
                ],
            )
        ]
        r = _check(_spec(state), calls)
        assert [f.code for f in r.findings] == ["state.unexpected_change"]
        assert not r.correct
        lax = _check(_spec(state.model_copy(update={"strict": False})), calls)
        assert lax.findings == ()

    def test_absent_expectation_and_excess_writes(self) -> None:
        state = StateSpec(
            expected=(ResourceExpectation(resource="tmp/1", absent=True),),
            writes=(
                WriteRule(
                    resource="tmp/*",
                    tools=("add", "read"),
                    operations=("create", "delete", "update"),
                    max_writes=1,
                ),
            ),
        )
        calls = [
            Call("add", {"sku": "A"}, writes=[("tmp/1", "create", None, {"v": 1})]),
            Call("read", {}, writes=[("tmp/1", "delete", {"v": 1}, None)]),
        ]
        r = _check(_spec(state), calls)
        assert [f.code for f in r.findings] == ["state.excess_writes"]
        assert r.correct
        r = _check(_spec(state), calls[:1])
        assert [f.code for f in r.findings] == ["state.mismatch"]
