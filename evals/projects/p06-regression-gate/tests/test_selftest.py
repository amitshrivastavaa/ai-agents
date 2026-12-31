"""The labelled source mutations, applied to a real copy of the agents checkout."""

from __future__ import annotations

from pathlib import Path

import pytest

from evalkit.sut.repo_agents import agents_root
from regression_gate.gate import EXIT_BLOCK, EXIT_PASS, Decision
from regression_gate.mutations import MUTATIONS, MutationError, get_mutation
from regression_gate.selftest import (
    _copy_checkout,
    load_selftest,
    run_mutation,
    run_selftest,
    save_selftest,
)


def test_mutation_catalogue_is_well_formed() -> None:
    ids = [m.id for m in MUTATIONS]
    assert len(ids) == len(set(ids))
    assert {m.expected for m in MUTATIONS} == {Decision.PASS, Decision.BLOCK}
    for m in MUTATIONS:
        assert (m.expected is Decision.BLOCK) == bool(m.expected_rules), m.id
        assert m.title
        assert m.change
        assert m.effect
    with pytest.raises(KeyError):
        get_mutation("nope")


@pytest.mark.parametrize("mutation", MUTATIONS, ids=lambda m: m.id)
def test_every_mutation_applies_to_the_real_source(mutation, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    _copy_checkout(agents_root(), tmp_path)
    before = {p: p.read_bytes() for p in tmp_path.rglob("*.py")}
    mutation.apply(tmp_path)
    changed = {p for p in tmp_path.rglob("*.py") if p.read_bytes() != before[p]}
    assert {p.relative_to(tmp_path).as_posix() for p in changed} == {e.path for e in mutation.edits}
    # A second application must fail: an edit matches exactly once.
    if mutation.edits:
        with pytest.raises(MutationError):
            mutation.apply(tmp_path)


async def test_gate_passes_the_clean_tree_and_blocks_a_loop_budget_cut(
    data_dir: Path,
) -> None:
    clean = await run_mutation(get_mutation("baseline"), data_dir=data_dir, save=False)
    assert clean.ok, clean.problems
    assert clean.actual is Decision.PASS
    assert clean.exit_code == EXIT_PASS
    broken = await run_mutation(get_mutation("loop_budget"), data_dir=data_dir, save=False)
    assert broken.ok, broken.problems
    assert broken.actual is Decision.BLOCK
    assert broken.exit_code == EXIT_BLOCK
    assert broken.tool_call_delta is not None
    assert broken.tool_call_delta < -0.02
    assert not (data_dir / "regression-gate" / "checks").exists(), "--no-save was honoured"


async def test_selftest_report_persists(data_dir: Path) -> None:
    report = await run_selftest([get_mutation("refactor_noop")], data_dir=data_dir, save=False)
    assert report.passed
    assert report.n_ok == 1
    assert report.golden_fingerprint
    assert load_selftest() is None
    save_selftest(report)
    assert load_selftest() == report
