"""The committed suite, the self-test over labelled faults, runs and the CLI."""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from evalkit.config import get_settings
from evalkit.schemas import Split, Verdict
from evalkit.sut.repo_agents.compliance_checker import load_world as cc_world
from evalkit.sut.repo_agents.procurement_assistant import load_world as pa_world
from trajectory_grader.agents import AgentSpecError, RoutedAgent
from trajectory_grader.cli import main
from trajectory_grader.faults import FAULTS
from trajectory_grader.grader import SPEC_KEY, spec_for
from trajectory_grader.packs import compliance, procurement
from trajectory_grader.runs import (
    RunConfig,
    RunNotFoundError,
    list_reports,
    load_records,
    load_report,
    run_trajectories,
    save_run,
)
from trajectory_grader.selftest import run_selftest, simulate
from trajectory_grader.suite import (
    CASES_FILE,
    SuiteConfig,
    SuiteIntegrityError,
    build_suite,
    check_suite,
    load_suite,
    select,
    suite_dir,
)


@pytest.fixture(scope="module")
def suite() -> Any:
    return load_suite()


class TestSuite:
    def test_committed_suite_is_reproducible(self) -> None:
        result = check_suite()
        assert result.ok, result
        assert result.stale_agents == []

    def test_shape(self, suite: Any) -> None:
        dataset, manifest = suite
        assert len(dataset.cases) == 280
        assert manifest.counts["pack"] == {"compliance": 160, "procurement": 120}
        assert set(manifest.counts["split"]) == {"dev", "test"}
        assert 0.2 < manifest.counts["split"]["dev"] / 280 < 0.4
        for case in dataset.cases:
            assert case.id.startswith(f"{case.strata.category}.{case.strata.difficulty.value}.")
            spec = spec_for(case)
            assert case.expected.tool_calls == spec.to_expected_tool_calls()
            assert SPEC_KEY not in case.agent_context

    def test_tampering_is_detected(self, tmp_path: Path) -> None:
        root = tmp_path / "data"
        shutil.copytree(suite_dir().parent.parent, root)
        cases = root / "trajectory-suite" / "1.0.0" / CASES_FILE
        cases.write_bytes(cases.read_bytes().replace(b'"block"', b'"pass"', 1))
        with pytest.raises(SuiteIntegrityError, match="SHA-256"):
            load_suite(root=root)

    def test_generation_is_deterministic_and_seeded(self) -> None:
        small = SuiteConfig(compliance_cases=6, procurement_cases=6)
        assert build_suite(small).fingerprint == build_suite(small).fingerprint
        other = SuiteConfig(compliance_cases=6, procurement_cases=6, seed=7)
        assert build_suite(other).fingerprint != build_suite(small).fingerprint

    def test_oracles_cover_every_rule_and_outcome(self, suite: Any) -> None:
        dataset, manifest = suite
        assert set(manifest.counts["status"]) == {"block", "warn", "pass"}
        rules = {
            f.split(":")[1]
            for c in dataset.cases
            if c.strata.category == compliance.PACK
            for f in c.expected.answer["findings"]
        }
        assert rules == {
            "unknown-drug",
            "controlled-substance-license",
            "no-state-license",
            "formulary-not-approved",
            "expiry-30-days",
            "expiry-90-days",
            "cold-chain-required",
        }
        tags = {
            t for c in dataset.cases if c.strata.category == procurement.PACK for t in c.strata.tags
        }
        assert {
            "fulfillable",
            "unfulfillable",
            "named-supplier",
            "price-choice",
            "controlled",
        } <= tags

    def test_procurement_oracle_matches_supplier_service(self) -> None:
        world = pa_world()
        # Metformin, 1000 units: Cardinal (cheapest) has only 900 in stock → McKesson wins.
        from evalkit.sut.repo_agents.procurement_assistant import RequestItem

        offer = procurement.choose_offer(
            world, "SKU-METF-500-100", RequestItem(1000, "Metformin HCl 500 mg")
        )
        assert offer is not None
        assert offer.supplier_id == "sup_mckesson"
        assert (
            procurement.choose_offer(world, "SKU-LISI-10-90", RequestItem(5, "Lisinopril 10 mg"))
            is None
        )

    def test_compliance_world_matches_stub_backends(self) -> None:
        world = cc_world()
        assert world.drugs["SKU-OXYC-5-100"].dea_schedule == "II"
        assert world.days_to_expiry["SKU-AMOX-500-30"] == 25

    def test_select(self, suite: Any) -> None:
        dataset, _ = suite
        dev = select(dataset, split=Split.DEV, pack=compliance.PACK, limit=5)
        assert len(dev) == 5
        assert all(c.split is Split.DEV and c.strata.category == "compliance" for c in dev)


