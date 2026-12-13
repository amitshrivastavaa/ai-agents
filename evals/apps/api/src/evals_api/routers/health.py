from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from evalkit import SCHEMA_VERSION, __version__
from evals_api.deps import SettingsDep

router = APIRouter(tags=["health"])


class Health(BaseModel):
    status: str
    version: str
    schema_version: str
    env: str
    providers: dict[str, bool]


@router.get("/health", response_model=Health)
def health(settings: SettingsDep) -> Health:
    return Health(
        status="ok",
        version=__version__,
        schema_version=SCHEMA_VERSION,
        env=settings.env,
        providers={
            "anthropic": settings.anthropic_api_key is not None,
            "openai": settings.openai_api_key is not None,
            "google": settings.google_api_key is not None,
        },
    )
