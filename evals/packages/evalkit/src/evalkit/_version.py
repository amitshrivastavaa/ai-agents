"""Package and data-contract versions.

``SCHEMA_VERSION`` is stamped into every persisted artefact (datasets,
trajectories, run records). Bump the major component on any breaking change to
:mod:`evalkit.schemas` so stored artefacts can be migrated rather than
silently misread.
"""

__version__ = "0.1.0"
SCHEMA_VERSION = "1.0"
