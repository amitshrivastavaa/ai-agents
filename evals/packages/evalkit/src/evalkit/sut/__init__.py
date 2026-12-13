"""System-under-test (SUT) protocol and trajectory recording.

Every agent the platform evaluates — the procurement agents in this repo, a
reference agent, a third-party framework — is wrapped in an adapter that
implements :class:`AgentUnderTest` and emits a :class:`Trajectory` via
:class:`TrajectoryRecorder`.
"""

from evalkit.sut.protocol import AgentUnderTest, RunContext
from evalkit.sut.recorder import TrajectoryRecorder

__all__ = ["AgentUnderTest", "RunContext", "TrajectoryRecorder"]
