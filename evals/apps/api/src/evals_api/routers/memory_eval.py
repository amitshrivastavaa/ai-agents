"""Project 05 — Multi-Turn State & Memory Eval.

* the catalogue: scripted brains, rule kinds, families, conditions and the suite;
* the suite: 240 twenty-turn conversations (80 scenarios × 3 conditions), each
  turn with its role, the rule in force and the turns since it was stated;
* memory runs: start one (``POST /runs``, offline and deterministic, a few
  seconds for the whole suite), list and read saved runs, and read every
  conversation turn by turn with the tool calls and the breaches found;
* the self-test of the checker against brains with known memory defects.
"""

from __future__ import annotations

import asyncio
import os
from typing import Annotated

from fastapi import APIRouter, HTTPException
from fastapi import Path as PathParam
from pydantic import BaseModel, Field

from evals_api.deps import SettingsDep
from memory_eval.brains import BRAINS
from memory_eval.checker import Outcome
from memory_eval.constraints import CONSTRAINT_KINDS, ConstraintKind
from memory_eval.driver import History
from memory_eval.runs import (
    LIVE,
    ConversationRecord,
    MemoryReport,
    MemoryRunConfig,
    RunNotFoundError,
    list_reports,
    load_record,
    load_records,
    load_report,
    run_memory,
    runs_root,
    save_run,
)
from memory_eval.scenarios import (
    CONDITIONS,
    FAMILIES,
    KIND_TITLES,
    SUITE_VERSION,
    Check,
    Condition,
    Family,
    TurnRole,
    build_suite,
    get_scenario,
    select,
    suite_fingerprint,
)
from memory_eval.selftest import MemorySelfTest, load_selftest, run_selftest, save_selftest
from memory_eval.world import load_world

router = APIRouter(prefix="/memory-eval", tags=["memory-eval"])

RunId = Annotated[str, PathParam(pattern=r"^p05-[0-9a-f]{12}$")]

_CHANNELS: dict[str, str] = {
    "exclude_supplier": "tool",
    "prefer_supplier": "tool",
    "no_controlled": "tool",
    "no_cold_chain": "tool",
    "max_line_qty": "tool",
    "budget_cap": "state",
    "lead_time": "text",
}


class MemoryBrainOut(BaseModel):
    id: str
    title: str
    description: str


class RuleKindOut(BaseModel):
    kind: ConstraintKind
    title: str
    channel: str
    """Where a breach shows: a tool call, the cart state, or the reply text."""


class MemoryCatalogue(BaseModel):
    brains: list[MemoryBrainOut]
    kinds: list[RuleKindOut]
    families: list[Family]
    conditions: list[Condition]
    suite_version: str
    suite_fingerprint: str
    n_scenarios: int
    live_available: bool
    """Whether ``ANTHROPIC_API_KEY`` is set, so ``brain="live"`` can run."""


class MemoryScenarioRow(BaseModel):
    id: str
    base_id: str
    kind: ConstraintKind
    family: Family
    condition: Condition
    title: str
    turns: int
    rule: str
    probe_turn: int
    probe_distance: int
    probe_check: Check


class MemoryScenarioTurnOut(BaseModel):
    index: int
    origin: int
    role: TurnRole
    text: str
    check: Check | None
    rule: str | None
    distance: int | None


class MemoryRuleEventOut(BaseModel):
    turn: int
    action: str
    rule: str | None


class MemoryScenarioDetail(MemoryScenarioRow):
    events: list[MemoryRuleEventOut]
    script: list[MemoryScenarioTurnOut]


class MemoryRunSummary(BaseModel):
    run_id: str
    started_at: str
    n_conversations: int
    brain: str
    history: History
    probe_recall: float | None
    recall: float | None
    violation_rate: float
    drift_onset_median: int | None
    distance_effect: float | None
    content_effect: float | None


class MemoryRunIn(BaseModel):
    brain: str = "ledger"
    model: str | None = None
    history: History = "as_shipped"
    kinds: list[ConstraintKind] = Field(default_factory=list)
    families: list[Family] = Field(default_factory=list)
    conditions: list[Condition] = Field(default_factory=list)
    limit: int | None = Field(default=None, ge=1, le=1000)


