from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from disagreement_miner import labels as p08_labels
from disagreement_miner.labels import judge_jsonl
from judge_panel import PROJECT
from judge_panel.cli import main
from judge_panel.reference import ReferenceSpec
from judge_panel.run import (
    PanelLabels,
    PanelRun,
    PanelRunSpec,
    RunError,
    export_jsonl,
    list_runs,
    load,
    load_labels,
    run_panel,
    save,
)
from judge_panel.schemas import JudgeSpec
from judge_panel.selftest import load_selftest, run_selftest, save_selftest
from judge_panel.simulate import OFFLINE_PANEL

Panel = tuple[PanelRun, PanelLabels]


class TestDefaultRun:
    def test_acceptance(self, panel: Panel) -> None:
        run, _ = panel
        acc = run.acceptance
        assert acc.panel_kappa_reaches_experts
        assert acc.swap_checked_every_pair
        assert acc.disagreements_routed
        assert acc.comparison is not None
        assert acc.auto_decided is not None
        assert acc.auto_decided.difference.lower > 0

    def test_ablation_order(self, panel: Panel) -> None:
        rows = {a.id: a.kappa for a in panel[0].ablation}
        assert set(rows) == {
            "judge:sim-alpha",
            "judge:sim-beta",
            "judge:sim-gamma",
            "panel_raw",
            "panel_debiased",
            "panel_calibrated",
        }
        cal = rows["panel_calibrated"]
        assert cal is not None
        for k, v in rows.items():
            if k != "panel_calibrated":
                assert v is not None
                assert cal.panel_vs_experts.value >= v.panel_vs_experts.value

    def test_labels_are_complete(self, panel: Panel) -> None:
        run, labels = panel
        n_items = run.reference_counts["items"]
        assert len(labels.point) == 3 * n_items * len(run.criteria)
        assert len(labels.pair) == 3 * 2 * run.reference_counts["pairs"]
        assert len(labels.cells) == n_items * len(run.criteria)
        assert run.mode == "simulated"
        assert run.spent_usd == 0
        assert all(u.simulated and u.cost_usd == 0 for u in run.usage)
        assert any("simulated" in n.lower() for n in run.notes)

    def test_pairwise_debiasing_helps(self, panel: Panel) -> None:
        pw = panel[0].pairwise
        assert pw is not None
        assert pw.reversals_debiased is not None
        assert pw.reversals_single_order is not None
        assert pw.reversals_debiased < pw.reversals_single_order
        assert pw.padded_preferred_debiased is not None
        assert pw.padded_preferred_single_order is not None
        assert pw.padded_preferred_debiased.value < pw.padded_preferred_single_order.value

    def test_summary(self, panel: Panel) -> None:
        s = panel[0].summary()
        assert s.passed
        assert s.judges == ["sim-alpha", "sim-beta", "sim-gamma"]
        assert s.panel_kappa is not None
        assert s.experts_kappa is not None
        assert s.panel_kappa >= s.experts_kappa


class TestSpec:
    def test_validation(self) -> None:
        with pytest.raises(ValueError, match="unique"):
            PanelRunSpec(judges=[OFFLINE_PANEL[0], OFFLINE_PANEL[0]])
        with pytest.raises(ValueError, match="1 to 7"):
            PanelRunSpec(judges=[])
        assert not PanelRunSpec().live
        live = JudgeSpec(id="c1", model="claude-opus-5-5", family="anthropic", label="c")
        assert PanelRunSpec(judges=[live]).live

    def test_live_needs_budget_and_key(self, data_dir: Path) -> None:
        live = JudgeSpec(id="c1", model="claude-opus-5-5", family="anthropic", label="c")
        small = ReferenceSpec(n_base=12, quality_pairs=2, verbosity_probes=2)
        with pytest.raises(RunError, match="budget"):
            asyncio.run(run_panel(PanelRunSpec(reference=small, judges=[live])))
        with pytest.raises(RunError, match="ANTHROPIC_API_KEY"):
            asyncio.run(run_panel(PanelRunSpec(reference=small, judges=[live], budget_usd=1)))

    def test_simulated_judges_refuse_ingested_labels(self, data_dir: Path) -> None:
        ls = p08_labels.synthetic(30, 7, 3)
        p08_labels.save(ls, data_dir)
        spec = PanelRunSpec(labelset=ls.id)
        with pytest.raises(RunError, match="synthetic reference set"):
            asyncio.run(run_panel(spec, data_dir=data_dir))
        with pytest.raises(RunError, match="no stored label set"):
            asyncio.run(run_panel(PanelRunSpec(labelset="ls-missing"), data_dir=data_dir))

    def test_options_change_the_outcome(self) -> None:
        small = ReferenceSpec(n_base=60, quality_pairs=10, verbosity_probes=10)
        base, _ = asyncio.run(run_panel(PanelRunSpec(reference=small)))
        nopair, labels = asyncio.run(run_panel(PanelRunSpec(reference=small, pairwise=False)))
        assert nopair.pairwise is None
        assert labels.pair == []
        assert not nopair.acceptance.swap_checked_every_pair
        never, _ = asyncio.run(run_panel(PanelRunSpec(reference=small, exclude_self="never")))
        assert all(not r.model.excluded_on_own_family for r in never.judges)
        always, _ = asyncio.run(run_panel(PanelRunSpec(reference=small, exclude_self="always")))
        assert all(r.model.excluded_on_own_family for r in always.judges)
        assert len({base.id, nopair.id, never.id, always.id}) == 4


