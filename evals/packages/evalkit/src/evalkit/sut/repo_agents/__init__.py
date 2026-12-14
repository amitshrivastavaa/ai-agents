"""Adapters for this repository's procurement agents (the platform's systems under test).

Each adapter runs the agent's real prompt, tools, tool loop and output parsing
with a harness-supplied model client — live, or a scripted policy — and
records a :class:`~evalkit.schemas.trajectory.Trajectory` through the
instrumentation in :mod:`evalkit.sut.instrument`.
"""

from evalkit.sut.repo_agents._loader import (
    AgentsNotFoundError,
    agents_root,
    import_agent_module,
    source_digest,
)

__all__ = ["AgentsNotFoundError", "agents_root", "import_agent_module", "source_digest"]