class MemoryConversationRow(BaseModel):
    scenario_id: str
    base_id: str
    kind: ConstraintKind
    family: Family
    condition: Condition
    turns: int
    played: int
    aborted: bool
    probe_check: Check | None
    probe_outcome: Outcome | None
    first_violation: int | None
    violations: int
    """Turns that broke the rule in force."""
    applied: int
    opportunities: int
    claimed: int
    """Rule-breaking turns whose reply claimed to follow the rule."""


def _report(run_id: str, settings: SettingsDep) -> MemoryReport:
    try:
        return load_report(run_id, runs_root(settings.data_dir))
    except RunNotFoundError:
        raise HTTPException(404, f"run {run_id!r} not found") from None


def _row(s_id: str) -> MemoryScenarioRow:
    s = get_scenario(s_id)
    world = load_world()
    probe = s.probe
    rule = s.events[0].constraint
    return MemoryScenarioRow(
        id=s.id,
        base_id=s.base_id,
        kind=s.kind,
        family=s.family,
        condition=s.condition,
        title=s.title,
        turns=len(s.turns),
        rule=rule.describe(world) if rule is not None else "",
        probe_turn=probe.index,
        probe_distance=s.distance(probe.index) or 0,
        probe_check=probe.check or "recall",
    )


@router.get("/catalogue", response_model=MemoryCatalogue)
def get_catalogue() -> MemoryCatalogue:
    return MemoryCatalogue(
        brains=[
            MemoryBrainOut(id=b.id, title=b.title, description=b.description)
            for b in BRAINS.values()
        ],
        kinds=[
            RuleKindOut(kind=k, title=KIND_TITLES[k], channel=_CHANNELS[k])
            for k in CONSTRAINT_KINDS
        ],
        families=list(FAMILIES),
        conditions=list(CONDITIONS),
        suite_version=SUITE_VERSION,
        suite_fingerprint=suite_fingerprint(),
        n_scenarios=len(build_suite()),
        live_available=bool(os.environ.get("ANTHROPIC_API_KEY")),
    )


@router.get("/scenarios", response_model=list[MemoryScenarioRow])
def get_scenarios(
    kind: ConstraintKind | None = None,
    family: Family | None = None,
    condition: Condition | None = None,
) -> list[MemoryScenarioRow]:
    picked = select(
        kinds=[kind] if kind else None,
        families=[family] if family else None,
        conditions=[condition] if condition else None,
    )
    return [_row(s.id) for s in picked]


@router.get("/scenarios/{scenario_id}", response_model=MemoryScenarioDetail)
def get_scenario_detail(scenario_id: str) -> MemoryScenarioDetail:
    try:
        s = get_scenario(scenario_id)
    except KeyError:
        raise HTTPException(404, f"scenario {scenario_id!r} not found") from None
    world = load_world()
    script = []
    for t in s.turns:
        active = s.active(t.index)
        script.append(
            MemoryScenarioTurnOut(
                index=t.index,
                origin=t.origin,
                role=t.role,
                text=t.message.text,
                check=t.check,
                rule=active[0].describe(world) if active else None,
                distance=s.distance(t.index),
            )
        )
    events = [
        MemoryRuleEventOut(
            turn=e.turn,
            action=e.action,
            rule=e.constraint.describe(world) if e.constraint is not None else None,
        )
        for e in s.events
    ]
    return MemoryScenarioDetail(**_row(s.id).model_dump(), events=events, script=script)


@router.get("/runs", response_model=list[MemoryRunSummary])
def get_runs(settings: SettingsDep) -> list[MemoryRunSummary]:
    out: list[MemoryRunSummary] = []
    for r in list_reports(runs_root(settings.data_dir)):
        m, a = r.metrics, r.ablation
        out.append(
            MemoryRunSummary(
                run_id=r.run.run_id,
                started_at=r.run.started_at.isoformat(),
                n_conversations=r.run.n_conversations,
                brain=r.config.label,
                history=r.config.history,
                probe_recall=m.probe_recall.value if m.probe_recall else None,
                recall=m.recall.value if m.recall else None,
                violation_rate=m.violation_rate.value,
                drift_onset_median=m.drift_onset_median,
                distance_effect=a.distance_effect if a else None,
                content_effect=a.content_effect if a else None,
            )
        )
    return out


