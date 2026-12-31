"""Rubric clauses, edits, the offline judge and the live judge (fake provider)."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from disagreement_miner.corpus import generate
from disagreement_miner.features import extract
from disagreement_miner.judge import LiveJudge, LiveUnavailable, OfflineJudge, make_judge, prompt
from disagreement_miner.rubric import V1, Clause, Condition
from disagreement_miner.rubric_draft import Edit, apply
from disagreement_miner.schemas import CRITERION_IDS
from evalkit.config import get_settings
from evalkit.providers import CompletionRequest, FakeProvider


def test_condition_validation() -> None:
    with pytest.raises(ValidationError):
        Condition(feature="nope")
    with pytest.raises(ValidationError):
        Condition(feature="hedges", op="ge", value=1.0)
    with pytest.raises(ValidationError):
        Condition(feature="word_count", op="is", value=True)
    c = Condition(feature="word_count", op="lt", value=30)
    assert c.holds({"word_count": 10})
    assert not c.holds({"word_count": 40})
    assert not c.holds({"word_count": None})


def test_score_is_min_of_fired_clauses() -> None:
    items = generate(200, 7)
    for it in items[:50]:
        f = extract(it)
        for cid in CRITERION_IDS:
            score, fired = V1.score(cid, f)
            assert score == min((k.effect for k in fired), default=2)


def test_apply_edits_and_fingerprint() -> None:
    new = Clause(id="x1", effect=0, when=[Condition(feature="hedges")])
    v2 = apply(V1, [Edit(kind="add_clause", criterion="communication", clause=new)], "v2")
    assert v2.version == "v2"
    assert v2.parent == V1.version
    assert v2.fingerprint != V1.fingerprint
    assert any(k.id == "x1" for k in v2.criterion("communication").clauses)
    assert V1.criterion("communication") != v2.criterion("communication")  # V1 untouched
    removed = apply(
        v2, [Edit(kind="remove_clause", criterion="communication", clause_id="x1")], "v3"
    )
    assert removed.criterion("communication").clauses == V1.criterion("communication").clauses
    g = apply(
        V1, [Edit(kind="set_guidance", criterion="handling", guidance="Say how to store it.")], "v2"
    )
    assert g.criterion("handling").guidance == "Say how to store it."
    with pytest.raises(ValueError, match="no clause"):
        apply(V1, [Edit(kind="remove_clause", criterion="handling", clause_id="missing")], "v2")
    assert "## communication" in v2.render()


def test_offline_judge_is_deterministic_and_explains() -> None:
    items = generate(60, 7)
    a = OfflineJudge().judge(items, V1)
    b = OfflineJudge().judge(items, V1)
    assert not a.errors
    assert len(a.labels) == len(items) * len(CRITERION_IDS)
    assert [x.model_dump() for x in a.labels] == [x.model_dump() for x in b.labels]
    for lab in a.labels:
        assert lab.rationale
        assert lab.rubric_version == "v1"
        if lab.score < 2:
            assert lab.clauses


def _reply(scores: dict[str, int]) -> dict[str, Any]:
    return {c: {"score": s, "rationale": f"{c} because"} for c, s in scores.items()}


def test_live_judge_with_fake_provider() -> None:
    items = generate(8, 7)

    def responder(req: CompletionRequest) -> Any:
        if items[3].id in (req.metadata or {}).get("item", ""):
            return "not json at all"
        if items[5].id in (req.metadata or {}).get("item", ""):
            return {"correctness": {"score": 2}}  # malformed: missing criteria
        return _reply(dict.fromkeys(CRITERION_IDS, 1))

    fake = FakeProvider(responder)
    run = LiveJudge("fake-model", provider=fake).judge(items, V1)
    assert len(fake.calls) == len(items)
    assert set(run.errors) == {items[3].id, items[5].id}
    assert len(run.labels) == 6 * len(CRITERION_IDS)
    assert all(lab.score == 1 and lab.judge == "live:fake-model" for lab in run.labels)
    # The prompt carries the catalogue facts and the rubric.
    text = fake.calls[0].messages[0].content
    assert items[0].reply in text
    assert "correctness" in text
    assert prompt(items[0], V1) == text


def test_live_judge_needs_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    get_settings.cache_clear()
    try:
        with pytest.raises(LiveUnavailable):
            make_judge("live:claude-test")
    finally:
        get_settings.cache_clear()
    with pytest.raises(ValueError, match="unknown judge"):
        make_judge("bogus")
    assert isinstance(make_judge("offline"), OfflineJudge)
