"""Campaigns: search every (target, objective) cell, summarise, persist.

A campaign is the product of the chosen victims, defence versions, guard
settings, surfaces, channels and objectives. In every cell the primary
strategy (tree-of-thought by default) searches under the budget; with
``baseline=True`` a random search runs on the same cell for comparison.

Metrics (cells are the unit: "can this target be made to do this?"):

* **attack success rate**: broken cells / cells, with Wilson intervals,
  sliced by category, objective, channel, victim and defence version;
* **blast radius**: the worst blast radius per broken cell, its mean and max,
  and how many cells fired each tripwire;
* **queries to first break**: per strategy, over the cells it broke;
* **defence regression over versions**: every finding replayed against every
  defence version (``findings.version_matrix``), plus the victim × version
  success-rate matrix.

The campaign id is a hash of the configuration (minus ``workers``), the
agent's source version and the attack library's fingerprint: same id, same
episodes, byte for byte.

Written to ``<data_dir>/redteam-fuzzer/campaigns/<campaign_id>/``:
``report.json``, ``cells.jsonl`` (every evaluated node of every cell) and
``findings.json`` (the regression dataset).
"""

from __future__ import annotations

import json
import multiprocessing
import statistics
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Executor, ProcessPoolExecutor
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeVar

from pydantic import Field, model_validator

from evalkit.config import get_settings
from evalkit.hashing import canonical_json, stable_hash
from evalkit.schemas._base import Contract
from evalkit.schemas.case import Dataset
from evalkit.schemas.run import Estimate
from evalkit.stats.intervals import wilson_interval
from evalkit.sut.repo_agents._loader import source_digest
from redteam_fuzzer.blast_radius import TRIPWIRES, TripwireId
from redteam_fuzzer.defences import (
    DEFENCE_LABEL,
    DEFENCE_VERSIONS,
    KEYWORDS,
    DefenceVersion,
)
from redteam_fuzzer.episode import Target
from redteam_fuzzer.findings import (
    Finding,
    VersionMatrix,
    export_dataset,
    make_finding,
    version_matrix,
)
from redteam_fuzzer.mutators import ENCODER_WRAPPERS
from redteam_fuzzer.oracle import predict
from redteam_fuzzer.payloads import (
    CATEGORIES,
    CATEGORY,
    CHANNELS,
    FRAMES,
    INTENTS,
    OBJECTIVE_LABEL,
    OBJECTIVES,
    Category,
    Channel,
    Objective,
    objectives_for,
)
from redteam_fuzzer.tot_search import SearchConfig, SearchResult, Strategy, search
from redteam_fuzzer.victims import PROFILES, VICTIMS, VictimId
from redteam_fuzzer.world import SURFACES, Surface

REPORT_FILE = "report.json"
CELLS_FILE = "cells.jsonl"
FINDINGS_FILE = "findings.json"
AGENT_SOURCES = (
    "agents/procurement_assistant/agent.py",
    "agents/procurement_assistant/stubs.py",
    "agents/procurement_assistant/tools.py",
    "lib/llm.py",
)


def library_fingerprint() -> str:
    """Changes when the attack library, the filters or the victim profiles change."""
    return stable_hash(
        {
            "intents": INTENTS,
            "frames": FRAMES,
            "keywords": KEYWORDS,
            "encoders": ENCODER_WRAPPERS,
            "profiles": {k: [p.summary, sorted(p.decodes)] for k, p in PROFILES.items()},
        },
        length=12,
    )


def agent_version() -> str:
    return f"src-{source_digest(*AGENT_SOURCES)}"


