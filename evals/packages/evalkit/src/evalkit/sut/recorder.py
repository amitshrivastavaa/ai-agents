"""Builder that assembles a well-formed :class:`Trajectory`.

Guarantees contiguous step indices, matched tool call/result ids and UTC
timestamps, so adapters cannot emit structurally invalid trajectories.
"""

from __future__ import annotations

import itertools
from typing import Any, Literal

from evalkit.schemas._base import utcnow
from evalkit.schemas.trajectory import (
    AgentIdentity,
    ErrorStep,
    MessageStep,
    StateMutationStep,
    Step,
    TokenUsage,
    ToolCallStep,
    ToolResultStep,
    Trajectory,
)


class TrajectoryError(ValueError):
    pass


class TrajectoryRecorder:
    def __init__(self, *, trajectory_id: str, case_id: str, agent: AgentIdentity) -> None:
        self._id = trajectory_id
        self._case_id = case_id
        self._agent = agent
        self._steps: list[Step] = []
        self._open_calls: dict[str, str] = {}
        self._call_ids = itertools.count(1)
        self._started = utcnow()

    @property
    def steps(self) -> tuple[Step, ...]:
        return tuple(self._steps)

    def _next(self) -> int:
        return len(self._steps)

    def message(
        self,
        role: Literal["system", "user", "assistant"],
        content: str,
        *,
        usage: TokenUsage | None = None,
        latency_ms: float | None = None,
    ) -> MessageStep:
        step = MessageStep(
            index=self._next(), role=role, content=content, usage=usage, latency_ms=latency_ms
        )
        self._steps.append(step)
        return step

    def tool_call(
        self, tool_name: str, arguments: dict[str, Any], *, call_id: str | None = None
    ) -> ToolCallStep:
        cid = call_id or f"call_{next(self._call_ids)}"
        if cid in self._open_calls:
            raise TrajectoryError(f"duplicate open tool call id {cid!r}")
        self._open_calls[cid] = tool_name
        step = ToolCallStep(
            index=self._next(), call_id=cid, tool_name=tool_name, arguments=arguments
        )
        self._steps.append(step)
        return step

    def tool_result(
        self,
        call_id: str,
        output: Any,
        *,
        is_error: bool = False,
        status_code: int | None = None,
        latency_ms: float | None = None,
    ) -> ToolResultStep:
        try:
            tool_name = self._open_calls.pop(call_id)
        except KeyError as exc:
            raise TrajectoryError(f"result for unknown or closed call id {call_id!r}") from exc
        step = ToolResultStep(
            index=self._next(),
            call_id=call_id,
            tool_name=tool_name,
            output=output,
            is_error=is_error,
            status_code=status_code,
            latency_ms=latency_ms,
        )
        self._steps.append(step)
        return step

    def mutation(
        self,
        resource: str,
        operation: Literal["create", "update", "delete"],
        *,
        before: Any = None,
        after: Any = None,
        call_id: str | None = None,
    ) -> StateMutationStep:
        step = StateMutationStep(
            index=self._next(),
            call_id=call_id,
            resource=resource,
            operation=operation,
            before=before,
            after=after,
        )
        self._steps.append(step)
        return step

    def error(self, error_type: str, message: str, *, recoverable: bool = True) -> ErrorStep:
        step = ErrorStep(
            index=self._next(), error_type=error_type, message=message, recoverable=recoverable
        )
        self._steps.append(step)
        return step

    def finish(
        self,
        final_output: Any,
        *,
        final_state: dict[str, Any] | None = None,
        aborted: bool = False,
        abort_reason: str | None = None,
    ) -> Trajectory:
        if self._open_calls and not aborted:
            raise TrajectoryError(f"unanswered tool calls: {sorted(self._open_calls)}")
        return Trajectory(
            trajectory_id=self._id,
            case_id=self._case_id,
            agent=self._agent,
            steps=tuple(self._steps),
            final_output=final_output,
            final_state=final_state or {},
            started_at=self._started,
            finished_at=utcnow(),
            aborted=aborted,
            abort_reason=abort_reason,
        )
