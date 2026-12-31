"""Repository over runs and results. The only module that touches SQL."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from evalkit.schemas.grade import Grade
from evalkit.schemas.run import EvalRun
from evalkit.schemas.trajectory import Trajectory
from evalkit.storage.db import ResultRow, RunRow, init_db


class RunNotFoundError(LookupError):
    pass


@dataclass(frozen=True, slots=True)
class CaseResult:
    grade: Grade
    trajectory: Trajectory | None


class RunStore:
    def __init__(self, engine: Engine, *, create_schema: bool = True) -> None:
        if create_schema:
            init_db(engine)
        self._sessions = sessionmaker(engine, expire_on_commit=False)

    def _session(self) -> Session:
        return self._sessions()

    # ── runs ────────────────────────────────────────────────────────────
    def save_run(self, run: EvalRun) -> None:
        """Insert or update a run (upsert by ``run_id``)."""
        with self._session() as s, s.begin():
            row = s.get(RunRow, run.run_id) or RunRow(run_id=run.run_id)
            row.project = run.project
            row.suite = run.suite
            row.agent_label = run.agent.label
            row.status = run.status.value
            row.config_hash = run.config_hash
            row.dataset_fingerprint = run.dataset_fingerprint
            row.git_sha = run.git_sha
            row.pass_rate = run.summary.pass_rate.value if run.summary else None
            row.started_at = run.started_at
            row.finished_at = run.finished_at
            row.payload = run.model_dump(mode="json")
            s.add(row)

    def get_run(self, run_id: str) -> EvalRun:
        with self._session() as s:
            row = s.get(RunRow, run_id)
            if row is None:
                raise RunNotFoundError(run_id)
            return EvalRun.model_validate(row.payload)

    def list_runs(self, *, project: str | None = None, limit: int = 50) -> list[EvalRun]:
        stmt = select(RunRow).order_by(RunRow.started_at.desc()).limit(limit)
        if project:
            stmt = stmt.where(RunRow.project == project)
        with self._session() as s:
            return [EvalRun.model_validate(r.payload) for r in s.scalars(stmt)]

    # ── results ─────────────────────────────────────────────────────────
    def add_results(self, run_id: str, results: Sequence[CaseResult]) -> None:
        with self._session() as s, s.begin():
            if s.get(RunRow, run_id) is None:
                raise RunNotFoundError(run_id)
            s.add_all(
                ResultRow(
                    run_id=run_id,
                    case_id=r.grade.case_id,
                    verdict=r.grade.verdict.value,
                    score=r.grade.score,
                    grade=r.grade.model_dump(mode="json"),
                    trajectory=r.trajectory.model_dump(mode="json") if r.trajectory else None,
                )
                for r in results
            )

    def get_results(self, run_id: str) -> list[CaseResult]:
        stmt = select(ResultRow).where(ResultRow.run_id == run_id).order_by(ResultRow.case_id)
        with self._session() as s:
            return [
                CaseResult(
                    grade=Grade.model_validate(r.grade),
                    trajectory=Trajectory.model_validate(r.trajectory) if r.trajectory else None,
                )
                for r in s.scalars(stmt)
            ]
