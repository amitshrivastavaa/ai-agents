"""Seed a clearly-labelled demo run so the UI can be exercised locally.

Writes one run with suite ``demo`` and agent ``demo-agent``; it is not real
eval data. Refuses to run when ``EVALKIT_ENV=prod``.

Usage: ``uv run python -m evals_api.dev_seed``
"""

from __future__ import annotations

import sys

from evalkit.config import get_settings
from evalkit.hashing import rng, stable_hash
from evalkit.schemas import (
    AgentIdentity,
    EvalRun,
    Finding,
    Grade,
    MetricScore,
    RunStatus,
    Severity,
    TokenUsage,
    Verdict,
)
from evalkit.schemas._base import utcnow
from evalkit.stats import summarize_grades
from evalkit.storage import CaseResult, RunStore, create_db_engine


def main() -> int:
    settings = get_settings()
    if settings.env == "prod":
        sys.stderr.write("refusing to seed demo data in prod\n")
        return 1
    store = RunStore(create_db_engine(settings.resolved_database_url))
    r = rng(settings.global_seed, "dev-seed")
    agent = AgentIdentity(name="demo-agent", version="0.0.1", model="fake-large")
    config = {"demo": True}
    run_id = f"demo-{stable_hash(config, length=8)}"
    grades: list[Grade] = []
    strata: dict[str, str] = {}
    for i in range(40):
        ok = r.random() < 0.8
        case_id = f"demo-{i:03d}"
        strata[case_id] = ["procurement/easy", "compliance/hard"][i % 2]
        grades.append(
            Grade(
                case_id=case_id,
                grader="demo@0",
                verdict=Verdict.PASS if ok else Verdict.FAIL,
                score=1.0 if ok else 0.0,
                metrics=(MetricScore(name="tool_order_accuracy", value=r.uniform(0.7, 1.0)),),
                findings=()
                if ok
                else (
                    Finding(
                        code="tool.out_of_order",
                        message="demo finding",
                        severity=Severity.MAJOR,
                        step_index=2,
                    ),
                ),
            )
        )
    usage = TokenUsage(input_tokens=120_000, output_tokens=18_000, cost_usd=0.84)
    run = EvalRun(
        run_id=run_id,
        project="trajectory-grader",
        suite="demo",
        agent=agent,
        config=config,
        config_hash=stable_hash(config),
        seed=settings.global_seed,
        status=RunStatus.SUCCEEDED,
        finished_at=utcnow(),
        summary=summarize_grades(grades, strata_by_case=strata, usage=usage),
    )
    try:
        store.get_run(run_id)
        sys.stdout.write(f"demo run {run_id} already present\n")
        return 0
    except LookupError:
        pass
    store.save_run(run.model_copy(update={"status": RunStatus.RUNNING, "summary": None}))
    store.add_results(run_id, [CaseResult(grade=g, trajectory=None) for g in grades])
    store.save_run(run)
    sys.stdout.write(f"seeded demo run {run_id}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
