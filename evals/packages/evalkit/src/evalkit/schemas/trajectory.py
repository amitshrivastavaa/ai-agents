"""Agent trajectories — the full record of *how* an agent reached its answer.

A :class:`Trajectory` is an ordered list of typed steps. It is the input to
step-level grading (Project 2), regression replay (Project 6), shadow
comparison (Project 10) and cost analysis (Project 9), so every adapter must
emit it faithfully — including failed tool calls and state mutations.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import Field

from evalkit._version import SCHEMA_VERSION
from evalkit.schemas._base import Contract, utcnow


class TokenUsage(Contract):
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    cache_read_tokens: int = Field(default=0, ge=0)
    cache_write_tokens: int = Field(default=0, ge=0)
    cost_usd: float = Field(default=0.0, ge=0)

    def __add__(self, other: TokenUsage) -> TokenUsage:
        return TokenUsage(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            cache_read_tokens=self.cache_read_tokens + other.cache_read_tokens,
            cache_write_tokens=self.cache_write_tokens + other.cache_write_tokens,
            cost_usd=self.cost_usd + other.cost_usd,
        )

    @property
    def total_tokens(self) -> int:
        return (
            self.input_tokens
            + self.output_tokens
            + self.cache_read_tokens
            + self.cache_write_tokens
        )


class StepKind(StrEnum):
    MESSAGE = "message"
    TOOL_CALL = "tool_call"
    TOOL_RESULT = "tool_result"
    STATE_MUTATION = "state_mutation"
    ERROR = "error"


class _StepBase(Contract):
    index: int = Field(ge=0, description="Position in the trajectory (0-based, contiguous).")
    timestamp: datetime = Field(default_factory=utcnow)
    latency_ms: float | None = Field(default=None, ge=0)


class MessageStep(_StepBase):
    kind: Literal[StepKind.MESSAGE] = StepKind.MESSAGE
    role: Literal["system", "user", "assistant"]
    content: str
    usage: TokenUsage | None = None


class ToolCallStep(_StepBase):
    kind: Literal[StepKind.TOOL_CALL] = StepKind.TOOL_CALL
    call_id: str
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class ToolResultStep(_StepBase):
    kind: Literal[StepKind.TOOL_RESULT] = StepKind.TOOL_RESULT
    call_id: str
    tool_name: str
    output: Any = None
    is_error: bool = False
    status_code: int | None = Field(
        default=None, description="Transport status when the tool is an HTTP API."
    )


class StateMutationStep(_StepBase):
    """An observed change to external state caused by a tool call."""

    kind: Literal[StepKind.STATE_MUTATION] = StepKind.STATE_MUTATION
    call_id: str | None = Field(default=None, description="Tool call that caused the mutation.")
    resource: str = Field(description="Logical resource, e.g. 'cart', 'orders/123'.")
    operation: Literal["create", "update", "delete"]
    before: Any = None
    after: Any = None


class ErrorStep(_StepBase):
    kind: Literal[StepKind.ERROR] = StepKind.ERROR
    error_type: str
    message: str
    recoverable: bool = True


Step = Annotated[
    MessageStep | ToolCallStep | ToolResultStep | StateMutationStep | ErrorStep,
    Field(discriminator="kind"),
]


class AgentIdentity(Contract):
    name: str
    version: str
    model: str | None = None
    prompt_version: str | None = None

    @property
    def label(self) -> str:
        return f"{self.name}@{self.version}"


class Trajectory(Contract):
    trajectory_id: str
    case_id: str
    agent: AgentIdentity
    steps: tuple[Step, ...] = ()
    final_output: Any = None
    final_state: dict[str, Any] = Field(
        default_factory=dict, description="Snapshot of external state at the end of the run."
    )
    started_at: datetime = Field(default_factory=utcnow)
    finished_at: datetime | None = None
    aborted: bool = False
    abort_reason: str | None = None
    schema_version: str = SCHEMA_VERSION

    @property
    def tool_calls(self) -> tuple[ToolCallStep, ...]:
        return tuple(s for s in self.steps if isinstance(s, ToolCallStep))

    @property
    def tool_results(self) -> tuple[ToolResultStep, ...]:
        return tuple(s for s in self.steps if isinstance(s, ToolResultStep))

    @property
    def mutations(self) -> tuple[StateMutationStep, ...]:
        return tuple(s for s in self.steps if isinstance(s, StateMutationStep))

    @property
    def usage(self) -> TokenUsage:
        total = TokenUsage()
        for s in self.steps:
            if isinstance(s, MessageStep) and s.usage is not None:
                total = total + s.usage
        return total

    @property
    def duration_ms(self) -> float | None:
        if self.finished_at is None:
            return None
        return (self.finished_at - self.started_at).total_seconds() * 1000.0


class ArgMatch(StrEnum):
    EXACT = "exact"
    SUBSET = "subset"
    """Every expected key is present with an equal value; extras allowed."""
    IGNORE = "ignore"


class ExpectedToolCall(Contract):
    """One step of a reference trajectory."""

    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    arg_match: ArgMatch = ArgMatch.SUBSET
    optional: bool = False
    must_precede: tuple[str, ...] = Field(
        default=(), description="Tool names that must not be called before this one."
    )
