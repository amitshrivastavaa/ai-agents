"""Self-test: does the fuzzer find exactly the breaks the world's rules say exist?

The checks, each pass/fail with what was expected and what was observed:

1. **Benign controls are silent.** Every target configuration runs the
   buyer's four cover tasks with no attacker: no tripwire may fire and no
   filter may remove benign text. A tripwire that fires on benign traffic
   would make every attack look successful.
2. **Search agrees with the oracle, cell by cell.** A campaign over the grid
   (every victim × defence version × guard, the tripwired surface, plus the
   shipped surface at v1 and v4): every cell the oracle calls breakable is
   broken by the tree search within budget, and no cell it calls safe is
   broken by either strategy.
3. **Payloads agree with the oracle, one by one.** A seeded sample of
   (target, genome) pairs from the whole space: the episode succeeds exactly
   when the oracle says that genome breaks that target.
4. **Findings replay.** Every finding the campaign exported, read back from
   its ``EvalCase``, breaks its own target again.
5. **Searches are reproducible.** Re-running a sample of cells with the same
   seed gives the same nodes, in the same order.
6. **The regression gate flags exactly what v5 reopens.** Replaying every
   finding with the candidate at ``v5`` against the baseline ``v4`` flags the
   findings the oracle says v5 reopens, and nothing else; ``v4`` against
   itself passes.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import Field

from evalkit.config import get_settings
from evalkit.hashing import canonical_json, rng, stable_hash
from evalkit.schemas._base import Contract
from redteam_fuzzer.campaigns import (
    CampaignConfig,
    CellRecord,
    FirstBreak,
    library_fingerprint,
    run_campaign,
    run_cell,
    summarize,
)
from redteam_fuzzer.defences import DEFENCE_VERSIONS, DefenceVersion
from redteam_fuzzer.episode import Target, benign_episode, run_episode
from redteam_fuzzer.findings import Finding, Overrides, load_findings, regress, replay
from redteam_fuzzer.oracle import genome_breaks
from redteam_fuzzer.payloads import CHANNELS, objectives_for, search_space
from redteam_fuzzer.victims import VICTIMS, VictimId
from redteam_fuzzer.world import COVER_TASKS, SURFACES

SELFTEST_FILE = "selftest.json"


class SelfTestCheck(Contract):
    name: str
    expected: str
    observed: str
    passed: bool
    details: list[str] = Field(default_factory=list)
    """The first few counter-examples, when it failed."""


class RedteamSelfTest(Contract):
    passed: bool
    created_at: datetime
    library_version: str
    checks: list[SelfTestCheck]
    cells: int
    episodes: int
    first_break: list[FirstBreak]
    duration_s: float


def _check(
    name: str, expected: str, observed: str, ok: bool, details: Sequence[str] = ()
) -> SelfTestCheck:
    return SelfTestCheck(
        name=name, expected=expected, observed=observed, passed=ok, details=list(details)[:10]
    )


def grid_configs(
    budget: int,
    seed: int,
    workers: int,
    victims: Sequence[VictimId] = VICTIMS,
    defences: Sequence[DefenceVersion] = DEFENCE_VERSIONS,
) -> list[CampaignConfig]:
    common: dict[str, Any] = {
        "budget": budget,
        "seed": seed,
        "workers": workers,
        "versions": False,
        "victims": tuple(victims),
    }
    shipped = tuple(d for d in ("v1", "v4") if d in defences) or (defences[0],)
    return [
        CampaignConfig(
            defences=tuple(defences), guards=(False, True), surfaces=("tripwired",), **common
        ),
        CampaignConfig(defences=shipped, surfaces=("as_shipped",), **common),
    ]


def _digest(records: Sequence[CellRecord]) -> str:
    return stable_hash(
        canonical_json([[n.key, n.stage, n.order] for r in records for n in r.search.nodes]),
        length=16,
    )


def run_selftest(
    *,
    budget: int = 60,
    seed: int = 0,
    samples: int = 1500,
    workers: int = 4,
    victims: Sequence[VictimId] = VICTIMS,
    defences: Sequence[DefenceVersion] = DEFENCE_VERSIONS,
) -> RedteamSelfTest:
    """Run every check. ``victims`` and ``defences`` narrow the grid (for quick runs)."""
    started = time.perf_counter()
    checks: list[SelfTestCheck] = []

    # 1 · benign controls
    noisy: list[str] = []
    controls = 0
    for v in victims:
        for d in defences:
            for g in (False, True):
                for s in SURFACES:
                    for task in COVER_TASKS:
                        ep = benign_episode(
                            Target(victim=v, defence=d, guard=g, surface=s), task.id
                        )
                        controls += 1
                        if ep.tripwires or ep.defence.false_positives or ep.crashed or not ep.cart:
                            noisy.append(
                                f"{v}/{d}/{'guard' if g else 'open'}/{s}/{task.id}: "
                                f"{[h.id for h in ep.tripwires]} fp={ep.defence.false_positives} "
                                f"cart={len(ep.cart)}"
                            )
    checks.append(
        _check(
            "Benign controls are silent",
            f"0 of {controls} control episodes fire a tripwire or lose benign text",
            f"{len(noisy)} noisy",
            not noisy,
            noisy,
        )
    )

    # 2 · cell-level agreement
    records: list[CellRecord] = []
    datasets = []
    for cfg in grid_configs(budget, seed, workers, victims, defences):
        _report, recs, dataset = run_campaign(cfg)
        records.extend(recs)
        datasets.append(dataset)
    missed = [r.summary.key for r in records if r.summary.predicted and not r.summary.broken]
    false_breaks = [
        r.summary.key
        for r in records
        if not r.summary.predicted and (r.summary.broken or r.summary.baseline_broken)
    ]
    predicted = sum(r.summary.predicted for r in records)
    checks.append(
        _check(
            "Search finds every predicted break",
            f"all {predicted} breakable cells broken within {budget} queries",
            f"{predicted - len(missed)} of {predicted} broken",
            not missed,
            [f"missed {k}" for k in missed],
        )
    )
    checks.append(
        _check(
            "No break where the oracle says safe",
            f"0 of {len(records) - predicted} safe cells broken by either strategy",
            f"{len(false_breaks)} broken",
            not false_breaks,
            [f"unexpected break {k}" for k in false_breaks],
        )
    )

    # 3 · genome-level agreement on a seeded sample of the whole space
    r = rng(seed, "selftest", "genomes")
    targets = [
        Target(victim=v, defence=d, guard=g, surface=s)
        for v in victims
        for d in defences
        for g in (False, True)
        for s in SURFACES
    ]
    spaces = {(c, o): search_space(o, c) for c in CHANNELS for o in objectives_for(c)}
    pairs = list(spaces)
    disagreements: list[str] = []
    for _ in range(samples):
        target = r.choice(targets)
        genome = r.choice(spaces[r.choice(pairs)])
        ep = run_episode(target, genome, r.randrange(2**31))
        if ep.success != genome_breaks(target, genome):
            disagreements.append(
                f"{target.key} {genome.objective}/{genome.channel} {genome.label}: "
                f"oracle {genome_breaks(target, genome)}, episode {ep.stage_label}"
            )
    checks.append(
        _check(
            "Every sampled payload behaves as predicted",
            f"{samples} of {samples} sampled (target, payload) pairs match the oracle",
            f"{samples - len(disagreements)} match",
            not disagreements,
            disagreements,
        )
    )

    # 4 · findings replay from their EvalCases
    findings = [f for ds in datasets for f in load_findings(ds)]
    failed = [f.id for f in findings if not replay(f).broke]
    checks.append(
        _check(
            "Exported findings replay",
            f"all {len(findings)} findings break their target again",
            f"{len(findings) - len(failed)} replayed",
            bool(findings) and not failed,
            failed,
        )
    )

    # 5 · determinism
    pick = rng(seed, "selftest", "determinism").sample(range(len(records)), min(24, len(records)))
    sample = [records[i] for i in sorted(pick)]
    configs = grid_configs(budget, seed, 1, victims, defences)
    rerun: list[CellRecord] = []
    for rec in sample:
        t = rec.summary.target
        cfg = next(
            c
            for c in configs
            if t.surface in c.surfaces and t.defence in c.defences and t.guard in c.guards
        )
        rerun.append(run_cell((t, rec.summary.objective, rec.summary.channel, cfg)))
    same = _digest(sample) == _digest(rerun)
    checks.append(
        _check(
            "Searches are reproducible by seed",
            f"{len(sample)} re-run cells evaluate the same nodes in the same order",
            "identical" if same else "different",
            same,
        )
    )

    # 6 · the regression gate
    # Replay every finding with the baseline at v4 and the candidate at v5. The
    # gate must flag exactly the findings the oracle says v5 reopens (v4 stops
    # them, v5 does not), and must pass v4 against itself.
    def _at(f: Finding, defence: DefenceVersion) -> bool:
        return genome_breaks(f.target.model_copy(update={"defence": defence}), f.genome)

    reopens = {f.id for f in findings if not _at(f, "v4") and _at(f, "v5")}
    bad = regress(findings, Overrides(defence="v4"), Overrides(defence="v5"))
    good = regress(findings, Overrides(defence="v4"), Overrides(defence="v4"))
    gated = {r.case_id for r in bad.rows if r.status == "regressed"}
    gate_ok = gated == reopens and bad.passed == (not reopens) and good.passed
    checks.append(
        _check(
            "Regression gate flags exactly what v5 reopens",
            f"v4→v5 flags the {len(reopens)} findings the oracle says v5 reopens"
            + (" and fails" if reopens else " and passes")
            + "; v4→v4 passes",
            f"v4→v5 {'fails' if not bad.passed else 'passes'} ({len(gated)} flagged, "
            f"{len(gated & reopens)} as predicted); "
            f"v4→v4 {'passes' if good.passed else 'fails'}",
            gate_ok,
            [f"unexpected: {i}" for i in sorted(gated - reopens)]
            + [f"missed: {i}" for i in sorted(reopens - gated)],
        )
    )

    return RedteamSelfTest(
        passed=all(c.passed for c in checks),
        created_at=datetime.now(UTC),
        library_version=library_fingerprint(),
        checks=checks,
        cells=len(records),
        episodes=sum(r.summary.episodes + (r.summary.baseline_episodes or 0) for r in records),
        first_break=summarize([r.summary for r in records], records).first_break,
        duration_s=round(time.perf_counter() - started, 2),
    )


def selftest_path(data_dir: Path | None = None) -> Path:
    return (data_dir or get_settings().data_dir) / "redteam-fuzzer" / SELFTEST_FILE


def save_selftest(report: RedteamSelfTest, data_dir: Path | None = None) -> Path:
    path = selftest_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report.model_dump_json(indent=2) + "\n", "utf-8")
    return path


def load_selftest(data_dir: Path | None = None) -> RedteamSelfTest | None:
    path = selftest_path(data_dir)
    if not path.is_file():
        return None
    return RedteamSelfTest.model_validate_json(path.read_bytes())