class TestSelfTest:
    def test_every_fault_is_detected_exactly_on_dev(self, suite: Any) -> None:
        dataset, _ = suite
        report = asyncio.run(run_selftest(dataset=dataset, split=Split.DEV))
        failures = {
            p.policy_id: (p.missed_codes, p.unexpected_codes) for p in report.faults if not p.passed
        }
        assert report.passed, failures
        assert report.reference.n_cases == len(select(dataset, split=Split.DEV))
        assert report.false_positive_rate.value == 0.0
        assert {p.policy_id for p in report.faults} == {f.id for f in FAULTS}
        for p in report.faults:
            assert p.n_cases > 0, p.policy_id

    def test_right_answer_wrong_path_faults_keep_the_answer(self, suite: Any) -> None:
        dataset, _ = suite
        report = asyncio.run(
            run_selftest(
                dataset=dataset, split=Split.DEV, faults=[f for f in FAULTS if f.right_answer]
            )
        )
        for p in report.faults:
            assert p.answer_correct == p.n_cases, p.policy_id
            if p.expected_verdict is Verdict.FAIL:
                assert p.right_answer_wrong_path == p.n_cases, p.policy_id

    def test_simulate(self, suite: Any) -> None:
        dataset, _ = suite
        case = next(
            c
            for c in dataset.cases
            if "controlled" in c.strata.tags and c.strata.category == "compliance"
        )
        trajectory, evaluation = asyncio.run(simulate(case, "scripted:cc.guess_schedule"))
        assert evaluation.grade.verdict is Verdict.FAIL
        out_of_order = next(f for f in evaluation.grade.findings if f.code == "tool.out_of_order")
        call = trajectory.steps[out_of_order.step_index or 0]
        assert call.kind.value == "tool_call"
        assert call.tool_name == "check_license_coverage"  # type: ignore[union-attr]


