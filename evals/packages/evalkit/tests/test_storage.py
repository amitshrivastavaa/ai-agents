from __future__ import annotations

import pytest

from evalkit.hashing import stable_hash
from evalkit.schemas import AgentIdentity, EvalRun, Grade, RunStatus, Verdict
from evalkit.stats import summarize_grades
from evalkit.storage import CaseResult, RunStore, create_db_engine
from evalkit.storage.store import RunNotFoundError


@pytest.fixture
def store(tmp_path) -> RunStore:  # type: ignore[no-untyped-def]
    return RunStore(create_db_engine(f"sqlite:///{tmp_path / 'test.db'}"))


def test_run_roundtrip(store: RunStore, agent: AgentIdentity) -> None:
    run = EvalRun(
        run_id="r1",
        project="golden-dataset",
        suite="smoke",
        agent=agent,
        config={"k": 1},
        config_hash=stable_hash({"k": 1}),
        seed=1,
    )
    store.save_run(run)
    grades = [Grade(case_id="a", grader="g@1", verdict=Verdict.PASS, score=1.0)]
    store.add_results("r1", [CaseResult(grade=g, trajectory=None) for g in grades])
    done = run.model_copy(
        update={"status": RunStatus.SUCCEEDED, "summary": summarize_grades(grades)}
    )
    store.save_run(done)

    assert store.get_run("r1") == done
    assert [r.run_id for r in store.list_runs(project="golden-dataset")] == ["r1"]
    assert store.list_runs(project="other") == []
    assert store.get_results("r1")[0].grade == grades[0]


def test_missing_run(store: RunStore) -> None:
    with pytest.raises(RunNotFoundError):
        store.get_run("nope")
    with pytest.raises(RunNotFoundError):
        store.add_results("nope", [])
