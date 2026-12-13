from __future__ import annotations

import pytest
from pydantic import ValidationError

from evalkit.schemas import AnswerType, Dataset, EvalCase, Expected, TokenUsage
from evalkit.sut.recorder import TrajectoryError, TrajectoryRecorder

from .conftest import make_case


def test_tags_are_sorted_and_deduplicated(case: EvalCase) -> None:
    assert case.strata.tags == ("controlled", "dea")


def test_contracts_are_frozen_and_strict(case: EvalCase) -> None:
    with pytest.raises(ValidationError):
        case.id = "other"  # type: ignore[misc]
    with pytest.raises(ValidationError):
        EvalCase.model_validate({**case.model_dump(), "surprise": 1})


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"answer_type": AnswerType.FREEFORM}, "rubric"),
        ({"answer_type": AnswerType.EXACT}, "require an answer"),
        ({"answer_type": AnswerType.NUMERIC, "answer": 3.0}, "tolerance"),
    ],
)
def test_expected_requires_an_oracle(kwargs: dict[str, object], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        Expected(**kwargs)  # type: ignore[arg-type]


def test_dataset_rejects_duplicate_ids() -> None:
    with pytest.raises(ValidationError, match="duplicate"):
        Dataset(name="golden", version="1.0.0", cases=(make_case("a-1"), make_case("a-1")))


def test_dataset_fingerprint_is_order_independent() -> None:
    a, b = make_case("a-1"), make_case("b-2", category="extraction")
    d1 = Dataset(name="golden", version="1.0.0", cases=(a, b))
    d2 = Dataset(name="golden", version="1.0.0", cases=(b, a))
    assert d1.fingerprint == d2.fingerprint


def test_case_hash_ignores_provenance_timestamp() -> None:
    a = make_case("a-1")
    b = a.model_copy(update={"provenance": a.provenance.model_copy(update={"author": "x"})})
    assert a.content_hash == b.content_hash


def test_usage_addition() -> None:
    total = TokenUsage(input_tokens=10, output_tokens=5, cost_usd=0.1) + TokenUsage(
        input_tokens=1, cache_read_tokens=4, cost_usd=0.05
    )
    assert total.total_tokens == 20
    assert total.cost_usd == pytest.approx(0.15)


def test_recorder_builds_valid_trajectory(agent) -> None:  # type: ignore[no-untyped-def]
    rec = TrajectoryRecorder(trajectory_id="t1", case_id="case-001", agent=agent)
    rec.message("user", "hi")
    call = rec.tool_call("lookup_drug", {"sku_or_ndc": "SKU-42"})
    rec.tool_result(call.call_id, {"dea_schedule": "II"})
    rec.mutation("cart", "update", before={"lines": 0}, after={"lines": 1}, call_id=call.call_id)
    rec.message("assistant", "block", usage=TokenUsage(input_tokens=3, output_tokens=2))
    traj = rec.finish("block", final_state={"cart": {"lines": 1}})

    assert [s.index for s in traj.steps] == list(range(5))
    assert traj.tool_calls[0].tool_name == "lookup_drug"
    assert traj.tool_results[0].tool_name == "lookup_drug"
    assert traj.usage.total_tokens == 5
    assert traj.duration_ms is not None
    # Round-trips through JSON (persistence path).
    assert type(traj).model_validate_json(traj.model_dump_json()) == traj


def test_recorder_rejects_unanswered_calls(agent) -> None:  # type: ignore[no-untyped-def]
    rec = TrajectoryRecorder(trajectory_id="t1", case_id="c", agent=agent)
    rec.tool_call("x", {})
    with pytest.raises(TrajectoryError, match="unanswered"):
        rec.finish(None)
    with pytest.raises(TrajectoryError, match="unknown"):
        rec.tool_result("nope", None)
