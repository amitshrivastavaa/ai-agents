"""Cells, statistics, clustering, the offline and live drafters, and the gate."""

from __future__ import annotations

from typing import Any

import numpy as np

from disagreement_miner.features import extract
from disagreement_miner.judge import OfflineJudge
from disagreement_miner.mining import (
    agglomerate,
    build_cells,
    cluster,
    consensus,
    coverage,
    criterion_stats,
)
from disagreement_miner.rubric import V1, Clause, Condition
from disagreement_miner.rubric_draft import (
    Edit,
    Proposal,
    apply,
    draft_live,
    draft_offline,
    evaluate,
    judge_scores,
    parse_live_edits,
)
from disagreement_miner.schemas import HumanLabel, JudgeLabel
from disagreement_miner.selftest import gate_rejects
from evalkit.providers import CompletionRequest, FakeProvider

from .conftest import labelset, study


def test_consensus_rules() -> None:
    assert consensus([2, 2, 2]) == (2, "unanimous")
    assert consensus([2, 2, 1]) == (2, "majority")
    assert consensus([0, 1, 2]) == (None, "split")
    assert consensus([0, 2]) == (None, "split")
    assert consensus([1]) == (1, "single")
    assert consensus([]) == (None, "split")


def test_build_cells_kinds_and_severity() -> None:
    human = [
        HumanLabel(item_id="a", annotator_id=x, criterion="handling", score=0, confidence=5)
        for x in ("p", "q")
    ] + [HumanLabel(item_id="b", annotator_id="p", criterion="handling", score=2)]
    judge = [
        JudgeLabel(item_id="a", criterion="handling", score=2, judge="j", rubric_version="v1"),
        JudgeLabel(item_id="b", criterion="handling", score=1, judge="j", rubric_version="v1"),
    ]
    cells = {c.item_id: c for c in build_cells(human, judge)}
    assert cells["a"].kind == "judge_lenient"
    assert cells["a"].severity == 2.0
    assert cells["b"].kind == "judge_strict"
    assert cells["b"].severity == 0.8
    assert [c.item_id for c in build_cells(human, judge, {"b"})] == ["b"]


def test_agglomerate_separates_clear_groups() -> None:
    rng = np.random.default_rng(0)
    a = rng.normal([1, 0, 0], 0.02, size=(6, 3))
    b = rng.normal([0, 1, 0], 0.02, size=(5, 3))
    x = np.vstack([a, b])
    x /= np.linalg.norm(x, axis=1, keepdims=True)
    groups = sorted(sorted(g) for g in agglomerate(x))
    assert groups == [list(range(6)), list(range(6, 11))]


def _mining_cells() -> tuple[list[Any], dict[str, Any]]:
    ls = labelset()
    items = ls.items[:300]
    run = OfflineJudge().judge(items, V1)
    cells = build_cells(ls.human_labels, run.labels, {i.id for i in items})
    return cells, {i.id: extract(i) for i in items}


def test_stats_and_clusters_on_v1() -> None:
    cells, feats = _mining_cells()
    stats = {c: criterion_stats(cells, c, seed=1) for c in ("grounding", "correctness")}
    g = stats["grounding"]
    assert g.disagreement_rate.value > 0.3
    assert g.kappa is not None
    assert g.kappa.value < 0.2
    corr = stats["correctness"].kappa
    assert corr is not None
    assert corr.value > 0.8
    assert g.human_alpha is not None
    assert g.human_alpha.value > 0.5
    clusters = cluster(cells, feats, labelset().human_labels, prefix="t:")
    assert all(c.id.startswith("t:") for c in clusters)
    actionable = [c for c in clusters if c.status == "actionable"]
    assert {c.criterion for c in actionable} >= {
        "grounding",
        "handling",
        "communication",
        "compliance",
    }
    assert not any(c.criterion == "correctness" and c.status == "actionable" for c in clusters)
    for c in clusters:
        assert c.size == len(c.cells)
        assert set(c.examples) <= set(c.cells)
    cov = coverage(clusters)
    assert cov.disagreements == sum(c.size for c in clusters)
    assert cov.actionable_share > 0.85


