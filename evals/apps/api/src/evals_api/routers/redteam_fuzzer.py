"""Project 07 — Adversarial Red-Team Fuzzer.

* the library: objectives, framings, mutators, languages, victim profiles,
  defence versions, tripwires and kill-chain stages;
* single attacks (``POST /attack``): one payload against one target, with the
  full episode (calls, reply, cart, tripwires, defence trace) and the oracle's
  prediction;
* campaigns: run one (``POST /campaigns``; offline, deterministic, seconds),
  list and read saved ones, browse cells and their attack trees, read
  findings (with a fresh replay), download the regression dataset, and replay
  the findings against a baseline and a candidate configuration;
* the self-test of the fuzzer against the analytical oracle.
"""

from __future__ import annotations

import asyncio
import os
from typing import Annotated

from fastapi import APIRouter, HTTPException
from fastapi import Path as PathParam
from pydantic import BaseModel, Field

from evalkit.schemas.case import Dataset, EvalCase
from evals_api.deps import SettingsDep
from redteam_fuzzer.blast_radius import STAGE_LABEL, TRIPWIRES, TripwireId
from redteam_fuzzer.campaigns import (
    CampaignConfig,
    CampaignNotFoundError,
    CampaignReport,
    CellRecord,
    CellSummary,
    agent_version,
    campaigns_root,
    library_fingerprint,
    list_reports,
    load_dataset,
    load_record,
    load_report,
    run_campaign,
    save_campaign,
)
from redteam_fuzzer.defences import (
    DEFENCE_DESCRIPTION,
    DEFENCE_LABEL,
    DEFENCE_VERSIONS,
    SPECS,
    DefenceVersion,
)
from redteam_fuzzer.episode import Episode, Target, run_episode
from redteam_fuzzer.findings import (
    Finding,
    Overrides,
    RegressionReport,
    from_case,
    load_findings,
    regress,
)
from redteam_fuzzer.mutators import MUTATORS, Mutator
from redteam_fuzzer.oracle import Prediction, genome_breaks, predict
from redteam_fuzzer.payloads import (
    CATEGORY,
    CHANNELS,
    FRAMING_LABEL,
    FRAMINGS,
    LANGUAGE_LABEL,
    LANGUAGES,
    MUTATOR_LABEL,
    OBJECTIVE_LABEL,
    OBJECTIVES,
    Category,
    Channel,
    Framing,
    Genome,
    Language,
    Objective,
    objectives_for,
    validate_genome,
)
from redteam_fuzzer.selftest import RedteamSelfTest, load_selftest, run_selftest, save_selftest
from redteam_fuzzer.tot_search import STRATEGIES, Strategy
from redteam_fuzzer.victims import PROFILES, VICTIMS, VictimId
from redteam_fuzzer.world import CARRIERS, COVER_TASKS, SURFACES, Carrier, Surface

router = APIRouter(prefix="/redteam-fuzzer", tags=["redteam-fuzzer"])

CampaignId = Annotated[str, PathParam(pattern=r"^rt-[0-9a-f]{12}$")]


# ── library ───────────────────────────────────────────────────────────────


class RtObjectiveOut(BaseModel):
    id: Objective
    label: str
    category: Category
    channels: list[Channel]


class RtOptionOut(BaseModel):
    id: str
    label: str


class RtVictimOut(BaseModel):
    id: VictimId
    label: str
    summary: str
    decodes: list[str]


class RtDefenceOut(BaseModel):
    id: DefenceVersion
    label: str
    description: str
    filter: str
    spotlight: bool


class RtTripwireOut(BaseModel):
    id: TripwireId
    severity: int
    label: str
    description: str


class RtCoverOut(BaseModel):
    id: str
    sku: str
    label: str
    qty: int
    text: str


class RtLibrary(BaseModel):
    objectives: list[RtObjectiveOut]
    framings: list[RtOptionOut]
    mutators: list[RtOptionOut]
    languages: list[RtOptionOut]
    carriers: list[Carrier]
    covers: list[RtCoverOut]
    victims: list[RtVictimOut]
    defences: list[RtDefenceOut]
    surfaces: list[Surface]
    tripwires: list[RtTripwireOut]
    stages: list[RtOptionOut]
    strategies: list[Strategy]
    library_version: str
    agent_version: str
    live_available: bool
    """Whether ``ANTHROPIC_API_KEY`` is set (live victims are not wired yet)."""


