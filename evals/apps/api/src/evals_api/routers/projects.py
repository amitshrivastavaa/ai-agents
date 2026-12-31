from __future__ import annotations

from fastapi import APIRouter, HTTPException

from evalkit.registry import PROJECTS, ProjectInfo, get_project

router = APIRouter(prefix="/projects", tags=["projects"])


@router.get("", response_model=list[ProjectInfo])
def list_projects() -> tuple[ProjectInfo, ...]:
    return PROJECTS


@router.get("/{slug}", response_model=ProjectInfo)
def project_detail(slug: str) -> ProjectInfo:
    try:
        return get_project(slug)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"unknown project {slug!r}") from None
