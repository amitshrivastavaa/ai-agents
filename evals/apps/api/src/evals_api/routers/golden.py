"""Project 01 — Golden Dataset & Baseline Engine.

Read-only views of built datasets (manifests, audits, paged cases) and of
recorded baselines. Building, ingesting and running baselines stay in the
``golden-dataset`` CLI, where they are reviewed and committed.

Holdout cases are listed but their contents are redacted unless
``EVALKIT_EXPOSE_HOLDOUT`` is set.
"""

from __future__ import annotations

from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from evalkit.schemas import Difficulty, EvalCase, EvalRun, Split, Strata
from evals_api.deps import SettingsDep
from golden_dataset.audit import AuditReport, audit
from golden_dataset.baseline import (
    Baseline,
    BaselineDiff,
    diff_baselines,
    find_baseline,
    list_baselines,
)
from golden_dataset.manifest import DatasetManifest
from golden_dataset.repository import (
    DatasetNotFoundError,
    DatasetRef,
    DatasetRepository,
    IntegrityError,
    LoadedDataset,
    load_dir,
)

router = APIRouter(prefix="/golden", tags=["golden-dataset"])


class DatasetSummary(BaseModel):
    name: str
    version: str
    description: str
    packaged: bool
    created_at: datetime
    fingerprint: str
    total: int
    by_split: dict[str, int]
    n_strata: int
    signed: bool
    lineage: int


class CaseOut(BaseModel):
    id: str
    strata: Strata
    split: Split
    redacted: bool
    """True for holdout cases when holdout exposure is off; content fields are then null."""
    input: str | None
    context: dict[str, Any] | None
    expected: dict[str, Any] | None
    provenance: dict[str, Any]


class CasePage(BaseModel):
    total: int
    offset: int
    limit: int
    items: list[CaseOut]


class BaselineSummary(BaseModel):
    run_id: str
    dataset: str
    version: str
    fingerprint: str
    split: Split | None
    agent_spec: str
    seed: int
    created_at: datetime
    git_sha: str | None
    run: EvalRun


# ── loading (cached by file identity) ─────────────────────────────────────


def _file_key(path: Path) -> tuple[str, int, int]:
    m, c = path / "manifest.json", path / "cases.jsonl"
    return str(path), m.stat().st_mtime_ns, c.stat().st_mtime_ns


@lru_cache(maxsize=16)
def _load_cached(
    key: tuple[str, int, int], name: str, version: str, packaged: bool, signing_key: bytes | None
) -> LoadedDataset:
    return load_dir(DatasetRef(name, version, Path(key[0]), packaged), signing_key=signing_key)


def _repo(settings: SettingsDep) -> DatasetRepository:
    key = settings.signing_key.get_secret_value().encode() if settings.signing_key else None
    return DatasetRepository(settings.data_dir, signing_key=key)


def _load(settings: SettingsDep, name: str, version: str) -> LoadedDataset:
    repo = _repo(settings)
    try:
        ref = repo.resolve(name, version)
        return _load_cached(
            _file_key(ref.path), ref.name, ref.version, ref.packaged, repo.signing_key
        )
    except DatasetNotFoundError:
        raise HTTPException(404, f"dataset {name}@{version} not found") from None
    except IntegrityError as exc:
        raise HTTPException(
            409, f"dataset {name}@{version} failed integrity checks: {exc}"
        ) from None


@lru_cache(maxsize=16)
def _audit_cached(
    key: tuple[str, int, int], name: str, version: str, packaged: bool, signing_key: bytes | None
) -> AuditReport:
    loaded = _load_cached(key, name, version, packaged, signing_key)
    return audit(loaded.dataset, loaded.manifest)


def _case_out(c: EvalCase, expose_holdout: bool) -> CaseOut:
    redact = c.split is Split.HOLDOUT and not expose_holdout
    return CaseOut(
        id=c.id,
        strata=c.strata,
        split=c.split,
        redacted=redact,
        input=None if redact else c.input,
        context=None if redact else c.context,
        expected=None if redact else c.expected.model_dump(mode="json"),
        provenance=c.provenance.model_dump(mode="json"),
    )


