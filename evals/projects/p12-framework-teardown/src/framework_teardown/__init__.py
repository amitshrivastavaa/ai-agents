"""Project 12 — see this package's README.md for the full specification.

``PROJECT`` is loaded lazily: ``framework_teardown.probekit`` must stay importable in a
framework's own environment, where evalkit is not installed.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from evalkit.registry import ProjectInfo

    PROJECT: ProjectInfo

__all__ = ["PROJECT"]


def __getattr__(name: str) -> Any:
    if name == "PROJECT":
        from evalkit.registry import get_project

        return get_project("framework-teardown")
    raise AttributeError(name)
