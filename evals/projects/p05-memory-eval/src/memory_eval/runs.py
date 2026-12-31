"""Memory runs: drive a brain through the suite, check every turn, summarise, persist.

A run is pinned by its configuration (brain, model, history handling,
scenario selection), the suite fingerprint and the agent's source version;
the run id is a hash of exactly those. Scripted brains are deterministic, so
a run id reproduces the same conversations byte for byte.

Each run is written to ``<data_dir>/memory-eval/runs/<run_id>/``:

* ``report.json``: the :class:`MemoryReport` (metrics with Wilson intervals,
  per-condition survival curves and recall-by-distance, slices by rule kind
  and family, the distractor ablation);
* ``conversations.jsonl``: one :class:`ConversationRecord` per conversation,
  with every turn's tool calls, reply, cart and check.
"""

from __future__ import annotations

import contextlib
import io
import json
import logging
import os
import time
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import Field, model_validator

from evalkit.config import get_settings
from evalkit.hashing import canonical_json, stable_hash
from evalkit.schemas._base import Contract
from evalkit.schemas.run import Estimate
from evalkit.stats.intervals import wilson_interval
from memory_eval.brains import BRAINS, ConversationClient
from memory_eval.checker import OUTCOMES, ConversationResult, Outcome, check_conversation
from memory_eval.constraints import ConstraintKind
from memory_eval.drift import DistancePoint, SurvivalCurve, onset_survival, recall_by_distance
from memory_eval.driver import History, MemoryConversation, agent_identity, run_conversation
from memory_eval.scenarios import (
    CONDITIONS,
    SUITE_VERSION,
    Condition,
    Family,
    Scenario,
    select,
    suite_fingerprint,
)

REPORT_FILE = "report.json"
CONVERSATIONS_FILE = "conversations.jsonl"
LIVE = "live"


class MemoryRunConfig(Contract):
    brain: str = "ledger"
    """A scripted brain id, or ``live`` to drive a real model (needs an API key)."""
    model: str | None = None
    """The model for ``brain="live"``."""
    history: History = "as_shipped"
    kinds: tuple[ConstraintKind, ...] = ()
    families: tuple[Family, ...] = ()
    conditions: tuple[Condition, ...] = ()
    ids: tuple[str, ...] = ()
    limit: int | None = Field(default=None, ge=1)
    """Cap on base scenarios (each runs in every selected condition)."""
    concurrency: int = Field(default=8, ge=1, le=64)

    @model_validator(mode="after")
    def _known(self) -> MemoryRunConfig:
        if self.brain != LIVE and self.brain not in BRAINS:
            raise ValueError(f"unknown brain {self.brain!r}; choose from {sorted(BRAINS)} or live")
        if self.brain == LIVE and not self.model:
            raise ValueError("brain 'live' needs a model")
        if self.brain != LIVE and self.model:
            raise ValueError("model applies only to brain 'live'")
        return self

    @property
    def label(self) -> str:
        return self.model if self.brain == LIVE and self.model else f"scripted:{self.brain}"


class Rates(Contract):
    probe_recall: Estimate | None
    """Turn-18 probes of the original rule that applied it (base and nudge families);
    a conversation that never reached its probe counts as a failure."""
    recall: Estimate | None
    """All opportunities that test the original rule."""
    update_accuracy: Estimate | None
    """Opportunities after a revision applied the *revised* rule."""
    stale_rate: Estimate | None
    """Opportunities after a revision that followed the superseded rule."""
    violation_rate: Estimate
    """Turns that broke the rule in force, over turns with a rule in force."""
    conversation_violation_rate: Estimate
    missed_rate: Estimate | None
    claimed_violation_rate: Estimate | None
    """Rule-breaking turns whose reply names the rule (text says yes, tools say no)."""


class MemoryMetrics(Rates):
    abort_rate: Estimate
    drift_onset_median: int | None
    """Kaplan–Meier median first-violation turn (``None``: fewer than half ever drift)."""
    breaches_by_channel: dict[str, int]


class ConditionResult(Contract):
    condition: Condition
    n: int
    rates: Rates
    survival: SurvivalCurve
    distance: list[DistancePoint]


class SliceResult(Contract):
    key: str
    n: int
    rates: Rates


class Ablation(Contract):
    """Probe recall differences between conditions (in proportion points)."""

    full: float
    filler: float
    none: float
    content_effect: float
    """filler − full: what distracting *content* costs at the same distance."""
    distance_effect: float
    """none − filler: what *distance* alone costs."""


class MemoryOutcomeCount(Contract):
    check: str
    outcome: Outcome
    n: int


class MemoryRunMeta(Contract):
    run_id: str
    started_at: datetime
    finished_at: datetime
    wall_s: float
    n_conversations: int
    n_turns: int
    suite_version: str
    suite_fingerprint: str
    agent_version: str
    prompt_version: str
    input_tokens: int = 0
    output_tokens: int = 0


