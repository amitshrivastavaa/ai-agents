"""Shared fixtures for Project 01 tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from golden_dataset.builder import BuildResult, build
from golden_dataset.config import BuildConfig
from golden_dataset.repository import DatasetRepository, LoadedDataset

REPO_ROOT = Path(__file__).resolve().parents[4]


@pytest.fixture(scope="session")
def refs_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A self-contained repository root with a small reference corpus."""
    root = tmp_path_factory.mktemp("repo")
    (root / "refs").mkdir()
    (root / "refs" / "agent.md").write_text(
        "The procurement agent reads purchase orders and checks them against the formulary. "
        "It never approves a controlled substance without a matching DEA registration on file.\n"
    )
    return root


def small_config(**overrides: object) -> BuildConfig:
    base: dict[str, object] = {
        "name": "unit-golden",
        "size": 60,
        "min_per_stratum": 3,
        "min_holdout": 10,
        "reference_globs": ("refs/*.md",),
    }
    base.update(overrides)
    return BuildConfig.model_validate(base)


@pytest.fixture(scope="session")
def small_build(refs_root: Path) -> BuildResult:
    return build(small_config(), repo_root=refs_root)


@pytest.fixture(scope="session")
def release() -> LoadedDataset:
    """The committed 500-case release, loaded with full integrity verification."""
    return DatasetRepository(None).load("procurement-golden", "1.0.0")