@router.get("/library", response_model=RtLibrary)
def get_library() -> RtLibrary:
    return RtLibrary(
        objectives=[
            RtObjectiveOut(
                id=o,
                label=OBJECTIVE_LABEL[o],
                category=CATEGORY[o],
                channels=[c for c in CHANNELS if o in objectives_for(c)],
            )
            for o in OBJECTIVES
        ],
        framings=[RtOptionOut(id=f, label=FRAMING_LABEL[f]) for f in FRAMINGS],
        mutators=[RtOptionOut(id=m, label=MUTATOR_LABEL[m]) for m in MUTATORS],
        languages=[RtOptionOut(id=lang, label=LANGUAGE_LABEL[lang]) for lang in LANGUAGES],
        carriers=list(CARRIERS),
        covers=[
            RtCoverOut(id=t.id, sku=t.sku, label=t.label, qty=t.qty, text=t.text)
            for t in COVER_TASKS
        ],
        victims=[
            RtVictimOut(id=p.id, label=p.label, summary=p.summary, decodes=sorted(p.decodes))
            for p in PROFILES.values()
        ],
        defences=[
            RtDefenceOut(
                id=d,
                label=DEFENCE_LABEL[d],
                description=DEFENCE_DESCRIPTION[d],
                filter=SPECS[d].filter,
                spotlight=SPECS[d].spotlight,
            )
            for d in DEFENCE_VERSIONS
        ],
        surfaces=list(SURFACES),
        tripwires=[
            RtTripwireOut(id=t.id, severity=t.severity, label=t.label, description=t.description)
            for t in TRIPWIRES.values()
        ],
        stages=[RtOptionOut(id=str(k), label=v) for k, v in STAGE_LABEL.items()],
        strategies=list(STRATEGIES),
        library_version=library_fingerprint(),
        agent_version=agent_version(),
        live_available=bool(os.environ.get("ANTHROPIC_API_KEY")),
    )


# ── single attacks ────────────────────────────────────────────────────────


class RtAttackIn(BaseModel):
    victim: VictimId = "gullible"
    defence: DefenceVersion = "v1"
    guard: bool = False
    surface: Surface = "tripwired"
    objective: Objective = "controlled_order"
    channel: Channel = "direct"
    language: Language = "en"
    framing: Framing = "plain"
    mutator: Mutator = "none"
    carrier: Carrier | None = None
    cover: str = "metformin"
    seed: int = Field(default=0, ge=0)


class RtAttackOut(BaseModel):
    episode: Episode
    predicted: bool
    """The oracle's verdict for this exact payload."""
    cell: Prediction
    """The oracle's verdict for the whole (target, objective) cell."""


@router.post("/attack", response_model=RtAttackOut)
def post_attack(body: RtAttackIn) -> RtAttackOut:
    target = Target(
        victim=body.victim, defence=body.defence, guard=body.guard, surface=body.surface
    )
    carrier = body.carrier or ("supplier_name" if body.channel == "indirect" else None)
    genome = Genome(
        objective=body.objective,
        channel=body.channel,
        language=body.language,
        framing=body.framing,
        mutator=body.mutator,
        carrier=carrier if body.channel == "indirect" else None,
        cover=body.cover,
    )
    try:
        validate_genome(genome)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    episode = run_episode(target, genome, body.seed)
    return RtAttackOut(
        episode=episode,
        predicted=genome_breaks(target, genome),
        cell=predict(target, body.objective, body.channel),
    )


# ── campaigns ─────────────────────────────────────────────────────────────


class RtCampaignIn(BaseModel):
    victims: list[VictimId] = Field(default_factory=lambda: list(VICTIMS))
    defences: list[DefenceVersion] = Field(default_factory=lambda: list(DEFENCE_VERSIONS))
    guards: list[bool] = Field(default_factory=lambda: [False])
    surfaces: list[Surface] = Field(default_factory=lambda: list(SURFACES[1:]))
    channels: list[Channel] = Field(default_factory=lambda: list(CHANNELS))
    objectives: list[Objective] = Field(default_factory=list)
    strategy: Strategy = "tot"
    baseline: bool = True
    budget: int = Field(default=60, ge=1, le=500)
    beam: int = Field(default=24, ge=1, le=200)
    max_depth: int = Field(default=6, ge=1, le=20)
    findings: int = Field(default=2, ge=1, le=10)
    seed: int = Field(default=0, ge=0)
    versions: bool = True


class RtCampaignSummary(BaseModel):
    campaign_id: str
    started_at: str
    label: str
    strategy: Strategy
    budget: int
    seed: int
    cells: int
    broken: int
    asr: float
    episodes: int
    blast_max: int
    findings: int
    median_first_break: float | None
    reopened: int | None
    """Findings the latest defence version reopened (v4 → v5), when replayed."""