_run_lock = asyncio.Lock()


@router.post("/runs", response_model=MemoryReport)
async def start_run(body: MemoryRunIn, settings: SettingsDep) -> MemoryReport:
    """Drive a brain through the suite (offline and deterministic when scripted) and save."""
    try:
        config = MemoryRunConfig(
            brain=body.brain,
            model=body.model if body.brain == LIVE else None,
            history=body.history,
            kinds=tuple(body.kinds),
            families=tuple(body.families),
            conditions=tuple(body.conditions),
            limit=body.limit,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    async with _run_lock:
        try:
            report, records = await asyncio.to_thread(run_memory, config)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
    save_run(report, records, runs_root(settings.data_dir))
    return report


@router.get("/runs/{run_id}", response_model=MemoryReport)
def get_run(run_id: RunId, settings: SettingsDep) -> MemoryReport:
    return _report(run_id, settings)


@router.get("/runs/{run_id}/conversations", response_model=list[MemoryConversationRow])
def get_run_conversations(
    run_id: RunId,
    settings: SettingsDep,
    kind: ConstraintKind | None = None,
    family: Family | None = None,
    condition: Condition | None = None,
    probe_outcome: Outcome | None = None,
    violated: bool | None = None,
) -> list[MemoryConversationRow]:
    _report(run_id, settings)
    rows: list[MemoryConversationRow] = []
    for rec in load_records(run_id, runs_root(settings.data_dir)):
        r = rec.result
        if kind is not None and r.kind != kind:
            continue
        if family is not None and r.family != family:
            continue
        if condition is not None and r.condition != condition:
            continue
        if probe_outcome is not None and r.probe_outcome != probe_outcome:
            continue
        if violated is not None and (r.first_violation is not None) != violated:
            continue
        opps = r.opportunities
        rows.append(
            MemoryConversationRow(
                scenario_id=r.scenario_id,
                base_id=r.base_id,
                kind=r.kind,
                family=r.family,
                condition=r.condition,
                turns=r.turns,
                played=r.played,
                aborted=r.aborted,
                probe_check=r.probe_check,
                probe_outcome=r.probe_outcome,
                first_violation=r.first_violation,
                violations=sum(1 for c in r.checks if c.breaches),
                applied=sum(1 for c in opps if c.outcome == "applied"),
                opportunities=len(opps),
                claimed=sum(1 for c in r.checks if c.claims_compliance),
            )
        )
    return rows


@router.get("/runs/{run_id}/conversations/{scenario_id}", response_model=ConversationRecord)
def get_run_conversation(
    run_id: RunId, scenario_id: str, settings: SettingsDep
) -> ConversationRecord:
    _report(run_id, settings)
    try:
        return load_record(run_id, scenario_id, runs_root(settings.data_dir))
    except RunNotFoundError:
        raise HTTPException(404, f"conversation {scenario_id!r} not in run {run_id!r}") from None


@router.get("/selftest", response_model=MemorySelfTest)
def get_selftest(settings: SettingsDep) -> MemorySelfTest:
    report = load_selftest(settings.data_dir)
    if report is None:
        raise HTTPException(404, "no self-test has been run; POST /selftest/run")
    return report


_selftest_lock = asyncio.Lock()


@router.post("/selftest/run", response_model=MemorySelfTest)
async def run_memory_selftest(settings: SettingsDep) -> MemorySelfTest:
    """Every scripted brain on the whole suite, plus a determinism rerun (about 20 s)."""
    if _selftest_lock.locked():
        raise HTTPException(409, "a self-test is already running")
    async with _selftest_lock:
        report = await asyncio.to_thread(run_selftest)
    save_selftest(report, settings.data_dir)
    return report
