"""Studies end to end, the self-test checks, persistence and the CLI."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from disagreement_miner import labels as store
from disagreement_miner.cli import main
from disagreement_miner.rubric import V1
from disagreement_miner.selftest import (
    contested_routed,
    gaps_fixed,
    gaps_found,
    held_out_lift,
    no_leakage,
    noisy_annotator,
)
from disagreement_miner.study import (
    StudyConfig,
    assign_splits,
    list_studies,
    load_study,
    run_study,
    save_study,
    summarize,
)

from .conftest import labelset, study


def test_splits_are_stable_and_disjoint() -> None:
    ids = [i.id for i in labelset().items]
    a = assign_splits(ids, 7)
    assert a == assign_splits(list(reversed(ids)), 7)
    counts = {s: sum(1 for v in a.values() if v == s) for s in ("mining", "validation", "test")}
    assert counts == {"mining": 300, "validation": 150, "test": 150}
    assert a != assign_splits(ids, 8)


@pytest.mark.parametrize("check", [gaps_found, gaps_fixed], ids=["found", "fixed"])
def test_planted_gaps(check) -> None:  # type: ignore[no-untyped-def]
    ok, detail = check(study(), labelset())
    assert ok, detail


def test_study_invariants() -> None:
    s = study()
    for fn in (contested_routed, held_out_lift, noisy_annotator):
        ok, detail = fn(s)
        assert ok, f"{fn.__name__}: {detail}"
    ok, detail = no_leakage(s, labelset())
    assert ok, detail
    assert s.rubrics[0] == V1
    assert len(s.rubrics) >= 2
    assert s.kappa_v1 is not None
    assert s.kappa_final is not None
    assert s.kappa_final > s.kappa_v1 + 0.5
    assert s.rounds[-1].adopted == []  # stopped because nothing more was accepted
    for r in s.rounds:
        accepted = [p for p in r.proposals if p.decision == "accepted"]
        assert sorted(p.id for p in accepted) == sorted(r.adopted)
        assert len({p.criterion for p in accepted}) == len(accepted)
        for p in r.proposals:
            assert p.reason
            if p.decision in ("accepted", "superseded") and p.evaluation:
                assert p.evaluation.split == "validation"
    # Explorer rows: every disagreement, with both rationales.
    row = next(d for d in s.disagreements if d.v1_kind != "agree" and d.final_kind == "agree")
    assert row.v1_rationale
    assert row.final_rationale
    assert row.v1_score != row.final_score


def test_ingested_judge_mines_without_drafting(data_dir: Path) -> None:
    ls = store.synthetic(120, 5, 3)
    from disagreement_miner.judge import OfflineJudge

    judged = OfflineJudge().judge(ls.items, V1).labels
    stripped = ls.model_copy(
        update={
            "items": [i.model_copy(update={"context": None}) for i in ls.items],
            "judge_labels": judged,
        }
    )
    s = run_study(StudyConfig(judge="ingested", items=120), labelset=stripped)
    assert len(s.rounds) == 1
    assert not s.rounds[0].proposals
    assert len(s.rubrics) == 1
    assert any("Nothing was drafted" in w for w in s.warnings)
    with pytest.raises(ValueError, match="needs a label set with judge labels"):
        run_study(StudyConfig(judge="ingested", items=120), labelset=ls)


def test_offline_judge_warns_without_context() -> None:
    ls = store.synthetic(80, 5, 2)
    bare = ls.model_copy(
        update={"items": [i.model_copy(update={"context": None}) for i in ls.items]}
    )
    s = run_study(StudyConfig(items=80, rounds=1), labelset=bare)
    assert any("no catalogue context" in w for w in s.warnings)


def test_persistence(data_dir: Path) -> None:
    s = run_study(StudyConfig(items=120, rounds=2, seed=3))
    assert store.list_sets(), "a synthetic study saves its label set"
    save_study(s)
    assert load_study(s.id) == s
    assert [x.id for x in list_studies()] == [s.id]
    assert summarize(s).final_version == s.final_rubric.version
    assert load_study("missing") is None
    with pytest.raises(ValueError, match="bad id"):
        load_study("../x")
    with pytest.raises(ValueError, match="not found"):
        run_study(StudyConfig(dataset="ls-nope"))


def test_cli_end_to_end(data_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["generate", "--items", "120", "--seed", "3"]) == 0
    ls_id = json.loads(capsys.readouterr().out)["id"]
    assert main(["datasets"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["id"] == ls_id

    assert (
        main(["study", "--dataset", ls_id, "--items", "120", "--rounds", "2", "--seed", "3"]) == 0
    )
    out = json.loads(capsys.readouterr().out)
    sid = out["id"]
    assert {r["criterion"] for r in out["test"]} >= {"grounding", "handling"}
    assert main(["studies"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["id"] == sid

    assert main(["rubric"]) == 0
    assert "Rubric v1" in capsys.readouterr().out
    assert main(["rubric", "--study", sid, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["version"].startswith("v")
    assert main(["rubric", "--study", sid, "--version", "v99"]) == 2

    for fmt in ("native", "label-studio", "csv"):
        dest = tmp_path / f"export-{fmt}"
        assert main(["export", "labelset", ls_id, "--format", fmt, "--out", str(dest)]) == 0
    assert main(["ingest", str(tmp_path / "export-native"), "--name", "again"]) == 0
    again = json.loads(capsys.readouterr().out)
    assert again["labelset"]["human_labels"] > 0
    assert not again["report"]["skipped"]
    assert (
        main(
            [
                "ingest",
                str(tmp_path / "export-csv" / "items.csv"),
                "--format",
                "csv",
                "--labels",
                str(tmp_path / "export-csv" / "labels.csv"),
                "--name",
                "c",
            ]
        )
        == 0
    )
    assert (
        main(
            [
                "ingest",
                str(tmp_path / "export-label-studio"),
                "--format",
                "label-studio",
                "--name",
                "s",
            ]
        )
        == 0
    )
    assert (
        main(
            ["ingest", str(tmp_path / "export-csv" / "items.csv"), "--format", "csv", "--name", "c"]
        )
        == 2
    )

    dest = tmp_path / "dis.csv"
    assert main(["export", "disagreements", sid, "--out", str(dest)]) == 0
    assert dest.read_text().startswith("item_id,criterion,split")
    assert main(["export", "disagreements", "nope", "--out", str(dest)]) == 2
    assert main(["study", "--judge", "live:claude-test", "--items", "120"]) == 2