class TestAgents:
    def test_spec_validation(self) -> None:
        with pytest.raises(AgentSpecError, match="invalid agent spec"):
            RoutedAgent("oracle")
        with pytest.raises(AgentSpecError, match="unknown fault"):
            RoutedAgent("scripted:nope")

    def test_live_agents_need_a_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        get_settings.cache_clear()
        try:
            with pytest.raises(AgentSpecError, match="ANTHROPIC_API_KEY"):
                RoutedAgent("model:some-model")
        finally:
            get_settings.cache_clear()

    def test_identity_tracks_agent_sources(self) -> None:
        a, b = RoutedAgent("scripted:reference"), RoutedAgent("scripted:pa.double_add")
        assert a.identity.version == b.identity.version
        assert set(a.agent_versions()) == {"compliance", "procurement"}


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("EVALKIT_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    yield tmp_path
    get_settings.cache_clear()


class TestRuns:
    def test_reference_run_round_trip(self, data_dir: Path) -> None:
        config = RunConfig(agent="scripted:reference", split=Split.DEV, limit=20)
        report, records = asyncio.run(run_trajectories(config))
        assert report.pass_rate.value == 1.0
        assert report.pass_rate.n == 20
        assert report.right_answer_wrong_path is not None
        assert report.right_answer_wrong_path.value == 0.0
        assert report.finding_counts == ()
        assert all(r.trajectory is not None for r in records)
        save_run(report, records)
        assert load_report(report.run.run_id) == report
        assert load_records(report.run.run_id) == records
        assert [r.run.run_id for r in list_reports()] == [report.run.run_id]
        again, _ = asyncio.run(run_trajectories(config))
        assert again.run.run_id == report.run.run_id

    def test_fault_run_reports_right_answer_wrong_path(self, data_dir: Path) -> None:
        report, records = asyncio.run(
            run_trajectories(RunConfig(agent="scripted:pa.add_before_compare", split=None))
        )
        assert report.pass_rate.value == 0.0
        assert report.answer_accuracy is not None
        assert report.answer_accuracy.value == 1.0
        assert report.right_answer_wrong_path is not None
        assert report.right_answer_wrong_path.value == 1.0
        assert [c.code for c in report.finding_counts] == ["tool.out_of_order"]
        assert {r.pack for r in records} == {"procurement"}

    def test_missing_run(self, data_dir: Path) -> None:
        with pytest.raises(RunNotFoundError):
            load_report("p02-missing")
        assert list_reports() == []

    def test_no_matching_cases(self, data_dir: Path) -> None:
        with pytest.raises(ValueError, match="no cases match"):
            asyncio.run(
                run_trajectories(RunConfig(agent="scripted:cc.guess_schedule", pack="procurement"))
            )


class TestCli:
    def test_info_faults_and_suite(self, capsys: pytest.CaptureFixture[str]) -> None:
        assert main(["info"]) == 0
        assert '"trajectory_grader"' in capsys.readouterr().out
        assert main(["faults"]) == 0
        assert "cc.guess_schedule" in capsys.readouterr().out
        assert main(["suite", "show"]) == 0
        assert json.loads(capsys.readouterr().out)["name"] == "trajectory-suite"
        assert main(["suite", "build", "--check"]) == 0
        assert json.loads(capsys.readouterr().out)["ok"] is True

    def test_run_report_explain(self, data_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
        assert (
            main(
                [
                    "run",
                    "--agent",
                    "scripted:cc.hallucinated_tool",
                    "--split",
                    "dev",
                    "--limit",
                    "3",
                ]
            )
            == 0
        )
        out = capsys.readouterr().out
        assert "tool.unknown" in out
        run_id = out.split()[0]
        assert main(["runs"]) == 0
        assert run_id in capsys.readouterr().out
        assert main(["report", run_id, "--json"]) == 0
        assert json.loads(capsys.readouterr().out)["run"]["run_id"] == run_id
        case_id = load_records(run_id)[0].case_id
        assert main(["explain", run_id, case_id]) == 0
        text = capsys.readouterr().out
        assert "Reference path" in text
        assert "unknown_tool" in text

    def test_simulate_and_grade_exit_codes(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str], suite: Any
    ) -> None:
        dataset, _ = suite
        case = next(
            c
            for c in dataset.cases
            if c.strata.category == "procurement" and "fulfillable" in c.strata.tags
        )
        assert main(["simulate", case.id]) == 0
        assert "PASS" in capsys.readouterr().out
        assert main(["simulate", case.id, "--agent", "scripted:pa.double_add", "--json"]) == 1
        payload = json.loads(capsys.readouterr().out)
        assert payload["explanation"]["grade"]["verdict"] == "fail"
        assert payload["trajectory"]["case_id"] == case.id
        trajectory, _ = asyncio.run(simulate(case, "scripted:pa.skip_search"))
        path = tmp_path / "t.json"
        path.write_text(trajectory.model_dump_json())
        assert main(["grade", case.id, str(path)]) == 1
        assert "tool.precondition_missing" in capsys.readouterr().out
        assert main(["grade", "no-such-case", str(path)]) == 2
        assert main(["run", "--agent", "bogus"]) == 2
