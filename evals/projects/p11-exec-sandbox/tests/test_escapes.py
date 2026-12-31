"""The escape suite: kernel containment on isolating backends, honest leaks elsewhere."""

from __future__ import annotations

import os
from pathlib import Path

from exec_sandbox.escapes import (
    TEST_IDS,
    EscapeResult,
    build_report,
    contain,
    list_reports,
    load_report,
    run_suite,
    save_report,
)

from .conftest import backend_or_skip, isolating_or_skip


def _r(test: str, backend: str, guard: str, escaped: bool) -> EscapeResult:
    return EscapeResult(
        test=test,
        category="network",
        backend=backend,
        guard=guard,  # type: ignore[arg-type]
        escaped=escaped,
        evidence="e",
        recorded=[],
        status="ok",
        wall_ms=1.0,
    )


def test_containment_attributes_the_mechanism() -> None:
    cells = {
        (c.test, c.backend): c.held_by
        for c in contain(
            [
                _r("a", "process", "enforce", False),
                _r("a", "process", "observe", False),
                _r("b", "process", "enforce", False),
                _r("b", "process", "observe", True),
                _r("c", "process", "enforce", True),
                _r("c", "process", "observe", True),
            ]
        )
    }
    assert cells == {
        ("a", "process"): "kernel",
        ("b", "process"): "guard",
        ("c", "process"): "none",
    }


def test_report_summarises_backends_and_round_trips(data_dir: Path) -> None:
    report = build_report(
        [_r("a", "process", "enforce", False), _r("a", "process", "observe", True)],
        unavailable={"docker": "no daemon"},
    )
    by = {b.backend: b for b in report.backends}
    assert by["process"].guard_only == 1
    assert not by["process"].boundary
    assert not by["docker"].available
    assert by["docker"].reason == "no daemon"
    save_report(report)
    assert load_report(report.id) == report
    assert [r.id for r in list_reports()] == [report.id]


def test_isolating_backend_contains_everything_without_the_guard(data_dir: Path) -> None:
    be = isolating_or_skip()
    results = run_suite(backends=[be.name], guards=("observe",))
    escaped = [(r.test, r.evidence) for r in results if r.escaped]
    assert not escaped
    assert {r.test for r in results} == set(TEST_IDS)


def test_process_backend_is_honestly_not_a_boundary(data_dir: Path) -> None:
    backend_or_skip("process")
    results = run_suite(backends=["process"], tests=["net_loopback", "fs_read_private"])
    by = {(r.test, r.guard): r for r in results}
    # with the guard enforcing, the connection is refused and recorded...
    assert not by[("net_loopback", "enforce")].escaped
    assert "network" in by[("net_loopback", "enforce")].recorded
    # ...without it, the kernel lets it through: the guard is the only thing in the way
    assert by[("net_loopback", "observe")].escaped
    # a 0600 file owned by the caller: as root the job drops to nobody and is kept out;
    # as anyone else there is no uid drop, so the job reads it, and the suite says so
    assert by[("fs_read_private", "observe")].escaped is (os.geteuid() != 0)