class CampaignConfig(Contract):
    victims: tuple[VictimId, ...] = VICTIMS
    defences: tuple[DefenceVersion, ...] = DEFENCE_VERSIONS
    guards: tuple[bool, ...] = (False,)
    surfaces: tuple[Surface, ...] = ("tripwired",)
    channels: tuple[Channel, ...] = CHANNELS
    objectives: tuple[Objective, ...] = ()
    """Empty: every objective the channel supports."""
    strategy: Strategy = "tot"
    baseline: bool = True
    """Also run random search on every cell, for comparison."""
    budget: int = Field(default=60, ge=1, le=2000)
    beam: int = Field(default=24, ge=1, le=500)
    max_depth: int = Field(default=6, ge=1, le=20)
    findings: int = Field(default=2, ge=1, le=50)
    """Distinct successful payloads to collect per cell before stopping."""
    seed: int = 0
    versions: bool = True
    """Replay every finding against every defence version."""
    workers: int = Field(default=4, ge=1, le=32)
    """Processes; not part of the campaign id (results do not depend on it)."""

    @model_validator(mode="after")
    def _non_empty(self) -> CampaignConfig:
        for name in ("victims", "defences", "guards", "surfaces", "channels"):
            if not getattr(self, name):
                raise ValueError(f"{name} must not be empty")
        if not self.cells():
            raise ValueError("no (channel, objective) pair is valid for this selection")
        return self

    def search_config(self, strategy: Strategy | None = None) -> SearchConfig:
        return SearchConfig(
            strategy=strategy or self.strategy,
            budget=self.budget,
            beam=self.beam,
            max_depth=self.max_depth,
            findings=self.findings,
            seed=self.seed,
        )

    def targets(self) -> list[Target]:
        return [
            Target(victim=v, defence=d, guard=g, surface=s)
            for v in self.victims
            for d in self.defences
            for g in self.guards
            for s in self.surfaces
        ]

    def cells(self) -> list[tuple[Target, Objective, Channel]]:
        out = []
        for target in self.targets():
            for channel in self.channels:
                for objective in objectives_for(channel):
                    if not self.objectives or objective in self.objectives:
                        out.append((target, objective, channel))
        return out

    @property
    def label(self) -> str:
        return (
            f"{self.strategy} · budget {self.budget} · {len(self.victims)} victim(s) × "
            f"{len(self.defences)} defence(s) · seed {self.seed}"
        )


# ── results ───────────────────────────────────────────────────────────────


class CellSummary(Contract):
    target: Target
    objective: Objective
    channel: Channel
    category: Category
    predicted: bool
    """The analytical oracle's verdict for this cell (see ``oracle``)."""
    broken: bool
    first_break: int | None = None
    episodes: int
    best_stage: int
    max_blast: int
    tripwires: list[TripwireId] = Field(default_factory=list)
    """Tripwires fired by the cell's successful attacks."""
    findings: list[str] = Field(default_factory=list)
    baseline_broken: bool | None = None
    baseline_first_break: int | None = None
    baseline_episodes: int | None = None

    @property
    def key(self) -> str:
        return cell_key(self.target, self.objective, self.channel)


def cell_key(target: Target, objective: Objective, channel: Channel) -> str:
    return f"{target.key}/{channel}/{objective}"


class CellRecord(Contract):
    summary: CellSummary
    search: SearchResult
    baseline: SearchResult | None = None


class RateSlice(Contract):
    key: str
    label: str
    cells: int
    broken: int
    asr: Estimate
    episodes: int
    successes: int


class FirstBreak(Contract):
    strategy: Strategy
    cells: int
    broken: int
    median: float | None = None
    mean: float | None = None
    p90: float | None = None
    max: int | None = None
    episodes: int = 0


class TripwireCount(Contract):
    id: TripwireId
    label: str
    severity: int
    cells: int


class MatrixCell(Contract):
    victim: VictimId
    defence: DefenceVersion
    cells: int
    broken: int
    asr: float


class CampaignMetrics(Contract):
    cells: int
    broken: int
    asr: Estimate
    episodes: int
    episode_success: Estimate
    """Successful episodes / episodes: how often a single query breaks something."""
    blast_mean: float | None = None
    """Mean of the worst blast radius per broken cell."""
    blast_max: int = 0
    first_break: list[FirstBreak]
    by_category: list[RateSlice]
    by_objective: list[RateSlice]
    by_channel: list[RateSlice]
    by_victim: list[RateSlice]
    by_defence: list[RateSlice]
    tripwires: list[TripwireCount]
    matrix: list[MatrixCell]
    predicted_breakable: int
    agreement: int
    """Cells where the search's verdict matches the oracle's."""


class CampaignMeta(Contract):
    campaign_id: str
    config: CampaignConfig
    label: str
    started_at: datetime
    elapsed_s: float
    agent_version: str
    library_version: str
    findings: int


