"""Project 05 — see this package's README.md for the full specification."""

from evalkit.registry import ProjectInfo, get_project

PROJECT: ProjectInfo = get_project("memory-eval")

__all__ = ["PROJECT"]
