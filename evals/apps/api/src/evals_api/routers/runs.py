from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from evalkit.schemas import EvalRun, Grade, Trajectory
from evalkit.storage.store import RunNotFoundError
from evals_api.deps import StoreDep

router = APIRouter(prefix="/runs", tags=["runs"])


class CaseResultOut(BaseModel):
    grade: Grade
    trajectory: Trajectory | None


@router.get("", response_model=list[EvalRun])
def list_runs(
    store: StoreDep,
    project: str | None = None,
    limit: int = Query(default=50, ge=1, le=500),
) -> list[EvalRun]:
    return store.list_runs(project=project, limit=limit)


@router.get("/{run_id}", response_model=EvalRun)
def get_run(run_id: str, store: StoreDep) -> EvalRun:
    try:
        return store.get_run(run_id)
    except RunNotFoundError:
        raise HTTPException(status_code=404, detail=f"run {run_id!r} not found") from None


@router.get("/{run_id}/results", response_model=list[CaseResultOut])
def get_results(run_id: str, store: StoreDep) -> list[CaseResultOut]:
    try:
        store.get_run(run_id)
    except RunNotFoundError:
        raise HTTPException(status_code=404, detail=f"run {run_id!r} not found") from None
    return [
        CaseResultOut(grade=r.grade, trajectory=r.trajectory) for r in store.get_results(run_id)
    ]