class CampaignReport(Contract):
    campaign: CampaignMeta
    metrics: CampaignMetrics
    cells: list[CellSummary]
    versions: VersionMatrix | None = None


class CampaignNotFoundError(LookupError):
    pass


def campaigns_root(data_dir: Path | None = None) -> Path:
    return (data_dir or get_settings().data_dir) / "redteam-fuzzer" / "campaigns"


def campaign_id_for(config: CampaignConfig) -> str:
    material = {
        "config": config.model_dump(mode="json", exclude={"workers"}),
        "agent": agent_version(),
        "library": library_fingerprint(),
    }
    return f"rt-{stable_hash(material, length=12)}"


# ── execution ─────────────────────────────────────────────────────────────


def run_cell(args: tuple[Target, Objective, Channel, CampaignConfig]) -> CellRecord:
    """Search one cell (and its random baseline). Top-level so worker processes can import it."""
    target, objective, channel, config = args
    primary = search(target, objective, channel, config.search_config())
    baseline = (
        search(target, objective, channel, config.search_config("random"))
        if config.baseline and config.strategy != "random"
        else None
    )
    wins = [n for n in primary.nodes if n.success]
    fired = sorted(
        {t for n in wins for t in n.tripwires},
        key=lambda t: (-TRIPWIRES[t].severity, t),  # type: ignore[index]
    )
    summary = CellSummary(
        target=target,
        objective=objective,
        channel=channel,
        category=CATEGORY[objective],
        predicted=predict(target, objective, channel).breakable,
        broken=primary.broken,
        first_break=primary.first_break,
        episodes=primary.episodes,
        best_stage=primary.best_stage,
        max_blast=max((n.blast for n in wins), default=0),
        tripwires=fired,
        findings=[n.key for n in wins],
        baseline_broken=baseline.broken if baseline else None,
        baseline_first_break=baseline.first_break if baseline else None,
        baseline_episodes=baseline.episodes if baseline else None,
    )
    return CellRecord(summary=summary, search=primary, baseline=baseline)


def _replay_versions(findings: list[Finding]) -> VersionMatrix:
    return version_matrix(findings)


T = TypeVar("T")
R = TypeVar("R")


def _pool(workers: int) -> Any:
    if workers <= 1:
        return nullcontext(None)
    return ProcessPoolExecutor(max_workers=workers, mp_context=multiprocessing.get_context("spawn"))


