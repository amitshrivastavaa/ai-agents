from __future__ import annotations

import asyncio

import pytest

from evalkit.grading import AnswerGrader
from evalkit.providers import FakeProvider, FakeReply
from evalkit.runner import run_suite
from evalkit.schemas import (
    AgentIdentity,
    AnswerType,
    EvalCase,
    Expected,
    Provenance,
    RunStatus,
    Strata,
    Trajectory,
    Verdict,
)
from evalkit.storage import RunStore, create_db_engine
from evalkit.sut import ModelAgent, NoisyOracleAgent, OracleAgent, RunContext, answer_schema


def cases(n: int = 20) -> list[EvalCase]:
    return [
        EvalCase(
            id=f"case-{i:03d}",
            input=f"What is {i} + 1?",
            expected=Expected(answer_type=AnswerType.NUMERIC, answer=i + 1, tolerance=0),
            strata=Strata(category="math" if i % 2 else "other"),
            provenance=Provenance(source="test"),
        )
        for i in range(n)
    ]


async def test_oracle_passes_everything(tmp_path) -> None:  # type: ignore[no-untyped-def]
    store = RunStore(create_db_engine(f"sqlite:///{tmp_path / 'r.db'}"))
    res = await run_suite(
        OracleAgent(),
        cases(),
        AnswerGrader(),
        run_id="r1",
        project="p",
        suite="s",
        seed=1,
        store=store,
    )
    assert res.run.status is RunStatus.SUCCEEDED
    assert res.run.summary is not None
    assert res.run.summary.pass_rate.value == 1.0
    assert set(res.run.summary.slices) == {"math/medium", "other/medium"}
    assert store.get_run("r1") == res.run
    assert len(store.get_results("r1")) == 20


async def test_noisy_oracle_is_deterministic() -> None:
    agent = NoisyOracleAgent(0.3)
    a = await run_suite(
        agent, cases(200), AnswerGrader(), run_id="a", project="p", suite="s", seed=7
    )
    b = await run_suite(
        agent, cases(200), AnswerGrader(), run_id="b", project="p", suite="s", seed=7
    )
    assert [g.verdict for g in a.grades] == [g.verdict for g in b.grades]
    assert a.run.summary is not None
    assert 0.6 < a.run.summary.pass_rate.value < 0.8


class Exploding:
    identity = AgentIdentity(name="boom", version="1")

    async def run(self, case: EvalCase, ctx: RunContext) -> Trajectory:
        if case.id.endswith("1"):
            raise RuntimeError("harness down")
        if case.id.endswith("2"):
            await asyncio.sleep(10)
        return await OracleAgent().run(case, ctx)


async def test_harness_failures_are_errors_not_fails() -> None:
    res = await run_suite(
        Exploding(),
        cases(10),
        AnswerGrader(),
        run_id="x",
        project="p",
        suite="s",
        seed=1,
        timeout_s=0.2,
    )
    verdicts = {g.case_id: g.verdict for g in res.grades}
    assert verdicts["case-001"] is Verdict.ERROR
    assert verdicts["case-002"] is Verdict.ERROR
    assert res.run.summary is not None
    assert res.run.summary.n_errored == 2
    assert res.run.summary.pass_rate.n == 8
    assert res.run.summary.pass_rate.value == 1.0


async def test_model_agent_structured_output_and_cost() -> None:
    provider = FakeProvider(lambda req: {"answer": int(req.messages[0].content.split()[2]) + 1})
    agent = ModelAgent(provider, model="fake-large", effort="low")
    res = await run_suite(
        agent, cases(5), AnswerGrader(), run_id="m", project="p", suite="s", seed=1
    )
    assert all(g.passed for g in res.grades)
    assert res.run.summary is not None
    assert res.run.summary.usage.cost_usd > 0
    req = provider.calls[0]
    assert req.response_schema == answer_schema(cases(1)[0])
    assert req.effort == "low"


async def test_model_agent_refusal_and_bad_json_fail_the_case() -> None:
    replies = iter([FakeReply("no", refused=True), "not json", '{"other": 1}'])
    agent = ModelAgent(FakeProvider(lambda req: next(replies)), model="fake-large")
    res = await run_suite(
        agent, cases(3), AnswerGrader(), run_id="m", project="p", suite="s", seed=1, concurrency=1
    )
    assert [g.verdict for g in res.grades] == [Verdict.FAIL] * 3
    kinds = [r.trajectory.steps[-1].error_type for r in res.results]  # type: ignore[union-attr]
    assert kinds == ["refusal", "structured_output", "structured_output"]
    # Every call was billed, including the one whose output could not be parsed.
    assert all(r.trajectory.usage.total_tokens > 0 for r in res.results)  # type: ignore[union-attr]


def test_answer_schema_requires_context() -> None:
    c = cases(1)[0]
    s = c.model_copy(
        update={"expected": Expected(answer_type=AnswerType.STRUCTURED, answer={"a": 1})}
    )
    with pytest.raises(ValueError, match="answer_schema"):
        answer_schema(s)