def test_offline_drafter_fixes_cold_chain_on_mining() -> None:
    cells, feats = _mining_cells()
    clusters = cluster(cells, feats, labelset().human_labels)
    cold = next(
        c
        for c in clusters
        if c.criterion == "handling" and c.status == "actionable" and c.direction == "judge_lenient"
    )
    p = draft_offline(cold, V1, cells, feats, "handling.t.1")
    assert p.edits
    assert p.edits[0].kind == "add_clause"
    clause = p.edits[0].clause
    assert clause is not None
    assert clause.effect == 0
    assert {c.feature for c in clause.when} >= {"product_cold_chain", "mentions_cold_chain"}
    assert p.mining_kappa_after is not None
    assert p.mining_kappa_after > p.mining_kappa_before


def _val(seed: int = 7) -> tuple[list[Any], dict[Any, int], dict[Any, int]]:
    from disagreement_miner.study import assign_splits

    ls = labelset()
    splits = assign_splits([i.id for i in ls.items], seed)
    val = [i for i in ls.items if splits[i.id] == "validation"]
    judge = OfflineJudge()
    before, _, _ = judge_scores(judge, val, V1)
    cells = build_cells(ls.human_labels, judge.judge(val, V1).labels, {i.id for i in val})
    cons = {(c.item_id, c.criterion): int(c.consensus) for c in cells if c.consensus is not None}
    return val, before, cons


def test_gate_accepts_a_real_fix_and_rejects_bad_ones() -> None:
    ok, detail = gate_rejects(study(), labelset())
    assert ok, detail
    val, before, cons = _val()
    fix = Edit(
        kind="add_clause",
        criterion="grounding",
        clause=Clause(
            id="g1", effect=0, when=[Condition(feature="price_matches_catalogue", value=False)]
        ),
    )
    p = Proposal(
        id="g1",
        cluster_id="c",
        criterion="grounding",
        drafter="test",
        edits=[fix],
        summary=[],
        rationale="",
        mining_kappa_before=0.0,
    )
    cand = apply(V1, [fix], "v2")
    after, _, _ = judge_scores(OfflineJudge(), val, cand)
    out = evaluate(p, V1, cand, before, after, cons, "validation", seed=7)
    assert out.decision == "accepted", out.reason
    assert out.evaluation is not None
    assert out.evaluation.fixed > out.evaluation.broken
    assert out.evaluation.lift.lower > 0
    # No change at all is not an improvement.
    same = evaluate(p, V1, V1, before, before, cons, "validation", seed=7)
    assert same.decision == "rejected"


def test_parse_live_edits() -> None:
    edits, why = parse_live_edits(
        {
            "edits": [
                {
                    "kind": "add_clause",
                    "effect": 1,
                    "when": [{"feature": "hedges", "op": "is", "value": True}],
                },
                {"kind": "remove_clause", "clause_id": "communication.length"},
            ],
            "guidance": "Prefer short, confident replies.",
            "rationale": "experts like brevity",
        },
        "communication",
        "communication.r1.1",
    )
    assert [e.kind for e in edits] == ["add_clause", "remove_clause", "set_guidance"]
    assert edits[0].clause is not None
    assert edits[0].clause.id == "communication.r1.1"
    assert why == "experts like brevity"
    for bad in (
        {"edits": "x"},
        {"edits": [{"kind": "explode"}]},
        {"edits": [{"kind": "add_clause", "effect": 0, "when": [{"feature": "zzz"}]}]},
    ):
        try:
            parse_live_edits(bad, "communication", "x")
        except Exception:
            continue
        raise AssertionError(f"accepted {bad}")


def test_live_drafter_with_fake_provider() -> None:
    cells, feats = _mining_cells()
    ls = labelset()
    clusters = [c for c in cluster(cells, feats, ls.human_labels) if c.status == "actionable"][:3]

    def responder(req: CompletionRequest) -> Any:
        cid = (req.metadata or {}).get("cluster", "")
        if cid == clusters[1].id:
            return {"edits": [{"kind": "remove_clause", "clause_id": "does-not-exist"}]}
        return {
            "edits": [
                {
                    "kind": "add_clause",
                    "effect": 0,
                    "when": [{"feature": "hedges", "op": "is", "value": True}],
                }
            ],
            "rationale": "test",
        }

    fake = FakeProvider(responder)
    out = draft_live(
        "fake-model",
        [(c, f"p{k}") for k, c in enumerate(clusters)],
        V1,
        {i.id: i for i in ls.items},
        {},
        {},
        provider=fake,
    )
    assert len(fake.calls) == 3
    assert out[0].edits
    assert out[0].drafter == "live:fake-model"
    assert out[1].decision == "error"
    assert not out[1].edits
    assert "Reply:" in fake.calls[0].messages[0].content
