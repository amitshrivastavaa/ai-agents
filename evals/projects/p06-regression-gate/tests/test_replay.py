"""Cassette replay of the packaged goldens against this checkout."""

from __future__ import annotations

from pathlib import Path

import pytest

from regression_gate.cassette import RequestFingerprint
from regression_gate.compare import compare
from regression_gate.gate import Decision, decide
from regression_gate.golden import GoldenCase, GoldenStore
from regression_gate.policy import GatePolicy
from regression_gate.replay import (
    baseline_from_golden,
    read_result,
    read_trajectories,
    replay,
    write_result,
    write_trajectories,
)

SLICE = 12


def _ids(golden: GoldenStore) -> list[str]:
    # A mixed slice: both packs.
    by_pack: dict[str, list[str]] = {}
    for c in golden.cases:
        by_pack.setdefault(c.pack, []).append(c.case_id)
    return [cid for ids in by_pack.values() for cid in ids[: SLICE // 2]]


def _tamper_system(case: GoldenCase) -> GoldenCase:
    """Pretend the golden was recorded with a different system prompt."""
    first = case.exchanges[0]
    request: RequestFingerprint = first.request.model_copy(update={"system": "0" * 16})
    return case.model_copy(
        update={"exchanges": (first.model_copy(update={"request": request}), *case.exchanges[1:])}
    )


def test_baseline_regrades_every_golden_as_approved(golden: GoldenStore) -> None:
    base = baseline_from_golden(golden)
    assert base.kind == "golden"
    assert base.golden_fingerprint == golden.manifest.fingerprint
    assert len(base.outcomes) == golden.manifest.n_cases
    assert all(o.passed and o.digest == golden.by_id()[o.case_id].digest for o in base.outcomes)


async def test_unchanged_checkout_replays_exactly(golden: GoldenStore) -> None:
    ids = _ids(golden)
    result, trajectories = await replay(golden, case_ids=ids, concurrency=4)
    assert [o.case_id for o in result.outcomes] == sorted(ids)
    assert set(trajectories) == set(ids)
    goldens = golden.by_id()
    for o in result.outcomes:
        assert o.status == "ok"
        assert o.passed
        assert o.divergence is None
        assert o.fallback_turns == 0
        assert o.digest == goldens[o.case_id].digest, "replay reproduced the golden behaviour"


async def test_divergence_is_handed_to_the_driver(golden: GoldenStore) -> None:
    target = _ids(golden)[0]
    tampered = golden.model_copy(
        update={
            "cases": tuple(_tamper_system(c) if c.case_id == target else c for c in golden.cases)
        }
    )
    result, _ = await replay(tampered, case_ids=[target])
    (o,) = result.outcomes
    assert o.status == "ok"
    assert o.passed
    assert o.divergence is not None
    assert o.divergence.kind == "system_prompt"
    assert o.divergence.turn == 0
    assert o.fallback_turns >= 1


async def test_divergence_without_fallback_is_unreplayable_and_blocks(
    golden: GoldenStore,
) -> None:
    target = _ids(golden)[0]
    tampered = golden.model_copy(
        update={
            "cases": tuple(_tamper_system(c) if c.case_id == target else c for c in golden.cases)
        }
    )
    ids = _ids(golden)
    result, trajectories = await replay(tampered, case_ids=ids, on_divergence="fail")
    by_id = {o.case_id: o for o in result.outcomes}
    assert by_id[target].status == "unreplayable"
    assert target not in trajectories
    base = baseline_from_golden(golden)
    base = base.model_copy(
        update={"outcomes": tuple(o for o in base.outcomes if o.case_id in set(ids))}
    )
    policy = GatePolicy(min_paired=1)
    comparison = compare(base, result, policy)
    assert comparison.n_unreplayable == 1
    assert comparison.n_paired == len(ids) - 1
    decision, reasons = decide(comparison, policy)
    assert decision is Decision.BLOCK
    assert [r.rule for r in reasons if r.level == "block"] == ["coverage"]


async def test_repeats_record_agreement(golden: GoldenStore) -> None:
    ids = _ids(golden)[:2]
    result, _ = await replay(golden, case_ids=ids, repeats=3)
    assert result.repeats == 3
    assert all(o.runs == 3 and o.agreeing == 3 and not o.flaky for o in result.outcomes)


async def test_invalid_repeats_rejected(golden: GoldenStore) -> None:
    with pytest.raises(ValueError, match="repeats"):
        await replay(golden, repeats=0)


async def test_results_and_trajectories_roundtrip(golden: GoldenStore, tmp_path: Path) -> None:
    ids = _ids(golden)[:3]
    result, trajectories = await replay(golden, case_ids=ids)
    assert read_result(write_result(result, tmp_path / "r.json")) == result
    assert read_trajectories(write_trajectories(trajectories, tmp_path / "t.json.gz")) == (
        trajectories
    )
