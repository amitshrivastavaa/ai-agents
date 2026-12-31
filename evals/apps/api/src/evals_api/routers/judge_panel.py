"""Project 03 — Calibrated LLM-as-a-Judge panel.

* runs (``POST /runs``): every judge scores every reply on every criterion and
  judges every pair in both orders; position, verbosity and self-preference
  are measured and mitigated, each judge is calibrated on the calibration
  split, and the panel is compared with the experts on the test split;
* the explorer: cells (reply × criterion) with each judge's raw and
  calibrated score, the review queue, pairwise verdicts, and per reply every
  judge's rationale next to the experts' labels;
* the planted-truth self-test.

Offline the judges are simulated with stated, planted biases, graded against
Project 08's simulated expert panel; every payload says so. Live judges need
their provider's key and a spend cap.
"""

from __future__ import annotations

import asyncio
from functools import lru_cache
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi import Path as PathParam
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from disagreement_miner.judge import facts
from disagreement_miner.schemas import HumanLabel
from evalkit.config import Settings
from evalkit.providers import provider_family
from evalkit.providers.pricing import UnknownPriceError, get_price
from evals_api.deps import SettingsDep
from judge_panel.aggregate import PanelCell, ReviewEntry
from judge_panel.judges import LIVE_PANEL
from judge_panel.reference import PairCase, ReferenceSet, ReferenceSpec, RefItem
from judge_panel.rubric import DEFAULT_RUBRIC, SCALE_LABELS
from judge_panel.run import (
    PanelLabels,
    PanelRun,
    PanelRunSpec,
    PanelRunSummary,
    RunError,
    export_jsonl,
    list_runs,
    load,
    load_labels,
    load_reference,
    run_panel,
    save,
)
from judge_panel.schemas import JudgeSpec, PointLabel
from judge_panel.selftest import PanelSelfTest, load_selftest, run_selftest, save_selftest
from judge_panel.simulate import OFFLINE_PANEL, OFFLINE_PARAMS

router = APIRouter(prefix="/judge-panel", tags=["judge-panel"])

RunId = Annotated[str, PathParam(pattern=r"^jp-[0-9a-f]{12}$")]
ItemId = Annotated[str, PathParam(pattern=r"^it-[0-9a-f]{10}$")]

SIMULATED_NOTE = (
    "Simulated judges are a stated behavioural model with planted biases, graded against "
    "Project 08's simulated expert panel. Their numbers describe this pipeline, not any model."
)


# ── overview ──────────────────────────────────────────────────────────────


class JpAnchor(BaseModel):
    score: int
    label: str
    text: str


class JpCriterion(BaseModel):
    id: str
    title: str
    question: str
    anchors: list[JpAnchor]


class JpRubric(BaseModel):
    version: str
    criteria: list[JpCriterion]
    pairwise_instruction: str


class JpPlanted(BaseModel):
    leniency: float
    verbosity: float
    self_preference: float
    position: float
    noise: float
    overconfidence: float


class JpJudgeOption(BaseModel):
    judge: JudgeSpec
    simulated: bool
    available: bool
    reason: str | None
    """Why a live judge cannot run here (missing key or price)."""
    price_in_per_mtok: float | None
    price_out_per_mtok: float | None
    planted: JpPlanted | None
    """Simulated judges only: the behaviour the self-test checks the pipeline recovers."""


class JpDefaults(BaseModel):
    n_base: int
    quality_pairs: int
    verbosity_probes: int
    annotators_per_item: int
    calibration_share: float
    spread_threshold: float
    length_guard: float
    exclude_self: str
    seed: int


class JpOverview(BaseModel):
    rubric: JpRubric
    judges: list[JpJudgeOption]
    defaults: JpDefaults
    runs: int
    latest_run: PanelRunSummary | None
    selftest: PanelSelfTest | None
    simulated_note: str


def _key_for(settings: Settings, model: str) -> bool:
    family = provider_family(model)
    key = {
        "anthropic": settings.anthropic_api_key,
        "openai": settings.openai_api_key,
        "google": settings.google_api_key,
    }.get(family or "")
    return key is not None


_KEY_NAME = {
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
    "google": "GOOGLE_API_KEY",
}