# ── datasets ──────────────────────────────────────────────────────────────


@router.get("/datasets", response_model=list[DatasetSummary])
def list_datasets(settings: SettingsDep) -> list[DatasetSummary]:
    out = []
    for ref in _repo(settings).list():
        loaded = _load(settings, ref.name, ref.version)
        m = loaded.manifest
        out.append(
            DatasetSummary(
                name=m.name,
                version=m.version,
                description=m.description,
                packaged=ref.packaged,
                created_at=m.created_at,
                fingerprint=m.fingerprint,
                total=m.counts.total,
                by_split=m.counts.by_split,
                n_strata=len(m.counts.by_stratum),
                signed=m.signature is not None,
                lineage=len(m.lineage),
            )
        )
    return out


@router.get("/datasets/{name}/{version}", response_model=DatasetManifest)
def get_manifest(name: str, version: str, settings: SettingsDep) -> DatasetManifest:
    return _load(settings, name, version).manifest


@router.get("/datasets/{name}/{version}/audit", response_model=AuditReport)
def get_audit(name: str, version: str, settings: SettingsDep) -> AuditReport:
    loaded = _load(settings, name, version)
    ref = loaded.ref
    return _audit_cached(
        _file_key(ref.path), ref.name, ref.version, ref.packaged, _repo(settings).signing_key
    )


@router.get("/datasets/{name}/{version}/cases", response_model=CasePage)
def list_cases(
    name: str,
    version: str,
    settings: SettingsDep,
    split: Split | None = None,
    category: str | None = None,
    difficulty: Difficulty | None = None,
    tag: str | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> CasePage:
    cases = list(_load(settings, name, version).dataset.cases)
    if split is not None:
        cases = [c for c in cases if c.split is split]
    if category is not None:
        cases = [c for c in cases if c.strata.category == category]
    if difficulty is not None:
        cases = [c for c in cases if c.strata.difficulty is difficulty]
    if tag is not None:
        cases = [c for c in cases if tag in c.strata.tags]
    if q:
        needle = q.casefold()
        expose = settings.expose_holdout
        cases = [
            c
            for c in cases
            if needle in c.id.casefold()
            or ((expose or c.split is not Split.HOLDOUT) and needle in c.input.casefold())
        ]
    page = cases[offset : offset + limit]
    return CasePage(
        total=len(cases),
        offset=offset,
        limit=limit,
        items=[_case_out(c, settings.expose_holdout) for c in page],
    )


@router.get("/datasets/{name}/{version}/cases/{case_id}", response_model=CaseOut)
def get_case(name: str, version: str, case_id: str, settings: SettingsDep) -> CaseOut:
    for c in _load(settings, name, version).dataset.cases:
        if c.id == case_id:
            return _case_out(c, settings.expose_holdout)
    raise HTTPException(404, f"case {case_id!r} not found in {name}@{version}")


# ── baselines ─────────────────────────────────────────────────────────────


@router.get("/baselines", response_model=list[BaselineSummary])
def get_baselines(settings: SettingsDep, dataset: str | None = None) -> list[BaselineSummary]:
    return [
        BaselineSummary.model_validate(b.model_dump(exclude={"outcomes"}))
        for b in list_baselines(settings.data_dir, dataset)
    ]


@router.get("/baselines/{run_id}", response_model=Baseline)
def get_baseline(run_id: str, settings: SettingsDep) -> Baseline:
    try:
        return find_baseline(settings.data_dir, run_id)
    except LookupError:
        raise HTTPException(404, f"baseline {run_id!r} not found") from None


@router.get("/diff", response_model=BaselineDiff)
def get_diff(a: str, b: str, settings: SettingsDep) -> BaselineDiff:
    try:
        return diff_baselines(
            find_baseline(settings.data_dir, a),
            find_baseline(settings.data_dir, b),
            seed=settings.global_seed,
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from None