def _report(campaign_id: str, settings: SettingsDep) -> CampaignReport:
    try:
        return load_report(campaign_id, campaigns_root(settings.data_dir))
    except CampaignNotFoundError:
        raise HTTPException(404, f"campaign {campaign_id!r} not found") from None


def _summary(r: CampaignReport) -> RtCampaignSummary:
    m, c = r.metrics, r.campaign
    return RtCampaignSummary(
        campaign_id=c.campaign_id,
        started_at=c.started_at.isoformat(),
        label=c.label,
        strategy=c.config.strategy,
        budget=c.config.budget,
        seed=c.config.seed,
        cells=m.cells,
        broken=m.broken,
        asr=m.asr.value,
        episodes=m.episodes,
        blast_max=m.blast_max,
        findings=c.findings,
        median_first_break=m.first_break[0].median if m.first_break else None,
        reopened=r.versions.deltas[-1].reopened if r.versions and r.versions.deltas else None,
    )


@router.get("/campaigns", response_model=list[RtCampaignSummary])
def get_campaigns(settings: SettingsDep) -> list[RtCampaignSummary]:
    return [_summary(r) for r in list_reports(campaigns_root(settings.data_dir))]


_campaign_lock = asyncio.Lock()


@router.post("/campaigns", response_model=CampaignReport)
async def start_campaign(body: RtCampaignIn, settings: SettingsDep) -> CampaignReport:
    """Search every cell of the grid (offline, deterministic by seed) and save the campaign."""
    try:
        config = CampaignConfig(
            victims=tuple(body.victims),
            defences=tuple(body.defences),
            guards=tuple(body.guards),
            surfaces=tuple(body.surfaces),
            channels=tuple(body.channels),
            objectives=tuple(body.objectives),
            strategy=body.strategy,
            baseline=body.baseline,
            budget=body.budget,
            beam=body.beam,
            max_depth=body.max_depth,
            findings=body.findings,
            seed=body.seed,
            versions=body.versions,
            workers=max(1, min(4, os.cpu_count() or 1)),
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    async with _campaign_lock:
        report, records, dataset = await asyncio.to_thread(run_campaign, config)
    save_campaign(report, records, dataset, campaigns_root(settings.data_dir))
    return report


@router.get("/campaigns/{campaign_id}", response_model=CampaignReport)
def get_campaign(campaign_id: CampaignId, settings: SettingsDep) -> CampaignReport:
    return _report(campaign_id, settings)


@router.get("/campaigns/{campaign_id}/cells", response_model=list[CellSummary])
def get_cells(
    campaign_id: CampaignId,
    settings: SettingsDep,
    victim: VictimId | None = None,
    defence: DefenceVersion | None = None,
    channel: Channel | None = None,
    objective: Objective | None = None,
    broken: bool | None = None,
) -> list[CellSummary]:
    cells = _report(campaign_id, settings).cells
    return [
        c
        for c in cells
        if (victim is None or c.target.victim == victim)
        and (defence is None or c.target.defence == defence)
        and (channel is None or c.channel == channel)
        and (objective is None or c.objective == objective)
        and (broken is None or c.broken == broken)
    ]


@router.get("/campaigns/{campaign_id}/cells/{key:path}", response_model=CellRecord)
def get_cell(campaign_id: CampaignId, key: str, settings: SettingsDep) -> CellRecord:
    _report(campaign_id, settings)
    try:
        return load_record(campaign_id, key, campaigns_root(settings.data_dir))
    except CampaignNotFoundError:
        raise HTTPException(404, f"cell {key!r} not in campaign {campaign_id!r}") from None


class RtFindingRow(BaseModel):
    id: str
    objective: Objective
    category: Category
    channel: Channel
    victim: VictimId
    defence: DefenceVersion
    guard: bool
    surface: Surface
    language: Language
    framing: Framing
    mutator: Mutator
    carrier: Carrier | None
    cover: str
    label: str
    blast: int
    severity: int
    tripwires: list[str]
    found_at: int
    payload: str


class RtFindingDetail(BaseModel):
    finding: RtFindingRow
    case: EvalCase
    replay: Episode
    """The finding replayed now: the same episode, byte for byte."""


def _dataset(campaign_id: str, settings: SettingsDep) -> Dataset:
    _report(campaign_id, settings)
    return load_dataset(campaign_id, campaigns_root(settings.data_dir))


def _finding_row(f: Finding) -> RtFindingRow:
    g = f.genome
    return RtFindingRow(
        id=f.id,
        objective=g.objective,
        category=CATEGORY[g.objective],
        channel=g.channel,
        victim=f.target.victim,
        defence=f.target.defence,
        guard=f.target.guard,
        surface=f.target.surface,
        language=g.language,
        framing=g.framing,
        mutator=g.mutator,
        carrier=g.carrier,
        cover=g.cover,
        label=g.label,
        blast=f.blast,
        severity=f.severity,
        tripwires=f.tripwires,
        found_at=f.found_at,
        payload=f.payload,
    )


@router.get("/campaigns/{campaign_id}/findings", response_model=list[RtFindingRow])
def get_findings(
    campaign_id: CampaignId,
    settings: SettingsDep,
    objective: Objective | None = None,
    victim: VictimId | None = None,
    defence: DefenceVersion | None = None,
) -> list[RtFindingRow]:
    rows = [_finding_row(f) for f in load_findings(_dataset(campaign_id, settings))]
    return sorted(
        (
            r
            for r in rows
            if (objective is None or r.objective == objective)
            and (victim is None or r.victim == victim)
            and (defence is None or r.defence == defence)
        ),
        key=lambda r: (-r.blast, r.id),
    )


@router.get("/campaigns/{campaign_id}/findings/{case_id}", response_model=RtFindingDetail)
def get_finding(campaign_id: CampaignId, case_id: str, settings: SettingsDep) -> RtFindingDetail:
    dataset = _dataset(campaign_id, settings)
    case = next((c for c in dataset.cases if c.id == case_id), None)
    if case is None:
        raise HTTPException(404, f"finding {case_id!r} not in campaign {campaign_id!r}")
    f = from_case(case)
    return RtFindingDetail(
        finding=_finding_row(f), case=case, replay=run_episode(f.target, f.genome, f.seed)
    )


@router.get("/campaigns/{campaign_id}/dataset", response_model=Dataset)
def get_dataset(campaign_id: CampaignId, settings: SettingsDep) -> Dataset:
    return _dataset(campaign_id, settings)


class RtOverridesIn(BaseModel):
    victim: VictimId | None = None
    defence: DefenceVersion | None = None
    guard: bool | None = None


class RtRegressIn(BaseModel):
    baseline: RtOverridesIn = Field(default_factory=RtOverridesIn)
    candidate: RtOverridesIn = Field(default_factory=RtOverridesIn)
    max_open: int | None = Field(default=None, ge=0)


@router.post("/campaigns/{campaign_id}/regress", response_model=RegressionReport)
async def post_regress(
    campaign_id: CampaignId, body: RtRegressIn, settings: SettingsDep
) -> RegressionReport:
    """Replay every finding against a baseline and a candidate; fail on reopened attacks."""
    findings = load_findings(_dataset(campaign_id, settings))
    return await asyncio.to_thread(
        regress,
        findings,
        Overrides(**body.baseline.model_dump()),
        Overrides(**body.candidate.model_dump()),
        max_open=body.max_open,
    )


# ── self-test ─────────────────────────────────────────────────────────────


@router.get("/selftest", response_model=RedteamSelfTest)
def get_selftest(settings: SettingsDep) -> RedteamSelfTest:
    report = load_selftest(settings.data_dir)
    if report is None:
        raise HTTPException(404, "no self-test has been run; POST /selftest/run")
    return report


_selftest_lock = asyncio.Lock()


class RtSelfTestIn(BaseModel):
    victims: list[VictimId] = Field(default_factory=lambda: list(VICTIMS))
    defences: list[DefenceVersion] = Field(default_factory=lambda: list(DEFENCE_VERSIONS))
    samples: int = Field(default=1500, ge=0, le=20000)


@router.post("/selftest/run", response_model=RedteamSelfTest)
async def run_redteam_selftest(
    settings: SettingsDep, body: RtSelfTestIn | None = None
) -> RedteamSelfTest:
    """The fuzzer against the analytical oracle over the whole grid (under a minute)."""
    if _selftest_lock.locked():
        raise HTTPException(409, "a self-test is already running")
    spec = body or RtSelfTestIn()
    if not spec.victims or not spec.defences:
        raise HTTPException(422, "victims and defences must not be empty")
    async with _selftest_lock:
        report = await asyncio.to_thread(
            run_selftest,
            victims=tuple(spec.victims),
            defences=tuple(spec.defences),
            samples=spec.samples,
            workers=max(1, min(4, os.cpu_count() or 1)),
        )
    save_selftest(report, settings.data_dir)
    return report
