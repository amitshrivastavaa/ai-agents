"""Studies end to end on the reference loop, plus the report, replay, self-test and CLI.

These run with no framework environment (``envs=[]``), so they need no network.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from framework_teardown.cli import main
from framework_teardown.prereg import EXPECTED_SHA256, check
from framework_teardown.report import write_report
from framework_teardown.selftest import run_selftest
from framework_teardown.study import (
    StudyError,
    StudySpec,
    compare_runs,
    list_studies,
    load,
    load_episodes,
    load_trajectory,
    run_study,
)

QUICK = StudySpec(envs=[], probes=["leak", "outage", "resume"], scale=0.1, determinism=True)


def test_preregistration_is_unchanged() -> None:
    st = check()
    assert st.sha256 == EXPECTED_SHA256
    assert st.matches
    assert st.git_confirms_commit in (True, None)  # None outside a git checkout


def test_study_persists_and_reloads(data_dir: Path) -> None:
    study = run_study(QUICK, data_dir)
    assert not study.confirmatory
    assert study.confirmatory_reasons
    assert study.determinism.checked > 0
    assert study.determinism.reference_deterministic()
    assert {c.runtime for c in study.determinism.by_probe} == {"reference"}
    again = load(study.id, data_dir)
    assert again == study
    episodes = load_episodes(study.id, data_dir)
    assert len(episodes) == sum(study.counts.values())
    assert all(e.env == "reference" and e.seed >= 3_000_000 for e in episodes)
    assert [s.id for s in list_studies(data_dir)] == [study.id]
    e = episodes[0]
    traj = load_trajectory(study.id, data_dir, e.probe, e.arm, e.env, e.seed, e.params)
    assert traj is not None
    assert traj["trajectory"]["hash"] == e.trajectory_hash


def test_study_id_is_validated(data_dir: Path) -> None:
    with pytest.raises(StudyError):
        load("../../etc", data_dir)
    with pytest.raises(StudyError):
        load("ft-000000000000", data_dir)


def test_compare_runs_counts_mismatches(data_dir: Path) -> None:
    study = run_study(QUICK.model_copy(update={"determinism": False}), data_dir)
    first = load_episodes(study.id, data_dir)
    changed = [
        first[0].model_copy(update={"trajectory_hash": "x", "score": {"duplicated": True}}),
        *first[1:],
    ]
    rep = compare_runs(first, changed)
    assert rep.checked == len(first)
    assert rep.trajectory_mismatches == 1
    assert rep.score_mismatches == 1
    assert rep.examples[0]["seed"] == first[0].seed


def test_report_is_generated_from_the_study(data_dir: Path, tmp_path: Path) -> None:
    study = run_study(QUICK, data_dir)
    out = write_report(study, load_episodes(study.id, data_dir), tmp_path / "report")
    text = (tmp_path / "report" / "REPORT.md").read_text()
    assert "Exploratory" in text
    assert "No real model was called" in text
    assert "## Deviations from the plan" in text
    assert "recursion_limit" in text
    assert "framework-teardown replay" in text
    assert "figures/h4-outage.svg" in out["files"]
    svg = (tmp_path / "report" / "figures" / "h4-outage.svg").read_text()
    assert svg.startswith("<svg")
    assert "role='img'" in svg
    json.loads((tmp_path / "report" / "analysis.json").read_text())


def test_selftest_detects_every_planted_flaw() -> None:
    report = run_selftest(0.2)
    assert report.passed, [
        (c.hypothesis, c.variant, c.decision) for c in report.checks if not c.passed
    ]
    assert len(report.checks) == 10


def test_cli(data_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["info"]) == 0
    assert "framework_teardown" in capsys.readouterr().out
    assert main(["prereg"]) == 0
    assert "matches:   True" in capsys.readouterr().out
    assert main(["versions"]) == 0
    assert "1.2.0@release" in capsys.readouterr().out
    assert main(["studies"]) == 0
    assert "no studies yet" in capsys.readouterr().out
    study = run_study(QUICK, data_dir)
    assert main(["show", study.id]) == 0
    assert "exploratory" in capsys.readouterr().out
    e = load_episodes(study.id, data_dir)[0]
    args = [
        "replay",
        study.id,
        "--probe",
        e.probe,
        "--arm",
        e.arm,
        "--env",
        "reference",
        "--seed",
        str(e.seed),
        "--params",
        json.dumps(e.params),
    ]
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["identical"] is True
    assert main(["report", study.id, "--out", str(tmp_path / "r")]) == 0
    assert (tmp_path / "r" / "REPORT.md").exists()
    assert main(["show", "ft-ffffffffffff"]) == 1
