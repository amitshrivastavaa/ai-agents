"""Project 08 — Human-Judge Disagreement Miner.

* label sets: the synthetic expert panel, or labels you upload (native JSON,
  CSV, Label Studio), optionally with your own judge's labels;
* studies (``POST /studies``): mine judge–human disagreements, cluster them,
  draft rubric revisions, gate each on held-out labels, and report v1 against
  the final rubric once on untouched test items;
* the explorer: every disagreement with both rationales, and per item the
  human labels, the judge's labels under each rubric and the exact prompt;
* the self-test.

Everything runs offline except studies whose judge or drafter is ``live:<model>``.
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
from dataclasses import asdict
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi import Path as PathParam
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from disagreement_miner import labels as store
from disagreement_miner.annotators import PANEL
from disagreement_miner.features import SPECS, extract
from disagreement_miner.judge import LiveUnavailable, OfflineJudge, prompt
from disagreement_miner.mining import AnnotatorStats, Cluster
from disagreement_miner.rubric import PLANTED_GAPS, V1, Rubric
from disagreement_miner.rubric_draft import Proposal
from disagreement_miner.schemas import CRITERIA, Criterion, HumanLabel, Item, LabelSet
from disagreement_miner.selftest import MinerSelfTest, load_selftest, save_selftest, selftest
from disagreement_miner.study import (
    DisagreementRow,
    FinalCriterion,
    Round,
    Study,
    StudyConfig,
    StudySummary,
    assign_splits,
    list_studies,
    load_study,
    run_study,
    save_study,
)
from evals_api.deps import SettingsDep

router = APIRouter(prefix="/disagreement-miner", tags=["disagreement-miner"])

StudyId = Annotated[str, PathParam(pattern=r"^st-[0-9a-f]{10}$")]
LabelSetId = Annotated[str, PathParam(pattern=r"^ls-(syn|in)-[0-9a-f]{8}$")]

MAX_UPLOAD = 20_000_000
"""Characters accepted in one upload field."""


# ── overview ──────────────────────────────────────────────────────────────


class DmPersona(BaseModel):
    id: str
    name: str
    role: str
    strict: float
    lenient: float
    careless: float
    deadline_view: str


class DmFeature(BaseModel):
    id: str
    kind: Literal["bool", "number"]
    yes: str
    no: str
    context: bool


class DmGap(BaseModel):
    id: str
    criterion: str
    direction: str
    truth: str
    about: str


class DmOverview(BaseModel):
    criteria: list[Criterion]
    panel: list[DmPersona]
    features: list[DmFeature]
    planted_gaps: list[DmGap]
    rubric_v1: Rubric
    datasets: int
    studies: int
    latest_study: StudySummary | None
    selftest: MinerSelfTest | None


@router.get("/overview", response_model=DmOverview)
def get_overview(settings: SettingsDep) -> DmOverview:
    studies = list_studies(settings.data_dir)
    return DmOverview(
        criteria=list(CRITERIA),
        panel=[DmPersona(**asdict(p)) for p in PANEL],
        features=[
            DmFeature(id=s.id, kind=s.kind, yes=s.yes, no=s.no, context=s.context) for s in SPECS
        ],
        planted_gaps=[DmGap(id=k, **v) for k, v in PLANTED_GAPS.items()],
        rubric_v1=V1,
        datasets=len(store.list_sets(settings.data_dir)),
        studies=len(studies),
        latest_study=studies[0] if studies else None,
        selftest=load_selftest(settings.data_dir),
    )


# ── label sets ────────────────────────────────────────────────────────────


class DmSyntheticIn(BaseModel):
    items: int = Field(default=600, ge=60, le=5000)
    per_item: int = Field(default=3, ge=1, le=5)
    seed: int = 7


class DmIngestIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    format: Literal["native", "csv", "label-studio"]
    content: str = Field(max_length=MAX_UPLOAD)
    """Native JSON, items.csv, or a Label Studio JSON export."""
    labels_csv: str | None = Field(default=None, max_length=MAX_UPLOAD)
    """labels.csv, required with ``format=csv``."""
    judge_jsonl: str | None = Field(default=None, max_length=MAX_UPLOAD)
    """Your judge's labels as JSON lines, to mine them without re-judging."""


class DmIngestOut(BaseModel):
    labelset: store.LabelSetSummary
    report: store.IngestReport


class DmDatasetDetail(BaseModel):
    summary: store.LabelSetSummary
    criteria: list[str]
    annotators: list[str]
    labels_per_annotator: dict[str, int]
    items: list[Item]
    """The first items, as a preview."""


