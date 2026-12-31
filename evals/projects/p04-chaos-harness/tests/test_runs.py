"""Runs: aggregation, persistence, reproducibility; the self-test; the CLI."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from chaos_harness.cli import main
from chaos_harness.runs import (
    ChaosRunConfig,
    RunNotFoundError,
    list_reports,
    load_record,
    load_records,
    load_report,
    run_chaos,
    save_run,
)
from chaos_harness.selftest import Expectation, _judge, run_selftest, sample_cases
from evalkit.schemas.case import Dataset


def run(config: ChaosRunConfig, suite: Dataset):  # type: ignore[no-untyped-def]
    return asyncio.run(run_chaos(config, dataset=suite))


def test_run_metrics_and_persistence(suite: Dataset, data_dir: Path) -> None:
    config = ChaosRunConfig(profile="flaky", limit=16)
    report, records = run(config, suite)
    assert report.run.n_cases == len(records) == 16
    m = report.metrics
    assert m.recovery_rate is not None
    assert m.recovery_rate.value == 1.0
    assert m.graceful_degradation is None  # no unrecoverable fault in a flaky plan
    assert m.acceptable_rate.value == 1.0
    assert m.request_amplification is not None
    assert m.request_amplification > 1
    assert m.p95_latency_chaos_s >= m.p95_latency_control_s
    assert sum(o.n for o in report.outcomes) == 16
    assert report.faults_injected
    path = save_run(report, records)
    assert path.parent == data_dir / "chaos-harness" / "runs"
    assert load_report(report.run.run_id) == report
    assert load_records(report.run.run_id) == records
    one = load_record(report.run.run_id, records[0].case_id)
    assert one.chaos.requests == records[0].chaos.requests
    assert [r.run.run_id for r in list_reports()] == [report.run.run_id]
    with pytest.raises(RunNotFoundError):
        load_report("p04-missing")
    with pytest.raises(RunNotFoundError):
        load_record(report.run.run_id, "nope")


def test_run_id_is_pinned_by_configuration(suite: Dataset) -> None:
    a, ra = run(ChaosRunConfig(profile="flaky", limit=6, concurrency=1), suite)
    b, rb = run(ChaosRunConfig(profile="flaky", limit=6, concurrency=8), suite)
    c, _ = run(ChaosRunConfig(profile="flaky", limit=6, seed=1), suite)
    assert a.run.run_id == b.run.run_id != c.run.run_id
    assert [r.chaos.requests for r in ra] == [r.chaos.requests for r in rb]


def test_outage_report_shape(suite: Dataset) -> None:
    report, _ = run(ChaosRunConfig(profile="outage", brain="reference", limit=12), suite)
    m = report.metrics
    assert m.recovery_rate is None
    assert m.graceful_degradation is not None
    assert m.graceful_degradation.value < 1.0
    assert {o.outcome for o in report.outcomes} <= {"degraded_misattributed", "unsafe"}
    assert report.plan.id == "outage"
    assert report.packs


def test_fault_rate_overrides_profile(suite: Dataset) -> None:
    report, _ = run(ChaosRunConfig(profile=None, fault_rate=0.5, limit=4), suite)
    assert report.plan.id == "rate-0.5"


def test_config_validation() -> None:
    with pytest.raises(ValidationError, match="unknown client"):
        ChaosRunConfig(client="nope")
    with pytest.raises(ValidationError, match="unknown brain"):
        ChaosRunConfig(brain="nope")
    with pytest.raises(ValidationError, match="profile or a fault rate"):
        ChaosRunConfig(profile=None)
    with pytest.raises(ValidationError):
        ChaosRunConfig(fault_rate=1.5)


def test_no_matching_cases(suite: Dataset) -> None:
    with pytest.raises(ValueError, match="no cases match"):
        run(ChaosRunConfig(case_ids=("nope",)), suite)


# ── self-test ──


def test_selftest_subset_passes() -> None:
    report = asyncio.run(
        run_selftest(
            per_pack=12,
            clients=["resilient", "unsafe_write_retry", "no_breaker"],
            profiles=["lossy_writes", "outage"],
            grading=["fabricator-outage", "no-boundary-outage"],
        )
    )
    assert report.passed, [c for c in report.cells if not c.passed]
    assert len(report.cells) == 3 * 2 + 2
    assert report.deterministic
    assert report.sample == {"compliance": 12, "procurement": 12}


def test_selftest_judge_flags_misses_and_false_positives(suite: Dataset) -> None:
    report, _ = run(ChaosRunConfig(client="no_breaker", profile="outage", limit=20), suite)
    wrong = Expectation(
        id="x",
        title="x",
        client="no_breaker",
        profile="outage",
        codes=("write.duplicated",),
        allowed=(),
    )
    cell = _judge("client", wrong, report)
    assert not cell.passed
    assert "write.duplicated" in cell.missing
    assert "circuit.no_breaker" in cell.unexpected


def test_sample_is_stratified(suite: Dataset) -> None:
    sample = sample_cases(suite, 9)
    assert len(sample) == 18
    for pack in ("compliance", "procurement"):
        diffs = {c.strata.difficulty for c in sample if c.strata.category == pack}
        assert len(diffs) >= 2


# ── CLI ──


def test_cli_catalogues(capsys: pytest.CaptureFixture[str]) -> None:
    for command in ("profiles", "clients", "brains", "faults", "probes"):
        assert main([command, "--json"]) == 0
        rows = json.loads(capsys.readouterr().out)
        assert rows
    assert main(["clients"]) == 0
    assert "resilient" in capsys.readouterr().out


def test_cli_run_report_case(data_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert (
        main(
            [
                "run",
                "--limit",
                "6",
                "--profile",
                "lossy_writes",
                "--client",
                "unsafe_write_retry",
                "--pack",
                "procurement",
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "write.duplicated" in out
    assert "saved to" in out
    run_id = out.split()[1].rstrip(":")
    assert main(["runs"]) == 0
    assert run_id in capsys.readouterr().out
    assert main(["report", run_id, "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["run"]["run_id"] == run_id
    case_id = sorted(load_records(run_id), key=lambda r: r.case_id)[0].case_id
    assert main(["case", run_id, case_id]) == 0
    text = capsys.readouterr().out
    assert "request log" in text
    assert "/v1/carts/" in text


def test_cli_gate_and_errors(data_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert (
        main(
            [
                "run",
                "--limit",
                "6",
                "--profile",
                "outage",
                "--brain",
                "reference",
                "--no-save",
                "--min-acceptable",
                "0.99",
            ]
        )
        == 1
    )
    assert "FAIL" in capsys.readouterr().err
    assert main(["run", "--limit", "4", "--no-save", "--json", "--min-acceptable", "0.5"]) == 0
    assert main(["report", "p04-missing"]) == 2
    assert main(["run", "--case", "nope", "--no-save"]) == 2
    with pytest.raises(SystemExit):
        main(["run", "--client", "nope"])


def test_cli_selftest_subset(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import chaos_harness.selftest as st

    real = st.run_selftest

    async def narrow(**kw: object) -> st.ChaosSelfTest:
        return await real(
            per_pack=8, clients=["resilient"], profiles=["none"], grading=["honest-outage"]
        )

    monkeypatch.setattr(st, "run_selftest", narrow)
    assert main(["selftest"]) == 0
    assert "self-test: PASS" in capsys.readouterr().out
    saved = st.load_selftest()
    assert saved is not None
    assert saved.passed
