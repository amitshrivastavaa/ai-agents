from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from evalkit.schemas import AnswerType, EvalCase, Expected, Provenance, Strata
from evalkit.schemas.trajectory import AgentIdentity, Trajectory
from evalkit.sut.recorder import TrajectoryRecorder
from trajectory_grader.grader import SPEC_KEY
from trajectory_grader.spec import TrajectorySpec


@dataclass
class Call:
    """One scripted tool call for :func:`build_trajectory`."""

    tool: str
    args: dict[str, Any] = field(default_factory=dict)
    ok: bool = True
    output: Any = None
    writes: Sequence[tuple[str, str, Any, Any]] = ()
    """(resource, operation, before, after) mutations caused by the call."""


def build_trajectory(
    calls: Sequence[Call],
    *,
    final_output: Any = None,
    final_state: dict[str, Any] | None = None,
    reply: str = "done",
    aborted: bool = False,
) -> Trajectory:
    rec = TrajectoryRecorder(
        trajectory_id="run:case",
        case_id="case.test.0001",
        agent=AgentIdentity(name="t", version="1"),
    )
    rec.message("user", "please")
    for c in calls:
        step = rec.tool_call(c.tool, c.args)
        for resource, op, before, after in c.writes:
            rec.mutation(resource, op, before=before, after=after, call_id=step.call_id)  # type: ignore[arg-type]
        output = c.output if c.output is not None else {"ok": c.ok}
        rec.tool_result(step.call_id, output, is_error=not c.ok)
    rec.message("assistant", reply)
    return rec.finish(
        final_output,
        final_state=final_state,
        aborted=aborted,
        abort_reason="x" if aborted else None,
    )


def make_case(
    spec: TrajectorySpec | None,
    *,
    answer: Any = "ok",
    answer_type: AnswerType = AnswerType.EXACT,
    **expected: Any,
) -> EvalCase:
    context = {SPEC_KEY: spec.model_dump(mode="json")} if spec is not None else {}
    if answer_type is AnswerType.FREEFORM:
        exp = Expected(answer_type=answer_type, rubric="anything", **expected)
    else:
        exp = Expected(answer_type=answer_type, answer=answer, **expected)
    return EvalCase(
        id="case.test.0001",
        input="please",
        context=context,
        expected=exp,
        strata=Strata(category="test"),
        provenance=Provenance(source="test"),
    )