@router.get("/datasets", response_model=list[store.LabelSetSummary])
def get_datasets(settings: SettingsDep) -> list[store.LabelSetSummary]:
    return store.list_sets(settings.data_dir)


@router.post("/datasets/synthetic", response_model=store.LabelSetSummary)
def post_synthetic(body: DmSyntheticIn, settings: SettingsDep) -> store.LabelSetSummary:
    """Build the synthetic set: generated replies and a simulated five-person panel."""
    ls = store.synthetic(body.items, body.seed, body.per_item)
    store.save(ls, settings.data_dir)
    return store.summarize(ls)


@router.post("/datasets/ingest", response_model=DmIngestOut)
def post_ingest(body: DmIngestIn, settings: SettingsDep) -> DmIngestOut:
    """Import labels. Rows that cannot be read are skipped and listed, not fatal."""
    try:
        if body.format == "native":
            data = json.loads(body.content)
            if not isinstance(data, dict):
                raise ValueError("native JSON is an object with items and human_labels")
            ls, rep = store.from_native(data, body.name)
        elif body.format == "csv":
            if not body.labels_csv:
                raise ValueError("labels_csv is required with format csv")
            ls, rep = store.from_csv(body.content, body.labels_csv, body.name)
        else:
            tasks = json.loads(body.content)
            if not isinstance(tasks, list):
                raise ValueError("a Label Studio export is a JSON list of tasks")
            ls, rep = store.from_label_studio(tasks, body.name)
        if body.judge_jsonl:
            judged, bad = store.judge_jsonl(body.judge_jsonl)
            ls = store.attach_judge(ls, judged)
            rep = rep.model_copy(update={"skipped": [*rep.skipped, *bad]})
    except json.JSONDecodeError as exc:
        raise HTTPException(422, f"not valid JSON: {exc.msg} (line {exc.lineno})") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    if not ls.items or not ls.human_labels:
        raise HTTPException(
            422,
            "nothing usable was imported: "
            + "; ".join(f"{s.where}: {s.reason}" for s in rep.skipped[:5]),
        )
    store.save(ls, settings.data_dir)
    return DmIngestOut(labelset=store.summarize(ls), report=rep)


def _load_set(labelset_id: str, settings: SettingsDep) -> LabelSet:
    ls = store.load(labelset_id, settings.data_dir)
    if ls is None:
        raise HTTPException(404, f"label set {labelset_id!r} not found")
    return ls


@router.get("/datasets/{labelset_id}", response_model=DmDatasetDetail)
def get_dataset(labelset_id: LabelSetId, settings: SettingsDep) -> DmDatasetDetail:
    ls = _load_set(labelset_id, settings)
    per: dict[str, int] = {}
    for h in ls.human_labels:
        per[h.annotator_id] = per.get(h.annotator_id, 0) + 1
    return DmDatasetDetail(
        summary=store.summarize(ls),
        criteria=[c.id for c in ls.criteria],
        annotators=ls.annotators,
        labels_per_annotator=per,
        items=ls.items[:20],
    )


class DmExport(BaseModel):
    format: Literal["native", "csv", "label-studio"]
    files: dict[str, str]
    """File name → content."""


@router.get("/datasets/{labelset_id}/export", response_model=DmExport)
def get_dataset_export(
    labelset_id: LabelSetId,
    settings: SettingsDep,
    format: Literal["native", "csv", "label-studio"] = "native",
) -> DmExport:
    ls = _load_set(labelset_id, settings)
    if format == "csv":
        items, labels = store.to_csv(ls)
        return DmExport(format=format, files={"items.csv": items, "labels.csv": labels})
    data: Any = store.to_native(ls) if format == "native" else store.to_label_studio(ls)
    return DmExport(format=format, files={f"{ls.id}.json": json.dumps(data, indent=2)})


# ── studies ───────────────────────────────────────────────────────────────


class DmStudyIn(BaseModel):
    dataset: str = "synthetic"
    """``synthetic`` or a saved label set id."""
    items: int = Field(default=600, ge=60, le=5000)
    per_item: int = Field(default=3, ge=1, le=5)
    seed: int = 7
    judge: str = "offline"
    drafter: str = "offline"
    rounds: int = Field(default=4, ge=0, le=8)


class DmKindCounts(BaseModel):
    judge_lenient: int = 0
    judge_strict: int = 0
    humans_split: int = 0


class DmStudyOut(BaseModel):
    id: str
    created_at: str
    config: StudyConfig
    labelset_id: str
    labelset_name: str
    source: str
    judge: str
    drafter: str
    splits: dict[str, int]
    rubrics: list[Rubric]
    rounds: list[Round]
    final: list[FinalCriterion]
    kappa_v1: float | None
    kappa_final: float | None
    annotators: list[AnnotatorStats]
    warnings: list[str]
    duration_s: float
    disagreements_v1: DmKindCounts
    disagreements_final: DmKindCounts


