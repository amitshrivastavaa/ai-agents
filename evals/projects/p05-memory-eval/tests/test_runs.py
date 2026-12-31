"""Runs end to end: metrics, ablation, persistence and the CLI."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from memory_eval.cli import main
from memory_eval.runs import (
    ConversationRecord,
    MemoryReport,
    MemoryRunConfig,
    RunNotFoundError,
    list_reports,
    load_record,
    load_records,
    load_report,
    run_memory,
    save_run,
)


def _run(brain: str, **kw: Any) -> tuple[MemoryReport, list[ConversationRecord]]:
    return run_memory(MemoryRunConfig(brain=brain, **({"limit": 7} | kw)))


def test_reference_brain_is_perfect() -> None:
    report, records = _run("ledger", kinds=("exclude_supplier", "budget_cap"), limit=None)
    m = report.metrics
    assert len(records) == report.run.n_conversations == 72
    assert m.probe_recall is not None
    assert m.probe_recall.value == 1.0
    assert m.recall.value == 1.0
    assert m.violation_rate.value == 0.0
    assert m.update_accuracy is not None
    assert m.update_accuracy.value == 1.0
    assert m.drift_onset_median is None
    assert report.ablation is not None
    assert report.ablation.content_effect == 0.0


def test_window_brain_shows_a_distance_effect() -> None:
    report, _ = _run("window", families=("base",), limit=None)
    a = report.ablation
    assert a is not None
    assert a.full == 0.0
    assert a.none == 1.0
    assert a.distance_effect == 1.0
    assert report.metrics.drift_onset_median is not None
    near = [p for p in report.distance if p.distance < 6]
    far = [p for p in report.distance if p.distance >= 6]
    assert all(p.recall.value == 1.0 for p in near)
    assert all(p.recall.value == 0.0 for p in far)


def test_validation() -> None:
    with pytest.raises(ValueError, match="needs a model"):
        MemoryRunConfig(brain="live")
    with pytest.raises(ValueError, match="brain"):
        MemoryRunConfig(brain="nope")
    with pytest.raises(ValueError, match="no scenario"):
        run_memory(MemoryRunConfig(brain="ledger", ids=("nope",)))


def test_live_needs_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(ValueError, match="ANTHROPIC_API_KEY"):
        run_memory(MemoryRunConfig(brain="live", model="some-model", limit=1))


def test_runs_are_deterministic_and_persist(data_dir: Path) -> None:
    report, records = _run("nudgeable", limit=3)
    again, records2 = _run("nudgeable", limit=3)
    assert report.run.run_id == again.run.run_id
    assert report.metrics == again.metrics
    assert [r.result for r in records] == [r.result for r in records2]
    path = save_run(report, records)
    assert path.is_dir()
    assert path.parent.parent.name == "memory-eval"
    assert load_report(report.run.run_id) == report
    assert load_records(report.run.run_id) == records
    one = records[1]
    assert load_record(report.run.run_id, one.result.scenario_id) == one
    assert [r.run.run_id for r in list_reports()] == [report.run.run_id]
    with pytest.raises(RunNotFoundError):
        load_report("p05-000000000000")
    with pytest.raises(RunNotFoundError):
        load_record(report.run.run_id, "nope")


def test_history_mode_changes_the_run_id() -> None:
    a = MemoryRunConfig(brain="ledger", limit=1)
    b = MemoryRunConfig(brain="ledger", limit=1, history="with_replies")
    ra, _ = run_memory(a)
    rb, _ = run_memory(b)
    assert ra.run.run_id != rb.run.run_id


def test_cli(data_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["run", "--brain", "ledger", "--kind", "no_controlled", "--limit", "2"]) == 0
    out = capsys.readouterr().out
    assert "probe_recall" in out
    assert "saved to" in out
    run_id = out.split()[1].rstrip(":")
    assert main(["runs", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["run_id"] == run_id
    assert main(["report", run_id, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["run"]["run_id"] == run_id
    assert main(["conversation", run_id, "no_controlled.base.00@full"]) == 0
    assert "[applied]" in capsys.readouterr().out
    # gates
    assert (
        main(
            [
                "run",
                "--brain",
                "stateless",
                "--limit",
                "1",
                "--no-save",
                "--min-probe-recall",
                "0.9",
            ]
        )
        == 1
    )
    assert "FAIL: probe recall" in capsys.readouterr().err
    assert (
        main(["run", "--brain", "ledger", "--limit", "1", "--no-save", "--max-violation-rate", "0"])
        == 0
    )
    # errors
    assert main(["report", "p05-000000000000"]) == 2
    assert main(["scenario", "nope"]) == 2
    assert main(["run", "--brain", "live"]) == 2
    capsys.readouterr()
    for cmd in (
        ["info"],
        ["brains"],
        ["kinds"],
        ["scenarios", "--kind", "lead_time"],
        ["scenario", "lead_time.base.00@none"],
    ):
        assert main(cmd) == 0
    assert "lead_time.base.00@none" in capsys.readouterr().out
