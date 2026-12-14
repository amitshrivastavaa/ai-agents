"""Task packs: per-agent case generators, oracles and trajectory specs.

Each pack targets one of the repository's agents and derives everything —
the expected answer, the expected end state and the trajectory spec — from
the same fixture data the agent's tools read, so a pack can be regenerated
and checked whenever the agent changes (see :mod:`trajectory_grader.suite`).
"""

from trajectory_grader.packs import compliance, procurement

PACKS = (compliance.PACK, procurement.PACK)

__all__ = ["PACKS", "compliance", "procurement"]
