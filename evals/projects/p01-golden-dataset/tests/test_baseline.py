"""Baselines: agent specs, determinism, persistence and paired diffs."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from sqlalchemy import create_engine

from evalkit.schemas import Split, Verdict
from evalkit.storage import RunStore
from evalkit.sut import ModelAgent, NoisyOracleAgent, OracleAgent
from golden_dataset.baseline import (
    AgentSpecError,
    baseline_run_id,
    diff_baselines,
    find_baseline,
    list_baselines,
    make_agent,
    run_baseline,
    save_baseline,
)
from golden_dataset.builder import BuildResult, write
from golden_dataset.repository import DatasetRepository, LoadedDataset


@pytest.fixture
def loaded(small_build: BuildResult, tmp_path: Path) -> LoadedDataset:
    write(small_build, tmp_path / "datasets" / "unit-golden" / "1.0.0")
    return DatasetRepository(tmp_path, include_packaged=False).load("unit-golden")


def test_make_agent_specs() -> None:
    assert isinstance(make_agent("oracle"), OracleAgent)
    assert isinstance(make_agent("noisy:0.25"), NoisyOracleAgent)
    assert isinstance(make_agent("model:fake-small@low"), ModelAgent)
    for bad in ("noisy:2", "model:", "model:fake-small@turbo", "gpt", "noisy:abc"):
        with pytest.raises(AgentSpecError):
            make_agent(bad)


def test_oracle_baseline_is_perfect(loaded: LoadedDataset) -> None:
    b = asyncio.run(run_baseline(loaded, "oracle", split=None, seed=1))
    assert b.run.summary is not None
    assert b.run.summary.pass_rate.value == 1.0
    assert len(b.outcomes) == len(loaded.dataset.cases)
    assert b.run.dataset_fingerprint == loaded.manifest.fingerprint


def test_noisy_baseline_is_deterministic(loaded: LoadedDataset) -> None:
    a = asyncio.run(run_baseline(loaded, "noisy:0.3", split=None, seed=5))
    b = asyncio.run(run_baseline(loaded, "noisy:0.3", split=None, seed=5))
    assert a.run_id == b.run_id == baseline_run_id(loaded, "noisy:0.3", None, 5)
    assert a.outcomes == b.outcomes
    assert 0.4 < a.run.summary.pass_rate.value < 0.95  # type: ignore[union-attr]
    c = asyncio.run(run_baseline(loaded, "noisy:0.3", split=None, seed=6))
    assert c.run_id != a.run_id


def test_split_selection(loaded: LoadedDataset) -> None:
    b = asyncio.run(run_baseline(loaded, "oracle", split=Split.HOLDOUT, seed=1))
    assert len(b.outcomes) == len(loaded.dataset.by_split(Split.HOLDOUT))


def test_model_agent_failures_are_graded_not_crashed(loaded: LoadedDataset) -> None:
    """The fake model returns non-JSON; every case must FAIL with a recorded reason."""
    b = asyncio.run(run_baseline(loaded, "model:fake-small", split=Split.DEV, seed=1))
    assert {o.verdict for o in b.outcomes} == {Verdict.FAIL}
    assert all("answer.missing" in o.findings for o in b.outcomes)
    assert b.run.summary.usage.total_tokens > 0  # type: ignore[union-attr]


def test_persistence_and_store(loaded: LoadedDataset, tmp_path: Path) -> None:
    store = RunStore(create_engine(f"sqlite:///{tmp_path / 'runs.db'}"))
    b = asyncio.run(run_baseline(loaded, "noisy:0.1", split=None, seed=2, store=store))
    path = save_baseline(b, tmp_path)
    assert path.name == f"{b.run_id}.json"
    assert find_baseline(tmp_path, b.run_id) == b
    assert [x.run_id for x in list_baselines(tmp_path, "unit-golden")] == [b.run_id]
    assert store.get_run(b.run_id).project == "golden-dataset"
    assert len(store.get_results(b.run_id)) == len(b.outcomes)
    with pytest.raises(LookupError):
        find_baseline(tmp_path, "p01-missing")


def test_diff_matches_known_flips(loaded: LoadedDataset) -> None:
    oracle = asyncio.run(run_baseline(loaded, "oracle", split=None, seed=3))
    noisy = asyncio.run(run_baseline(loaded, "noisy:0.3", split=None, seed=3))
    d = diff_baselines(oracle, noisy)
    failed = sorted(o.case_id for o in noisy.outcomes if o.verdict is Verdict.FAIL)
    assert d.regressions == failed
    assert d.fixes == []
    assert d.n_paired == len(oracle.outcomes)
    assert d.pass_rate_a == 1.0
    assert d.delta == pytest.approx(d.pass_rate_b - 1.0)
    assert d.delta_lower <= d.delta <= d.delta_upper < 0
    assert d.mcnemar_p < 0.01
    assert d.same_dataset
    assert sum(s.n for s in d.strata) == d.n_paired
    reverse = diff_baselines(noisy, oracle)
    assert reverse.fixes == failed
    assert reverse.regressions == []


def test_diff_of_identical_runs_is_null(loaded: LoadedDataset) -> None:
    a = asyncio.run(run_baseline(loaded, "noisy:0.2", split=None, seed=4))
    d = diff_baselines(a, a)
    assert d.delta == 0
    assert d.mcnemar_p == 1.0
    assert not d.regressions