class TestPersistence:
    def test_roundtrip(self, panel: Panel, data_dir: Path) -> None:
        run, labels = panel
        save(run, labels, data_dir)
        assert load(run.id, data_dir) == run
        assert load_labels(run.id, data_dir) == labels
        assert [s.id for s in list_runs(data_dir)] == [run.id]
        assert load("jp-000000000000", data_dir) is None

    @pytest.mark.parametrize("bad", ["../etc", "jp-../x", "xx-123", "jp-a/b"])
    def test_rejects_unsafe_ids(self, bad: str, data_dir: Path) -> None:
        with pytest.raises(RunError):
            load(bad, data_dir)

    def test_ignores_corrupt_files(self, panel: Panel, data_dir: Path) -> None:
        save(*panel, data_dir)
        (data_dir / "judge-panel" / "runs" / "jp-broken.json").write_text("{", "utf-8")
        assert len(list_runs(data_dir)) == 1

    def test_export_is_ingestible_by_project_08(self, panel: Panel) -> None:
        run, labels = panel
        text = export_jsonl(run, labels)
        rows, skipped = judge_jsonl(text)
        assert skipped == []
        assert {r.judge for r in rows} == {"sim-alpha", "sim-beta", "sim-gamma", "panel"}
        judges_only = export_jsonl(run, labels, include_panel=False)
        assert '"judge": "panel"' not in judges_only


class TestCli:
    def test_info_and_rubric(self, capsys: pytest.CaptureFixture[str]) -> None:
        assert main(["info"]) == 0
        assert json.loads(capsys.readouterr().out)["number"] == PROJECT.number
        assert main(["rubric"]) == 0
        assert "correctness" in capsys.readouterr().out

    def test_run_show_export(
        self, data_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        args = [
            "run",
            "--n-base",
            "60",
            "--quality-pairs",
            "10",
            "--verbosity-probes",
            "10",
            "--save",
        ]
        code = main(args)
        assert code in (0, 2)
        out = capsys.readouterr().out
        run_id = out.split()[0]
        assert run_id.startswith("jp-")
        assert main(["runs"]) == 0
        assert run_id in capsys.readouterr().out
        assert main(["show", run_id, "--json"]) == 0
        assert json.loads(capsys.readouterr().out)["id"] == run_id
        assert main(["bias-report", run_id]) == 0
        assert set(json.loads(capsys.readouterr().out)) == {"sim-alpha", "sim-beta", "sim-gamma"}
        assert main(["calibrate", run_id]) == 0
        assert "confidence" in json.loads(capsys.readouterr().out)["sim-beta"]
        target = tmp_path / "labels.jsonl"
        assert main(["export", run_id, "--out", str(target), "--judges-only"]) == 0
        rows = [json.loads(x) for x in target.read_text("utf-8").splitlines()]
        assert rows
        assert {r["judge"] for r in rows} == {"sim-alpha", "sim-beta", "sim-gamma"}
        with pytest.raises(SystemExit):
            main(["show", "jp-000000000000"])

    def test_live_without_key_is_refused(self, data_dir: Path) -> None:
        with pytest.raises(SystemExit, match="set "):
            main(["run", "--live", "--budget", "1", "--n-base", "12"])

    def test_judge_parsing(self, data_dir: Path) -> None:
        with pytest.raises(SystemExit):
            main(["run", "--judge", "simulated:zeta"])


class TestSelfTest:
    def test_passes_and_persists(self, data_dir: Path) -> None:
        report = run_selftest()
        failed = [c for c in report.checks if not c.passed]
        assert not failed, failed
        assert len(report.checks) == 12
        save_selftest(report, data_dir)
        assert load_selftest(data_dir) == report