def _counts(rows: list[DisagreementRow], attr: str) -> DmKindCounts:
    out = DmKindCounts()
    for r in rows:
        kind = getattr(r, attr)
        if kind in ("judge_lenient", "judge_strict", "humans_split"):
            setattr(out, kind, getattr(out, kind) + 1)
    return out


def _study_out(s: Study) -> DmStudyOut:
    return DmStudyOut(
        **s.model_dump(exclude={"disagreements"}),
        disagreements_v1=_counts(s.disagreements, "v1_kind"),
        disagreements_final=_counts(s.disagreements, "final_kind"),
    )


def _load_study(study_id: str, settings: SettingsDep) -> Study:
    s = load_study(study_id, settings.data_dir)
    if s is None:
        raise HTTPException(404, f"study {study_id!r} not found")
    return s


@router.get("/studies", response_model=list[StudySummary])
def get_studies(settings: SettingsDep) -> list[StudySummary]:
    return list_studies(settings.data_dir)


_study_lock = asyncio.Lock()


@router.post("/studies", response_model=DmStudyOut)
async def post_study(body: DmStudyIn, settings: SettingsDep) -> DmStudyOut:
    """Run a study (the offline default takes a few seconds)."""
    if _study_lock.locked():
        raise HTTPException(409, "a study is already running")
    for spec, what in ((body.judge, "judge"), (body.drafter, "drafter")):
        allowed = ("offline", "ingested") if what == "judge" else ("offline",)
        if spec not in allowed and not (spec.startswith("live:") and len(spec) > 5):
            raise HTTPException(422, f"{what} must be one of {allowed} or live:<model>")
    try:
        config = StudyConfig(**body.model_dump())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    async with _study_lock:
        try:
            study = await asyncio.to_thread(run_study, config, None, None, settings.data_dir)
        except LiveUnavailable as exc:
            raise HTTPException(422, str(exc)) from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
    save_study(study, settings.data_dir)
    return _study_out(study)


@router.get("/studies/{study_id}", response_model=DmStudyOut)
def get_study(study_id: StudyId, settings: SettingsDep) -> DmStudyOut:
    return _study_out(_load_study(study_id, settings))


class DmDisagreementPage(BaseModel):
    total: int
    offset: int
    rows: list[DisagreementRow]


Change = Literal["all", "fixed", "remaining", "introduced", "split"]


def _match(r: DisagreementRow, change: Change) -> bool:
    bad = ("judge_lenient", "judge_strict")
    if change == "fixed":
        return r.v1_kind in bad and r.final_kind == "agree"
    if change == "remaining":
        return r.final_kind in bad
    if change == "introduced":
        return r.v1_kind == "agree" and r.final_kind in bad
    if change == "split":
        return r.v1_kind == "humans_split"
    return True


@router.get("/studies/{study_id}/disagreements", response_model=DmDisagreementPage)
def get_disagreements(
    study_id: StudyId,
    settings: SettingsDep,
    criterion: str | None = None,
    split: Literal["mining", "validation", "test"] | None = None,
    change: Change = "all",
    cluster: str | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
) -> DmDisagreementPage:
    """Every cell where the judge (v1 or final) and the experts differ, worst first."""
    s = _load_study(study_id, settings)
    needle = (q or "").strip().lower()
    rows = [
        r
        for r in s.disagreements
        if (criterion is None or r.criterion == criterion)
        and (split is None or r.split == split)
        and (cluster is None or r.cluster_id == cluster)
        and _match(r, change)
        and (
            not needle
            or needle in r.item_id.lower()
            or needle in r.v1_rationale.lower()
            or needle in r.final_rationale.lower()
        )
    ]
    return DmDisagreementPage(total=len(rows), offset=offset, rows=rows[offset : offset + limit])


class DmJudgeView(BaseModel):
    version: str
    scores: dict[str, int]
    rationales: dict[str, str]
    clauses: dict[str, list[str]]
    prompt: str
    """The exact prompt a live judge receives for this item under this rubric."""
    recomputed: bool
    """True when the scores were re-derived here (offline judge); false when they
    come from the study's stored disagreement rows."""


class DmItemDetail(BaseModel):
    item: Item
    split: str | None
    human: list[HumanLabel]
    features: dict[str, bool | float | None]
    judges: list[DmJudgeView]
    clusters: list[str]