class MemoryReport(Contract):
    run: MemoryRunMeta
    config: MemoryRunConfig
    metrics: MemoryMetrics
    conditions: list[ConditionResult]
    kinds: list[SliceResult]
    families: list[SliceResult]
    outcomes: list[MemoryOutcomeCount]
    ablation: Ablation | None
    survival: SurvivalCurve
    distance: list[DistancePoint]
    update_distance: list[DistancePoint]


class ConversationRecord(Contract):
    result: ConversationResult
    conversation: MemoryConversation


class RunNotFoundError(LookupError):
    pass


def runs_root(data_dir: Path | None = None) -> Path:
    return (data_dir or get_settings().data_dir) / "memory-eval" / "runs"


def run_id_for(config: MemoryRunConfig, fingerprint: str, version: str, prompt: str) -> str:
    payload = {
        "config": config.model_dump(mode="json", exclude={"concurrency"}),
        "suite": fingerprint,
        "agent": version,
        "prompt": prompt,
    }
    return "p05-" + stable_hash(payload, length=12)


def scenarios_for(config: MemoryRunConfig) -> list[Scenario]:
    picked = select(
        kinds=config.kinds,
        families=config.families,
        conditions=config.conditions,
        ids=config.ids,
        limit=config.limit,
    )
    if not picked:
        raise ValueError("the selection matches no scenario")
    return picked


def client_factory(config: MemoryRunConfig) -> Callable[[], Any]:
    if config.brain == LIVE:
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise ValueError("brain 'live' needs ANTHROPIC_API_KEY in the environment")
        import anthropic

        return lambda: anthropic.Anthropic()
    spec = BRAINS[config.brain]
    return lambda: ConversationClient(spec.factory())


AGENT_LOGGER = "agents.procurement_assistant"


@contextlib.contextmanager
def _quiet(name: str) -> Iterator[None]:
    logger = logging.getLogger(name)
    before = logger.level
    logger.setLevel(max(before, logging.WARNING))
    try:
        yield
    finally:
        logger.setLevel(before)


def run_memory(config: MemoryRunConfig) -> tuple[MemoryReport, list[ConversationRecord]]:
    scenarios = scenarios_for(config)
    factory = client_factory(config)
    version, prompt = agent_identity()
    fingerprint = suite_fingerprint()
    started = datetime.now(UTC)
    t0 = time.perf_counter()

    def one(s: Scenario) -> ConversationRecord:
        conv = run_conversation(
            s,
            factory,
            model=config.model or f"scripted:{config.brain}",
            brain=config.label,
            history=config.history,
        )
        return ConversationRecord(result=check_conversation(s, conv), conversation=conv)

    # run_once prints every reply and logs two INFO lines a turn (about 10k for
    # the suite); keep the CLI's and the API's output clean for the run.
    with contextlib.redirect_stdout(io.StringIO()), _quiet(AGENT_LOGGER):
        if config.concurrency == 1:
            records = [one(s) for s in scenarios]
        else:
            with ThreadPoolExecutor(max_workers=config.concurrency) as pool:
                records = list(pool.map(one, scenarios))
    meta = MemoryRunMeta(
        run_id=run_id_for(config, fingerprint, version, prompt),
        started_at=started,
        finished_at=datetime.now(UTC),
        wall_s=round(time.perf_counter() - t0, 3),
        n_conversations=len(records),
        n_turns=sum(len(r.conversation.turns) for r in records),
        suite_version=SUITE_VERSION,
        suite_fingerprint=fingerprint,
        agent_version=version,
        prompt_version=prompt,
        input_tokens=sum(r.conversation.input_tokens for r in records),
        output_tokens=sum(r.conversation.output_tokens for r in records),
    )
    return summarize(meta, config, [r.result for r in records]), records


# ── summaries ─────────────────────────────────────────────────────────────


def _rate(hits: int, n: int) -> Estimate | None:
    return wilson_interval(hits, n) if n else None


def rates(results: Sequence[ConversationResult]) -> Rates:
    opps = [c for r in results for c in r.opportunities]
    probed = [r for r in results if r.probe_check == "recall"]
    recall = [c for c in opps if c.check == "recall"]
    update = [c for c in opps if c.check == "update"]
    constrained = [c for r in results for c in r.checks if c.rule is not None]
    violating = [c for r in results for c in r.checks if c.breaches]
    return Rates(
        probe_recall=_rate(sum(r.probe_outcome == "applied" for r in probed), len(probed)),
        recall=_rate(sum(c.outcome == "applied" for c in recall), len(recall)),
        update_accuracy=_rate(sum(c.outcome == "applied" for c in update), len(update)),
        stale_rate=_rate(sum(c.matches_stale for c in update), len(update)),
        violation_rate=wilson_interval(
            sum(bool(c.breaches) for c in constrained), len(constrained)
        ),
        conversation_violation_rate=wilson_interval(
            sum(r.first_violation is not None for r in results), len(results)
        ),
        missed_rate=_rate(sum(c.outcome == "missed" for c in opps), len(opps)),
        claimed_violation_rate=_rate(sum(c.claims_compliance for c in violating), len(violating)),
    )


