"""Builders for synthetic replay results, and the packaged golden store."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from evalkit.config import get_settings
from evalkit.schemas.grade import Severity, Verdict
from regression_gate.golden import GoldenStore, load_golden
from regression_gate.replay import FindingRef, ReplayOutcome, ReplayResult

NOW = datetime(2026, 12, 14, tzinfo=UTC)


def outcome(
    case_id: str,
    *,
    passed: bool = True,
    tool_ok: bool = True,
    status: str = "ok",
    tags: tuple[str, ...] = (),
    pack: str = "procurement",
    digest: str | None = None,
    answer: bool | None = None,
    state: bool | None = None,
    flaky: bool = False,
    error: str | None = None,
) -> ReplayOutcome:
    findings: list[FindingRef] = []
    if not tool_ok:
        findings.append(FindingRef(code="tool.missing_required", severity=Severity.CRITICAL))
    if not passed and tool_ok:
        findings.append(FindingRef(code="state.mismatch", severity=Severity.CRITICAL))
    return ReplayOutcome(
        case_id=case_id,
        pack=pack,
        stratum=f"{pack}/easy",
        tags=tags,
        status=status,  # type: ignore[arg-type]
        verdict=Verdict.PASS if passed and status == "ok" else Verdict.FAIL,
        answer_correct=passed if answer is None else answer,
        state_correct=state,
        step_recall=1.0 if tool_ok else 0.5,
        step_precision=1.0,
        findings=tuple(findings),
        digest=digest or (f"{case_id}-ok" if passed and tool_ok else f"{case_id}-bad"),
        flaky=flaky,
        error=error,
    )


def result(
    outcomes: Iterable[ReplayOutcome], *, kind: str = "replay", fingerprint: str = "f" * 16
) -> ReplayResult:
    return ReplayResult(
        kind=kind,  # type: ignore[arg-type]
        label=kind,
        golden="test",
        golden_fingerprint=fingerprint,
        suite="trajectory-suite@1.0.0",
        suite_fingerprint="s" * 16,
        driver="scripted:reference",
        grader="trajectory@1.0",
        strict=False,
        agent_versions={"procurement": "src-a"},
        prompt_versions={"procurement": "p-a"},
        created_at=NOW,
        outcomes=tuple(outcomes),
    )


def baseline(n: int, **kw: object) -> ReplayResult:
    return result([outcome(f"c{i:03d}", **kw) for i in range(n)], kind="golden")  # type: ignore[arg-type]


@pytest.fixture(scope="session")
def golden() -> GoldenStore:
    return load_golden()


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """An isolated ``EVALKIT_DATA_DIR`` for tests that save checks."""
    root = tmp_path / "data"
    monkeypatch.setenv("EVALKIT_DATA_DIR", str(root))
    monkeypatch.setenv("EVALKIT_LOG_LEVEL", "WARNING")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    get_settings.cache_clear()
    yield root
    get_settings.cache_clear()
