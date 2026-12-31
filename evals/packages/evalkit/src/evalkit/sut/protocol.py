"""The contract between the eval harness and an agent."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from evalkit.schemas.case import EvalCase
from evalkit.schemas.trajectory import AgentIdentity, Trajectory


@dataclass(frozen=True, slots=True)
class RunContext:
    """Per-run inputs the harness supplies to an agent.

    ``tool_overrides`` lets a harness interpose on tools — the chaos harness
    (Project 4) routes calls through a fault-injecting mock; the sandbox
    (Project 11) routes code execution into an isolated container.
    """

    run_id: str
    seed: int
    timeout_s: float = 300.0
    max_steps: int = 50
    tool_overrides: dict[str, Any] = field(default_factory=dict)
    tags: dict[str, str] = field(default_factory=dict)


@runtime_checkable
class AgentUnderTest(Protocol):
    @property
    def identity(self) -> AgentIdentity: ...

    async def run(self, case: EvalCase, ctx: RunContext) -> Trajectory:
        """Execute ``case`` and return the complete trajectory.

        Implementations must not raise for agent-level failures (bad tool
        calls, wrong answers, refusals) — those are *data* and belong in the
        trajectory. Raise only for harness/infra failures.
        """
        ...