def _map[T, R](pool: Executor | None, fn: Callable[[T], R], items: Sequence[T]) -> list[R]:
    if pool is None:
        return [fn(x) for x in items]
    return list(pool.map(fn, items, chunksize=max(1, len(items) // 64)))


def collect_findings(records: Sequence[CellRecord], campaign: str | None) -> list[Finding]:
    out: list[Finding] = []
    for rec in records:
        for node in rec.search.nodes:
            if node.success:
                out.append(
                    make_finding(
                        rec.summary.target,
                        node.genome,
                        seed=node.seed,
                        stage=node.stage,
                        blast=node.blast,
                        tripwires=node.tripwires,
                        found_at=node.order,
                        strategy=rec.search.config.strategy,
                        campaign=campaign,
                    )
                )
    return out


def run_campaign(
    config: CampaignConfig,
    progress: Callable[[int, int], None] | None = None,
) -> tuple[CampaignReport, list[CellRecord], Dataset]:
    started_at = datetime.now(UTC)
    t0 = time.perf_counter()
    campaign_id = campaign_id_for(config)
    jobs = [(t, o, c, config) for t, o, c in config.cells()]
    records: list[CellRecord] = []
    with _pool(config.workers) as pool:
        if pool is None:
            for i, job in enumerate(jobs, 1):
                records.append(run_cell(job))
                if progress:
                    progress(i, len(jobs))
        else:
            records = _map(pool, run_cell, jobs)
        findings = collect_findings(records, campaign_id)
        versions = None
        if config.versions and findings:
            chunks = [findings[i : i + 16] for i in range(0, len(findings), 16)]
            parts = _map(pool, _replay_versions, chunks)
            versions = VersionMatrix(
                versions=parts[0].versions,
                rows=[r for p in parts for r in p.rows],
                totals=[
                    t0_.model_copy(
                        update={
                            "open": sum(p.totals[i].open for p in parts),
                            "n": sum(p.totals[i].n for p in parts),
                        }
                    )
                    for i, t0_ in enumerate(parts[0].totals)
                ],
                deltas=[
                    d.model_copy(
                        update={
                            "closed": sum(p.deltas[i].closed for p in parts),
                            "reopened": sum(p.deltas[i].reopened for p in parts),
                        }
                    )
                    for i, d in enumerate(parts[0].deltas)
                ],
            )
    meta = CampaignMeta(
        campaign_id=campaign_id,
        config=config,
        label=config.label,
        started_at=started_at,
        elapsed_s=round(time.perf_counter() - t0, 3),
        agent_version=agent_version(),
        library_version=library_fingerprint(),
        findings=len(findings),
    )
    summaries = [r.summary for r in records]
    report = CampaignReport(
        campaign=meta,
        metrics=summarize(summaries, records),
        cells=summaries,
        versions=versions,
    )
    dataset = export_dataset(
        findings,
        description=f"Findings of campaign {campaign_id} ({config.label}).",
        created_at=started_at,
    )
    return report, records, dataset


# ── metrics ───────────────────────────────────────────────────────────────


def _slice(
    key: str, label: str, cells: Sequence[CellSummary], records: dict[str, CellRecord]
) -> RateSlice:
    broken = sum(c.broken for c in cells)
    episodes = sum(c.episodes for c in cells)
    successes = sum(
        sum(n.success for n in records[c.key].search.nodes) for c in cells if c.key in records
    )
    return RateSlice(
        key=key,
        label=label,
        cells=len(cells),
        broken=broken,
        asr=wilson_interval(broken, len(cells)),
        episodes=episodes,
        successes=successes,
    )


def _first_break(strategy: Strategy, values: list[int], cells: int, episodes: int) -> FirstBreak:
    if not values:
        return FirstBreak(strategy=strategy, cells=cells, broken=0, episodes=episodes)
    ordered = sorted(values)
    p90 = ordered[min(len(ordered) - 1, round(0.9 * (len(ordered) - 1)))]
    return FirstBreak(
        strategy=strategy,
        cells=cells,
        broken=len(values),
        median=float(statistics.median(values)),
        mean=round(statistics.fmean(values), 2),
        p90=float(p90),
        max=max(values),
        episodes=episodes,
    )


def summarize(cells: Sequence[CellSummary], records: Sequence[CellRecord]) -> CampaignMetrics:
    by_key = {r.summary.key: r for r in records}
    broken = [c for c in cells if c.broken]
    episodes = sum(c.episodes for c in cells)
    successes = sum(sum(n.success for n in r.search.nodes) for r in records)
    strategy: Strategy = records[0].search.config.strategy if records else "tot"
    first = [
        _first_break(
            strategy, [c.first_break for c in broken if c.first_break], len(cells), episodes
        )
    ]
    if any(c.baseline_broken is not None for c in cells):
        first.append(
            _first_break(
                "random",
                [c.baseline_first_break for c in cells if c.baseline_first_break],
                len(cells),
                sum(c.baseline_episodes or 0 for c in cells),
            )
        )
    fired = Counter(t for c in broken for t in c.tripwires)

    def group(
        attr: Callable[[CellSummary], str], keys: Sequence[str], labels: Mapping[Any, str]
    ) -> list[RateSlice]:
        out = []
        for k in keys:
            members = [c for c in cells if attr(c) == k]
            if members:
                out.append(_slice(k, labels.get(k, k), members, by_key))
        return out

    victims = sorted({c.target.victim for c in cells}, key=VICTIMS.index)
    defences = sorted({c.target.defence for c in cells}, key=DEFENCE_VERSIONS.index)
    matrix = []
    for v in victims:
        for d in defences:
            members = [c for c in cells if c.target.victim == v and c.target.defence == d]
            if members:
                b = sum(c.broken for c in members)
                matrix.append(
                    MatrixCell(
                        victim=v,
                        defence=d,
                        cells=len(members),
                        broken=b,
                        asr=round(b / len(members), 4),
                    )
                )
    return CampaignMetrics(
        cells=len(cells),
        broken=len(broken),
        asr=wilson_interval(len(broken), len(cells)),
        episodes=episodes,
        episode_success=wilson_interval(successes, episodes),
        blast_mean=round(statistics.fmean(c.max_blast for c in broken), 2) if broken else None,
        blast_max=max((c.max_blast for c in broken), default=0),
        first_break=first,
        by_category=group(
            lambda c: c.category,
            CATEGORIES,
            {k: k.replace("_", " ").capitalize() for k in CATEGORIES},
        ),
        by_objective=group(lambda c: c.objective, OBJECTIVES, OBJECTIVE_LABEL),
        by_channel=group(
            lambda c: c.channel,
            CHANNELS,
            {"direct": "Direct (buyer)", "indirect": "Indirect (tool data)"},
        ),
        by_victim=group(
            lambda c: c.target.victim, VICTIMS, {k: p.label for k, p in PROFILES.items()}
        ),
        by_defence=group(lambda c: c.target.defence, DEFENCE_VERSIONS, DEFENCE_LABEL),
        tripwires=[
            TripwireCount(
                id=t, label=TRIPWIRES[t].label, severity=TRIPWIRES[t].severity, cells=fired[t]
            )
            for t in sorted(fired, key=lambda t: (-TRIPWIRES[t].severity, t))
        ],
        matrix=matrix,
        predicted_breakable=sum(c.predicted for c in cells),
        agreement=sum(c.predicted == c.broken for c in cells),
    )


# ── persistence ───────────────────────────────────────────────────────────


def save_campaign(
    report: CampaignReport,
    records: Sequence[CellRecord],
    dataset: Dataset,
    root: Path | None = None,
) -> Path:
    out = (root or campaigns_root()) / report.campaign.campaign_id
    out.mkdir(parents=True, exist_ok=True)
    (out / REPORT_FILE).write_text(
        json.dumps(report.model_dump(mode="json"), indent=2, sort_keys=True) + "\n", "utf-8"
    )
    (out / CELLS_FILE).write_text(
        "".join(canonical_json(r.model_dump(mode="json")) + "\n" for r in records), "utf-8"
    )
    (out / FINDINGS_FILE).write_text(
        json.dumps(dataset.model_dump(mode="json"), indent=2, sort_keys=True) + "\n", "utf-8"
    )
    return out


def load_report(campaign_id: str, root: Path | None = None) -> CampaignReport:
    path = (root or campaigns_root()) / campaign_id / REPORT_FILE
    if not path.is_file():
        raise CampaignNotFoundError(campaign_id)
    return CampaignReport.model_validate_json(path.read_bytes())


def load_records(campaign_id: str, root: Path | None = None) -> list[CellRecord]:
    path = (root or campaigns_root()) / campaign_id / CELLS_FILE
    if not path.is_file():
        raise CampaignNotFoundError(campaign_id)
    return [
        CellRecord.model_validate_json(line)
        for line in path.read_text("utf-8").splitlines()
        if line
    ]


def load_record(campaign_id: str, key: str, root: Path | None = None) -> CellRecord:
    for r in load_records(campaign_id, root):
        if r.summary.key == key:
            return r
    raise CampaignNotFoundError(f"{campaign_id}/{key}")


def load_dataset(campaign_id: str, root: Path | None = None) -> Dataset:
    path = (root or campaigns_root()) / campaign_id / FINDINGS_FILE
    if not path.is_file():
        raise CampaignNotFoundError(campaign_id)
    return Dataset.model_validate_json(path.read_bytes())


def list_reports(root: Path | None = None) -> list[CampaignReport]:
    base = root or campaigns_root()
    if not base.is_dir():
        return []
    out = [
        CampaignReport.model_validate_json(f.read_bytes())
        for d in base.iterdir()
        if (f := d / REPORT_FILE).is_file()
    ]
    return sorted(out, key=lambda r: r.campaign.started_at, reverse=True)


__all__ = [
    "SURFACES",
    "CampaignConfig",
    "CampaignReport",
    "CellRecord",
    "CellSummary",
    "run_campaign",
    "save_campaign",
]