@router.get("/studies/{study_id}/item", response_model=DmItemDetail)
def get_study_item(
    study_id: StudyId,
    settings: SettingsDep,
    item_id: Annotated[str, Query(min_length=1, max_length=200)],
) -> DmItemDetail:
    """One item side by side: what each annotator said, what the judge said under v1
    and under the final rubric, and the prompt each rubric produces."""
    s = _load_study(study_id, settings)
    ls = _load_set(s.labelset_id, settings)
    item = ls.item(item_id)
    if item is None:
        raise HTTPException(404, f"item {item_id!r} is not in label set {ls.id!r}")
    rows = [r for r in s.disagreements if r.item_id == item_id]
    offline = s.judge == OfflineJudge.name
    views: list[DmJudgeView] = []
    pairs = [(V1, "v1")]
    if s.final_rubric.version != V1.version:
        pairs.append((s.final_rubric, "final"))
    for rubric, which in pairs:
        if offline:
            labels = OfflineJudge().judge([item], rubric).labels
            scores = {lab.criterion: int(lab.score) for lab in labels}
            notes = {lab.criterion: lab.rationale for lab in labels}
            clauses = {lab.criterion: list(lab.clauses) for lab in labels}
        else:
            scores = {r.criterion: r.v1_score if which == "v1" else r.final_score for r in rows}
            notes = {
                r.criterion: r.v1_rationale if which == "v1" else r.final_rationale for r in rows
            }
            clauses = {}
        views.append(
            DmJudgeView(
                version=rubric.version,
                scores=scores,
                rationales=notes,
                clauses=clauses,
                prompt=prompt(item, rubric),
                recomputed=offline,
            )
        )
    clusters = sorted({c.id for r in s.rounds for c in r.clusters if item_id in c.cells})
    split = rows[0].split if rows else None
    if split is None:
        split = assign_splits([i.id for i in ls.items], s.config.seed).get(item_id)
    return DmItemDetail(
        item=item,
        split=split,
        human=sorted(
            (h for h in ls.human_labels if h.item_id == item_id),
            key=lambda h: (h.criterion, h.annotator_id),
        ),
        features=extract(item),
        judges=views,
        clusters=clusters,
    )


@router.get("/studies/{study_id}/clusters/{cluster_id}", response_model=Cluster)
def get_cluster(study_id: StudyId, cluster_id: str, settings: SettingsDep) -> Cluster:
    s = _load_study(study_id, settings)
    for r in s.rounds:
        for c in r.clusters:
            if c.id == cluster_id:
                return c
    raise HTTPException(404, f"cluster {cluster_id!r} is not in study {study_id!r}")


@router.get("/studies/{study_id}/proposals", response_model=list[Proposal])
def get_proposals(study_id: StudyId, settings: SettingsDep) -> list[Proposal]:
    s = _load_study(study_id, settings)
    return [p for r in s.rounds for p in r.proposals]


@router.get("/studies/{study_id}/export.csv", response_class=PlainTextResponse)
def get_study_export(study_id: StudyId, settings: SettingsDep) -> PlainTextResponse:
    """The disagreement explorer as CSV."""
    s = _load_study(study_id, settings)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(
        [
            "item_id",
            "criterion",
            "split",
            "consensus",
            "human",
            "v1_score",
            "final_score",
            "v1_kind",
            "final_kind",
            "cluster_id",
            "v1_rationale",
            "final_rationale",
        ]
    )
    for d in s.disagreements:
        w.writerow(
            [
                d.item_id,
                d.criterion,
                d.split,
                d.consensus,
                " ".join(map(str, d.human)),
                d.v1_score,
                d.final_score,
                d.v1_kind,
                d.final_kind,
                d.cluster_id or "",
                d.v1_rationale,
                d.final_rationale,
            ]
        )
    return PlainTextResponse(
        buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{s.id}-disagreements.csv"'},
    )


# ── self-test ─────────────────────────────────────────────────────────────


@router.get("/selftest", response_model=MinerSelfTest)
def get_selftest(settings: SettingsDep) -> MinerSelfTest:
    report = load_selftest(settings.data_dir)
    if report is None:
        raise HTTPException(404, "no self-test has been run; POST /selftest/run")
    return report


_selftest_lock = asyncio.Lock()


@router.post("/selftest/run", response_model=MinerSelfTest)
async def run_miner_selftest(settings: SettingsDep) -> MinerSelfTest:
    """Planted gaps found and fixed, contested routed, gate holds, no leakage (~10 s)."""
    if _selftest_lock.locked():
        raise HTTPException(409, "a self-test is already running")
    async with _selftest_lock:
        report = await asyncio.to_thread(selftest, 7, 600, None, settings.data_dir)
    save_selftest(report, settings.data_dir)
    return report
