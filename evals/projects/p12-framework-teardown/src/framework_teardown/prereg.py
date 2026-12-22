"""The pre-registration: where it is, what it hashed to when committed, and whether it
still does.

``EXPECTED_SHA256`` and ``PREREG_COMMIT`` were recorded *after* the plan was committed
(commit 73c1cf6, before any confirmatory run). Every study stores the check's result,
and a report whose plan no longer matches is marked as deviating.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from evalkit.schemas import Contract

PREREG_PATH = Path(__file__).resolve().parents[2] / "PREREGISTRATION.md"
# The plan as it appears in the repository, for display (never an absolute path).
DISPLAY_PATH = "projects/p12-framework-teardown/PREREGISTRATION.md"
EXPECTED_SHA256 = "4ae488cc6f8321fa5c7fb633bf98bfe62ebf63ffb4aa1e34cc1dcf8a00a3fed6"
PREREG_COMMIT = "73c1cf6173df362275376f921f8461375a308322"
PREREG_COMMITTED_AT = "2026-12-22T10:21:24+00:00"


class PreregStatus(Contract):
    path: str
    sha256: str | None
    expected_sha256: str
    matches: bool
    commit: str
    committed_at: str
    git_confirms_commit: bool | None
    """Whether git shows the plan at that commit with this content (None: no git here)."""
    text: str | None = None


def _git_blob_matches(path: Path) -> bool | None:
    git = shutil.which("git")
    if git is None:
        return None
    try:
        root = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [git, "-C", str(path.parent), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        ).stdout.strip()
        rel = path.resolve().relative_to(Path(root).resolve())
        blob = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [git, "-C", root, "show", f"{PREREG_COMMIT}:{rel.as_posix()}"],
            capture_output=True,
            check=True,
            timeout=10,
        ).stdout
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return hashlib.sha256(blob).hexdigest() == EXPECTED_SHA256


def check(include_text: bool = False) -> PreregStatus:
    if not PREREG_PATH.exists():
        return PreregStatus(
            path=DISPLAY_PATH,
            sha256=None,
            expected_sha256=EXPECTED_SHA256,
            matches=False,
            commit=PREREG_COMMIT,
            committed_at=PREREG_COMMITTED_AT,
            git_confirms_commit=None,
        )
    data = PREREG_PATH.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    return PreregStatus(
        path=DISPLAY_PATH,
        sha256=digest,
        expected_sha256=EXPECTED_SHA256,
        matches=digest == EXPECTED_SHA256,
        commit=PREREG_COMMIT,
        committed_at=PREREG_COMMITTED_AT,
        git_confirms_commit=_git_blob_matches(PREREG_PATH),
        text=data.decode() if include_text else None,
    )


def ran_after_preregistration(when: datetime) -> bool:
    return when >= datetime.fromisoformat(PREREG_COMMITTED_AT)