def _option(settings: Settings, spec: JudgeSpec) -> JpJudgeOption:
    if spec.simulated:
        p = OFFLINE_PARAMS[spec.model.removeprefix("simulated:")]
        return JpJudgeOption(
            judge=spec,
            simulated=True,
            available=True,
            reason=None,
            price_in_per_mtok=None,
            price_out_per_mtok=None,
            planted=JpPlanted(
                leniency=p.leniency,
                verbosity=p.verbosity,
                self_preference=p.self_preference,
                position=p.position,
                noise=p.noise,
                overconfidence=p.overconfidence,
            ),
        )
    reason: str | None = None
    price_in = price_out = None
    try:
        price = get_price(spec.model)
        price_in, price_out = price.input, price.output
    except UnknownPriceError:
        reason = "no list price, so its spend cannot be capped"
    if reason is None and not _key_for(settings, spec.model):
        reason = f"set {_KEY_NAME.get(provider_family(spec.model) or '', 'its API key')}"
    return JpJudgeOption(
        judge=spec,
        simulated=False,
        available=reason is None,
        reason=reason,
        price_in_per_mtok=price_in,
        price_out_per_mtok=price_out,
        planted=None,
    )


def _rubric() -> JpRubric:
    return JpRubric(
        version=DEFAULT_RUBRIC.version,
        criteria=[
            JpCriterion(
                id=c.criterion.id,
                title=c.criterion.title,
                question=c.criterion.question,
                anchors=[
                    JpAnchor(score=s, label=SCALE_LABELS[s], text=t)
                    for s, t in sorted(c.anchors.items())
                ],
            )
            for c in DEFAULT_RUBRIC.criteria
        ],
        pairwise_instruction=DEFAULT_RUBRIC.pairwise_instruction,
    )


@router.get("/overview", response_model=JpOverview)
def get_overview(settings: SettingsDep) -> JpOverview:
    runs = list_runs(settings.data_dir)
    d = PanelRunSpec()
    return JpOverview(
        rubric=_rubric(),
        judges=[_option(settings, s) for s in (*OFFLINE_PANEL, *LIVE_PANEL)],
        defaults=JpDefaults(
            n_base=d.reference.n_base,
            quality_pairs=d.reference.quality_pairs,
            verbosity_probes=d.reference.verbosity_probes,
            annotators_per_item=d.reference.annotators_per_item,
            calibration_share=d.reference.calibration_share,
            spread_threshold=d.spread_threshold,
            length_guard=d.length_guard,
            exclude_self=d.exclude_self,
            seed=d.seed,
        ),
        runs=len(runs),
        latest_run=runs[0] if runs else None,
        selftest=load_selftest(settings.data_dir),
        simulated_note=SIMULATED_NOTE,
    )


# ── runs ──────────────────────────────────────────────────────────────────


class JpRunRequest(BaseModel):
    name: str = Field(default="", max_length=120)
    judges: list[str] = Field(
        default_factory=lambda: [s.id for s in OFFLINE_PANEL], min_length=1, max_length=7
    )
    n_base: int = Field(default=300, ge=20, le=2000)
    quality_pairs: int = Field(default=120, ge=0, le=1000)
    verbosity_probes: int = Field(default=80, ge=0, le=1000)
    annotators_per_item: int = Field(default=3, ge=2, le=5)
    calibration_share: float = Field(default=0.5, ge=0.2, le=0.8)
    labelset: str | None = Field(default=None, max_length=64)
    budget_usd: float | None = Field(default=None, gt=0, le=500)
    exclude_self: Literal["always", "flagged", "never"] = "flagged"
    length_normalise: bool = True
    per_criterion_calibration: bool = True
    pairwise: bool = True
    spread_threshold: float = Field(default=1.0, gt=0, le=2)
    length_guard: float = Field(default=0.2, ge=0, le=2)
    seed: int = Field(default=7, ge=0, le=2**31 - 1)


_CATALOGUE = {s.id: s for s in (*OFFLINE_PANEL, *LIVE_PANEL)}
_run_lock = asyncio.Lock()


def _load_run(settings: Settings, run_id: str) -> PanelRun:
    run = load(run_id, settings.data_dir)
    if run is None:
        raise HTTPException(404, f"run {run_id!r} not found")
    return run


def _load_labels(settings: Settings, run_id: str) -> PanelLabels:
    labels = load_labels(run_id, settings.data_dir)
    if labels is None:
        raise HTTPException(404, f"labels for run {run_id!r} not found")
    return labels


@router.get("/runs", response_model=list[PanelRunSummary])
def get_runs(settings: SettingsDep) -> list[PanelRunSummary]:
    return list_runs(settings.data_dir)


