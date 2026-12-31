"""evalkit — the shared core of the Agent Eval Platform.

Every eval project (golden datasets, trajectory grading, judge panels, chaos
testing, ...) speaks the same vocabulary defined here:

* :mod:`evalkit.schemas`   — canonical, versioned data contracts
  (cases, trajectories, grades, runs).
* :mod:`evalkit.providers` — provider-neutral LLM interface with cost
  accounting (Anthropic first-party; deterministic fake for offline tests).
* :mod:`evalkit.sut`       — the "system under test" protocol every agent
  adapter implements.
* :mod:`evalkit.storage`   — run/result persistence (SQLite by default,
  Postgres via ``EVALKIT_DATABASE_URL``).
* :mod:`evalkit.stats`     — confidence intervals and significance tests so
  scores are reported as estimates, never as bare point values.
* :mod:`evalkit.registry`  — the catalogue of the 12 eval projects, consumed
  by the API and UI.
"""

from evalkit._version import SCHEMA_VERSION, __version__

__all__ = ["SCHEMA_VERSION", "__version__"]
