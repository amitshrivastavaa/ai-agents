"""FastAPI dependencies (settings, run store)."""

from __future__ import annotations

from functools import lru_cache
from typing import Annotated

from fastapi import Depends

from evalkit.config import Settings, get_settings
from evalkit.storage import RunStore, create_db_engine


@lru_cache(maxsize=1)
def _store_for(url: str) -> RunStore:
    return RunStore(create_db_engine(url))


def get_store(settings: Annotated[Settings, Depends(get_settings)]) -> RunStore:
    return _store_for(settings.resolved_database_url)


SettingsDep = Annotated[Settings, Depends(get_settings)]
StoreDep = Annotated[RunStore, Depends(get_store)]