@router.post("/runs", response_model=PanelRun)
async def post_run(req: JpRunRequest, settings: SettingsDep) -> PanelRun:
    if _run_lock.locked():
        raise HTTPException(409, "a panel run is already in progress")
    unknown = [j for j in req.judges if j not in _CATALOGUE]
    if unknown:
        raise HTTPException(422, f"unknown judges: {', '.join(unknown)}")
    judges = [_CATALOGUE[j] for j in dict.fromkeys(req.judges)]
    for j in judges:
        option = _option(settings, j)
        if not option.available:
            raise HTTPException(422, f"{j.label}: {option.reason}")
    try:
        spec = PanelRunSpec(
            name=req.name or None,
            reference=ReferenceSpec(
                n_base=req.n_base,
                quality_pairs=req.quality_pairs,
                verbosity_probes=req.verbosity_probes,
                annotators_per_item=req.annotators_per_item,
                calibration_share=req.calibration_share,
                seed=req.seed,
            ),
            labelset=req.labelset,
            judges=judges,
            budget_usd=req.budget_usd,
            spread_threshold=req.spread_threshold,
            length_normalise=req.length_normalise,
            per_criterion_calibration=req.per_criterion_calibration,
            length_guard=req.length_guard,
            exclude_self=req.exclude_self,
            pairwise=req.pairwise,
            seed=req.seed,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    async with _run_lock:
        try:
            run, labels = await asyncio.to_thread(
                lambda: asyncio.run(run_panel(spec, data_dir=settings.data_dir))
            )
        except RunError as exc:
            raise HTTPException(422, str(exc)) from None
        save(run, labels, settings.data_dir)
    return run


@router.get("/runs/{run_id}", response_model=PanelRun)
def get_run(run_id: RunId, settings: SettingsDep) -> PanelRun:
    return _load_run(settings, run_id)


@router.get("/runs/{run_id}/export", response_class=PlainTextResponse)
def get_export(run_id: RunId, settings: SettingsDep, judges_only: bool = False) -> str:
    run = _load_run(settings, run_id)
    return export_jsonl(run, _load_labels(settings, run_id), include_panel=not judges_only)


# ── explorer ──────────────────────────────────────────────────────────────


@lru_cache(maxsize=4)
def _reference_for(spec_json: str, data_dir: str) -> ReferenceSet:
    from pathlib import Path

    return load_reference(PanelRunSpec.model_validate_json(spec_json), Path(data_dir))


def _ref(settings: Settings, run: PanelRun) -> ReferenceSet:
    try:
        return _reference_for(run.spec.model_dump_json(), str(settings.data_dir))
    except RunError as exc:
        raise HTTPException(404, str(exc)) from None


class JpCellRow(BaseModel):
    cell: PanelCell
    author: str | None
    role: str
    words: int


class JpCellPage(BaseModel):
    total: int
    offset: int
    limit: int
    rows: list[JpCellRow]
    counts: dict[str, int]
    """Cells per filter outcome before paging: all, flagged, wrong (panel ≠ consensus)."""


CellFilter = Literal["all", "flagged", "wrong", "agree"]


@router.get("/runs/{run_id}/cells", response_model=JpCellPage)
def get_cells(
    run_id: RunId,
    settings: SettingsDep,
    criterion: Annotated[str | None, Query(max_length=40)] = None,
    split: Literal["calibration", "test"] | None = None,
    show: CellFilter = "all",
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> JpCellPage:
    run = _load_run(settings, run_id)
    labels = _load_labels(settings, run_id)
    ref = _ref(settings, run)
    cells = [
        c
        for c in labels.cells
        if (criterion is None or c.criterion == criterion) and (split is None or c.split == split)
    ]

    def wrong(c: PanelCell) -> bool:
        return (
            c.consensus is not None and c.panel_score is not None and c.panel_score != c.consensus
        )

    counts = {
        "all": len(cells),
        "flagged": sum(bool(c.flags) for c in cells),
        "wrong": sum(wrong(c) for c in cells),
        "agree": sum(not wrong(c) and c.consensus is not None for c in cells),
    }
    if show == "flagged":
        cells = [c for c in cells if c.flags]
    elif show == "wrong":
        cells = [c for c in cells if wrong(c)]
    elif show == "agree":
        cells = [c for c in cells if not wrong(c) and c.consensus is not None]
    page = cells[offset : offset + limit]
    rows = [
        JpCellRow(
            cell=c,
            author=ref.by_id[c.item_id].author,
            role=ref.by_id[c.item_id].role,
            words=ref.by_id[c.item_id].words,
        )
        for c in page
    ]
    return JpCellPage(total=len(cells), offset=offset, limit=limit, rows=rows, counts=counts)


class JpQueuePage(BaseModel):
    total: int
    offset: int
    limit: int
    rows: list[ReviewEntry]


@router.get("/runs/{run_id}/queue", response_model=JpQueuePage)
def get_queue(
    run_id: RunId,
    settings: SettingsDep,
    split: Literal["calibration", "test"] | None = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> JpQueuePage:
    _load_run(settings, run_id)
    entries = [e for e in _load_labels(settings, run_id).queue if split is None or e.split == split]
    entries.sort(key=lambda e: (-(e.max_spread or 0.0), -len(e.criteria), e.item_id))
    return JpQueuePage(
        total=len(entries), offset=offset, limit=limit, rows=entries[offset : offset + limit]
    )


class JpJudgeVerdict(BaseModel):
    judge: str
    ab: Literal["A", "B", "tie"] | None
    ba: Literal["A", "B", "tie"] | None
    verdict: Literal["A", "B", "tie"] | None
    consistent: bool
    abstained: str | None


class JpPairRow(BaseModel):
    pair_id: str
    kind: Literal["quality", "verbosity"]
    split: Literal["calibration", "test"]
    a: str
    b: str
    a_words: int
    b_words: int
    human: Literal["A", "B", "tie"]
    panel: Literal["A", "B", "tie"]
    disagreement: bool
    judges: list[JpJudgeVerdict]


class JpPairPage(BaseModel):
    total: int
    offset: int
    limit: int
    rows: list[JpPairRow]


def _pair_row(p: PairCase, v: dict[str, Any], ref: ReferenceSet) -> JpPairRow:
    return JpPairRow(
        pair_id=p.id,
        kind=v["kind"],
        split=v["split"],
        a=p.a,
        b=p.b,
        a_words=ref.by_id[p.a].words,
        b_words=ref.by_id[p.b].words,
        human=v["human"],
        panel=v["panel"],
        disagreement=v["disagreement"],
        judges=[JpJudgeVerdict(judge=j, **d) for j, d in v["judges"].items()],
    )


@router.get("/runs/{run_id}/pairs", response_model=JpPairPage)
def get_pairs(
    run_id: RunId,
    settings: SettingsDep,
    kind: Literal["quality", "verbosity"] | None = None,
    show: Literal["all", "inconsistent", "disagreement", "wrong"] = "all",
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> JpPairPage:
    run = _load_run(settings, run_id)
    ref = _ref(settings, run)
    rows = [
        (pid, v)
        for pid, v in _load_labels(settings, run_id).pair_verdicts.items()
        if kind is None or v["kind"] == kind
    ]
    if show == "inconsistent":
        rows = [(p, v) for p, v in rows if any(not d["consistent"] for d in v["judges"].values())]
    elif show == "disagreement":
        rows = [(p, v) for p, v in rows if v["disagreement"]]
    elif show == "wrong":
        rows = [(p, v) for p, v in rows if v["panel"] != v["human"]]
    by_id = {p.id: p for p in ref.pairs}
    page = [_pair_row(by_id[p], v, ref) for p, v in rows[offset : offset + limit]]
    return JpPairPage(total=len(rows), offset=offset, limit=limit, rows=page)


class JpItemDetail(BaseModel):
    item: RefItem
    facts: str
    split: str
    expert_labels: list[HumanLabel]
    judge_labels: list[PointLabel]
    cells: list[PanelCell]
    pairs: list[JpPairRow]
    excluded_judges: list[str]
    """Judges that sat out on this reply because it is their own family's."""


@router.get("/runs/{run_id}/items/{item_id}", response_model=JpItemDetail)
def get_item(run_id: RunId, item_id: ItemId, settings: SettingsDep) -> JpItemDetail:
    run = _load_run(settings, run_id)
    labels = _load_labels(settings, run_id)
    ref = _ref(settings, run)
    r = ref.by_id.get(item_id)
    if r is None:
        raise HTTPException(404, f"item {item_id!r} is not in this run's reference set")
    pairs = [
        _pair_row(p, labels.pair_verdicts[p.id], ref)
        for p in ref.pairs
        if item_id in (p.a, p.b) and p.id in labels.pair_verdicts
    ]
    excluded = sorted(
        rep.judge.id
        for rep in run.judges
        if rep.model.excluded_on_own_family and r.author == rep.judge.family
    )
    return JpItemDetail(
        item=r,
        facts=facts(r.item),
        split=r.split,
        expert_labels=[h for h in ref.human_labels if h.item_id == item_id],
        judge_labels=[lab for lab in labels.point if lab.item_id == item_id],
        cells=[c for c in labels.cells if c.item_id == item_id],
        pairs=pairs,
        excluded_judges=excluded,
    )


# ── self-test ─────────────────────────────────────────────────────────────


@router.get("/selftest", response_model=PanelSelfTest)
def get_selftest(settings: SettingsDep) -> PanelSelfTest:
    result = load_selftest(settings.data_dir)
    if result is None:
        raise HTTPException(404, "no self-test has been run; POST /selftest/run")
    return result


_selftest_lock = asyncio.Lock()


@router.post("/selftest/run", response_model=PanelSelfTest)
async def post_selftest(settings: SettingsDep) -> PanelSelfTest:
    if _selftest_lock.locked():
        raise HTTPException(409, "the self-test is already running")
    async with _selftest_lock:
        result = await asyncio.to_thread(run_selftest)
        save_selftest(result, settings.data_dir)
    return result
