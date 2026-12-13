"""Project 03 — see this package's README.md for the full specification."""

from evalkit.registry import ProjectInfo, get_project

PROJECT: ProjectInfo = get_project("judge-panel")

__all__ = ["PROJECT"]
