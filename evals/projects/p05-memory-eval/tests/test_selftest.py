"""The self-test: brains with known defects score exactly as predicted."""

from __future__ import annotations

from pathlib import Path

from memory_eval.brains import BRAINS
from memory_eval.selftest import load_selftest, run_selftest, save_selftest


def test_selftest_passes_on_a_slice(data_dir: Path) -> None:
    report = run_selftest(limit=12)
    assert {b.brain for b in report.brains} == set(BRAINS)
    failing = {
        b.brain: (b.disagreements, [s for s in b.signatures if not s.passed])
        for b in report.brains
        if not b.passed
    }
    assert not failing
    assert report.passed
    assert report.deterministic
    assert all(b.agreed == b.opportunities > 0 for b in report.brains)
    assert load_selftest() is None
    save_selftest(report)
    assert load_selftest() == report