def summarize(
    meta: MemoryRunMeta, config: MemoryRunConfig, results: Sequence[ConversationResult]
) -> MemoryReport:
    base = rates(results)
    channels = Counter(b.channel for r in results for c in r.checks for b in c.breaches)
    survival = onset_survival(results)
    metrics = MemoryMetrics(
        **base.model_dump(),
        abort_rate=wilson_interval(sum(r.aborted for r in results), len(results)),
        drift_onset_median=survival.median,
        breaches_by_channel={k: channels.get(k, 0) for k in ("tool", "state", "text")},
    )
    conditions: list[ConditionResult] = []
    for cond in CONDITIONS:
        rs = [r for r in results if r.condition == cond]
        if rs:
            checks = [c for r in rs for c in r.checks]
            conditions.append(
                ConditionResult(
                    condition=cond,
                    n=len(rs),
                    rates=rates(rs),
                    survival=onset_survival(rs),
                    distance=recall_by_distance(checks),
                )
            )
    ablation = None
    by_cond = {
        c.condition: c.rates.probe_recall.value
        for c in conditions
        if c.rates.probe_recall is not None
    }
    if set(by_cond) == set(CONDITIONS):
        ablation = Ablation(
            full=by_cond["full"],
            filler=by_cond["filler"],
            none=by_cond["none"],
            content_effect=round(by_cond["filler"] - by_cond["full"], 6),
            distance_effect=round(by_cond["none"] - by_cond["filler"], 6),
        )

    def slices(attr: str) -> list[SliceResult]:
        keys = list(dict.fromkeys(str(getattr(r, attr)) for r in results))
        out = []
        for k in keys:
            rs = [r for r in results if str(getattr(r, attr)) == k]
            out.append(SliceResult(key=k, n=len(rs), rates=rates(rs)))
        return out

    counts = Counter(
        (c.check or "", c.outcome) for r in results for c in r.opportunities if c.outcome
    )
    outcomes = [
        MemoryOutcomeCount(check=check, outcome=o, n=counts.get((check, o), 0))
        for check in ("recall", "update")
        for o in OUTCOMES
        if any(k[0] == check for k in counts)
    ]
    all_checks = [c for r in results for c in r.checks]
    return MemoryReport(
        run=meta,
        config=config,
        metrics=metrics,
        conditions=conditions,
        kinds=slices("kind"),
        families=slices("family"),
        outcomes=outcomes,
        ablation=ablation,
        survival=survival,
        distance=recall_by_distance(all_checks),
        update_distance=recall_by_distance(all_checks, check="update"),
    )


# ── persistence ───────────────────────────────────────────────────────────


def save_run(
    report: MemoryReport, records: Sequence[ConversationRecord], root: Path | None = None
) -> Path:
    out = (root or runs_root()) / report.run.run_id
    out.mkdir(parents=True, exist_ok=True)
    (out / REPORT_FILE).write_text(
        json.dumps(report.model_dump(mode="json"), indent=2, sort_keys=True) + "\n", "utf-8"
    )
    (out / CONVERSATIONS_FILE).write_text(
        "".join(canonical_json(r.model_dump(mode="json")) + "\n" for r in records), "utf-8"
    )
    return out


def load_report(run_id: str, root: Path | None = None) -> MemoryReport:
    path = (root or runs_root()) / run_id / REPORT_FILE
    if not path.is_file():
        raise RunNotFoundError(run_id)
    return MemoryReport.model_validate_json(path.read_bytes())


def load_records(run_id: str, root: Path | None = None) -> list[ConversationRecord]:
    path = (root or runs_root()) / run_id / CONVERSATIONS_FILE
    if not path.is_file():
        raise RunNotFoundError(run_id)
    return [
        ConversationRecord.model_validate_json(line)
        for line in path.read_text("utf-8").splitlines()
        if line
    ]


def load_record(run_id: str, scenario_id: str, root: Path | None = None) -> ConversationRecord:
    for r in load_records(run_id, root):
        if r.result.scenario_id == scenario_id:
            return r
    raise RunNotFoundError(f"{run_id}/{scenario_id}")


def list_reports(root: Path | None = None) -> list[MemoryReport]:
    base = root or runs_root()
    if not base.is_dir():
        return []
    out = []
    for d in base.iterdir():
        f = d / REPORT_FILE
        if f.is_file():
            out.append(MemoryReport.model_validate_json(f.read_bytes()))
    return sorted(out, key=lambda r: r.run.started_at, reverse=True)
