from __future__ import annotations

import asyncio
import json

import pytest

from evalkit.providers.base import CompletionRequest
from evalkit.providers.fake import FakeProvider, FakeReply
from judge_panel.judges import (
    LIVE_PANEL,
    PAIR_SCHEMA,
    Budget,
    LiveJudge,
    LiveUnavailable,
    check_live,
    pair_prompt,
    point_prompt,
    point_schema,
)
from judge_panel.reference import ReferenceSet
from judge_panel.rubric import DEFAULT_RUBRIC
from judge_panel.schemas import JudgeSpec
from judge_panel.simulate import OFFLINE_PANEL, make_simulated

SPEC = JudgeSpec(id="claude", model="claude-opus-5-5", family="anthropic", label="Claude")


def _point(request: CompletionRequest) -> str:
    props = (request.response_schema or {})["properties"]
    return json.dumps({c: {"rationale": "ok", "score": 1, "confidence": 1.7} for c in props})


class TestSchemasAndPrompts:
    def test_point_schema_is_strict(self) -> None:
        s = point_schema(DEFAULT_RUBRIC.criterion_ids)
        assert s["required"] == DEFAULT_RUBRIC.criterion_ids
        assert s["additionalProperties"] is False
        for v in s["properties"].values():
            assert v["required"] == ["rationale", "score", "confidence"]
            assert v["properties"]["score"]["enum"] == [0, 1, 2]
        assert PAIR_SCHEMA["properties"]["winner"]["enum"] == ["1", "2", "tie"]

    def test_prompts_carry_the_reply_and_rubric(self, small_ref: ReferenceSet) -> None:
        a, b = small_ref.items[0], small_ref.items[1]
        p = point_prompt(a, DEFAULT_RUBRIC)
        assert a.item.reply in p
        assert a.item.request in p
        assert "Catalogue facts" in p
        q = pair_prompt(a, b, DEFAULT_RUBRIC)
        assert q.index(a.item.reply) < q.index(b.item.reply)
        assert DEFAULT_RUBRIC.pairwise_instruction in q

    def test_prompts_do_not_leak_author_or_truth(self, small_ref: ReferenceSet) -> None:
        r = small_ref.items[0]
        p = point_prompt(r, DEFAULT_RUBRIC)
        assert "author" not in p.lower()
        assert r.item.truth["action"] not in p
        assert "contested" not in p


class TestLiveGuard:
    def test_missing_key(self, data_dir: object) -> None:
        for spec in LIVE_PANEL:
            with pytest.raises(LiveUnavailable, match="set "):
                check_live(spec)

    def test_unknown_model(self, data_dir: object) -> None:
        with pytest.raises(LiveUnavailable, match="no provider"):
            check_live(JudgeSpec(id="x1", model="mystery-1", family="x", label="x"))

    def test_budget_reserve_and_settle(self) -> None:
        async def go() -> Budget:
            b = Budget(1.0)
            assert await b.reserve(0.6)
            assert not await b.reserve(0.6)
            await b.settle(0.6, 0.1)
            assert await b.reserve(0.6)
            return b

        b = asyncio.run(go())
        assert b.spent == pytest.approx(0.1)
        assert b.refused == 1

    def test_worst_case_is_an_overestimate(self) -> None:
        cost = Budget.worst_case("claude-opus-5-5", 3000, 8000)
        # 1,500 input tokens at $4/M and 8,000 output tokens at $20/M.
        assert cost == pytest.approx((1500 * 4 + 8000 * 20) / 1e6)


class TestLiveJudge:
    def test_grade_parses_and_clamps(self, small_ref: ReferenceSet) -> None:
        judge = LiveJudge(SPEC, Budget(5.0), FakeProvider(_point))
        labels, res = asyncio.run(judge.grade(small_ref.items[0], DEFAULT_RUBRIC))
        assert res.error is None
        assert [lab.criterion for lab in labels] == DEFAULT_RUBRIC.criterion_ids
        assert all(lab.score == 1 and lab.confidence == 1.0 for lab in labels)
        assert res.cost_usd > 0
        assert judge.budget.spent == pytest.approx(res.cost_usd)

    def test_malformed_and_refused(self, small_ref: ReferenceSet) -> None:
        bad = LiveJudge(SPEC, Budget(5.0), FakeProvider(lambda r: '{"correctness": 1}'))
        labels, res = asyncio.run(bad.grade(small_ref.items[0], DEFAULT_RUBRIC))
        assert labels == []
        assert res.error is not None
        assert res.error[0] == "malformed"
        refuse = LiveJudge(SPEC, Budget(5.0), FakeProvider(lambda r: FakeReply("no", refused=True)))
        labels, res = asyncio.run(refuse.grade(small_ref.items[0], DEFAULT_RUBRIC))
        assert labels == []
        assert res.error is not None
        assert res.error[0] == "refused"

    @pytest.mark.parametrize(("winner", "slot"), [("1", "first"), ("2", "second"), ("tie", "tie")])
    def test_compare(self, small_ref: ReferenceSet, winner: str, slot: str) -> None:
        reply = json.dumps({"rationale": "r", "winner": winner, "confidence": 0.8})
        judge = LiveJudge(SPEC, Budget(5.0), FakeProvider(lambda r: reply))
        verdict, _ = asyncio.run(
            judge.compare(small_ref.items[0], small_ref.items[1], DEFAULT_RUBRIC)
        )
        assert verdict is not None
        assert verdict[0] == slot

    def test_budget_refusal_sends_nothing(self, small_ref: ReferenceSet) -> None:
        fake = FakeProvider(_point)
        judge = LiveJudge(SPEC, Budget(0.001), fake)
        labels, res = asyncio.run(judge.grade(small_ref.items[0], DEFAULT_RUBRIC))
        assert labels == []
        assert res.error is not None
        assert res.error[0] == "budget"
        assert fake.calls == []


class TestSimulated:
    def test_deterministic_and_on_scale(self, small_ref: ReferenceSet) -> None:
        j1 = make_simulated(OFFLINE_PANEL[0], 7)
        j2 = make_simulated(OFFLINE_PANEL[0], 7)
        r = small_ref.items[0]
        assert j1.grade(r, DEFAULT_RUBRIC) == j2.grade(r, DEFAULT_RUBRIC)
        assert all(0 <= lab.score <= 2 for lab in j1.grade(r, DEFAULT_RUBRIC))

    def test_unknown_simulated_judge(self) -> None:
        with pytest.raises(ValueError, match="unknown simulated judge"):
            make_simulated(JudgeSpec(id="zz", model="simulated:zeta", family="Z", label="z"), 7)

    def test_needs_generated_items(self, small_ref: ReferenceSet) -> None:
        r = small_ref.items[0]
        bare = r.model_copy(update={"item": r.item.model_copy(update={"truth": {}})})
        with pytest.raises(ValueError, match="generated items"):
            make_simulated(OFFLINE_PANEL[0], 7).grade(bare, DEFAULT_RUBRIC)
