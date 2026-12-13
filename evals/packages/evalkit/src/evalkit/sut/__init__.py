"""System-under-test (SUT) protocol and trajectory recording.

Every agent the platform evaluates — the procurement agents in this repo, a
reference agent, a third-party framework — is wrapped in an adapter that
implements :class:`AgentUnderTest` and emits a :class:`Trajectory` via
:class:`TrajectoryRecorder`.
"""

from evalkit.sut.model_agent import ModelAgent, answer_schema
from evalkit.sut.protocol import AgentUnderTest, RunContext
from evalkit.sut.recorder import TrajectoryRecorder
from evalkit.sut.reference import NoisyOracleAgent, OracleAgent, corrupt_answer

__all__ = [
    "AgentUnderTest",
    "ModelAgent",
    "NoisyOracleAgent",
    "OracleAgent",
    "RunContext",
    "TrajectoryRecorder",
    "answer_schema",
    "corrupt_answer",
]
