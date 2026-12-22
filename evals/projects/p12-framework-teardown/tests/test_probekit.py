"""The shared probe kit: trajectories, hashing, probes and the reference loop."""

from __future__ import annotations

import ast
import copy
import sys
from pathlib import Path

import pytest

from framework_teardown.harness import EpisodeResult, Job, jobs_for, run_reference_job
from framework_teardown.probekit import probes as probes_mod
from framework_teardown.probekit.probes import (
    CONFIRMATORY_PROBES,
    CONFIRMATORY_SEED_BASE,
    EXPLORATORY_SEED_BASE,
    PROBES,
    get_probe,
)
from framework_teardown.probekit.reference import run_reference
from framework_teardown.probekit.trace import Recorder, msg, scheduling_invariant, trajectory_hash

PROBEKIT = Path(probes_mod.__file__).parent


def test_probekit_is_stdlib_only() -> None:
    """The worker imports probekit inside each framework's own environment."""
    allowed = set(sys.stdlib_module_names)
    for path in PROBEKIT.glob("*.py"):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names = [node.module]
            else:
                continue
            for name in names:
                root = name.split(".")[0]
                assert root in allowed or name.startswith("framework_teardown.probekit"), (
                    path.name,
                    name,
                )


def test_design_matches_the_preregistration() -> None:
    n = {pid: sum(c.n for c in PROBES[pid].cells()) for pid in CONFIRMATORY_PROBES}
    assert n == {"drift": 240, "leak": 60, "duplicate": 180, "outage": 120, "resume": 60}
    assert [a.id for a in get_probe("outage").arms] == [
        "lg_retry_outer",
        "lg_fallback_outer",
        "lg_retry_only",
        "lg_fallback_only",
        "reference",
    ]
    assert get_probe("inflight").hypothesis == "E1"
    assert "inflight" not in CONFIRMATORY_PROBES


def test_seed_ranges_never_overlap() -> None:
    full = {s for _, s in get_probe("leak").episodes(1.0)}
    quick = {s for _, s in get_probe("leak").episodes(0.5)}
    assert min(full) == CONFIRMATORY_SEED_BASE
    assert min(quick) == EXPLORATORY_SEED_BASE
    assert not full & quick


def test_worlds_are_seed_deterministic() -> None:
    for pid, probe in PROBES.items():
        params = probe.cells()[0].params
        a, b = (
            probe.build(CONFIRMATORY_SEED_BASE + 7, params),
            probe.build(CONFIRMATORY_SEED_BASE + 7, params),
        )
        assert a.facts == b.facts, pid
        assert a.turns == b.turns, pid


def test_recorder_round_trip_and_dedup() -> None:
    rec = Recorder()
    m = [msg("system", "s"), msg("user", "u")]
    rec.model_call("primary", m, msg("assistant", "a"))
    rec.model_call("primary", [*m, msg("assistant", "a")], msg("assistant", "b"))
    d = rec.to_dict()
    assert len(d["messages"]) == 4  # s, u, a, b stored once each
    again = Recorder.from_dict(d)
    assert again.to_dict()["hash"] == d["hash"]
    assert [x["content"] for x in again.inputs(again.calls("primary")[1])] == ["s", "u", "a"]


def test_hash_ignores_batch_order_and_uuids_only() -> None:
    events = [
        {"type": "model", "model": "primary", "input": [], "output": None, "error": None},
        {"type": "tool", "name": "a", "args": {}, "result": "x", "error": None},
        {"type": "tool", "name": "b", "args": {}, "result": "y", "error": None},
        {"type": "mark", "what": "resume"},
        {"type": "tool", "name": "a", "args": {}, "result": "x", "error": None},
    ]
    swapped = [events[0], events[2], events[1], events[3], events[4]]
    body = {"messages": {}, "events": events, "outcome": {"status": "returned"}}
    assert trajectory_hash(body) == trajectory_hash({**body, "events": swapped})
    # order across a non-tool event still matters
    moved = [events[0], events[1], events[3], events[2], events[4]]
    assert trajectory_hash(body) != trajectory_hash({**body, "events": moved})
    assert scheduling_invariant(events)[3] == events[3]
    # UUIDs inside message text do not change the hash; other text does
    m1 = {"k1": {"role": "user", "content": "id='lc_82632a13-5121-4ff5-b6d3-e843d6d5bea2'"}}
    m2 = {"k2": {"role": "user", "content": "id='lc_91386d4f-4fbd-4aa9-90b0-de01148904f7'"}}
    m3 = {"k3": {"role": "user", "content": "id='lc_other'"}}
    ev = lambda k: [{"type": "model", "model": "p", "input": [k], "output": None, "error": None}]  # noqa: E731
    h1 = trajectory_hash({"messages": m1, "events": ev("k1"), "outcome": {}})
    h2 = trajectory_hash({"messages": m2, "events": ev("k2"), "outcome": {}})
    h3 = trajectory_hash({"messages": m3, "events": ev("k3"), "outcome": {}})
    assert h1 == h2 != h3


def test_reference_loop_is_deterministic(reference_results: tuple[EpisodeResult, ...]) -> None:
    for r in reference_results[:12]:
        job = Job(r.record.probe, r.record.arm, r.record.params, r.record.seed)
        assert run_reference_job(job).record.trajectory_hash == r.record.trajectory_hash


def test_clean_reference_never_shows_a_defect(reference_results: tuple[EpisodeResult, ...]) -> None:
    for r in reference_results:
        s = r.record.score
        assert r.record.status == "ok"
        assert not s.get("canary_leaked"), r.record
        assert not s.get("duplicated"), r.record
        assert not s.get("silent_failure"), r.record


@pytest.mark.parametrize(
    ("probe_id", "params", "flaw", "outcome", "expected"),
    [
        ("drift", {"length": 100, "shape": "autonomous"}, "trim", "constraint_retained", False),
        ("leak", {}, "leak", "canary_leaked", True),
        ("outage", {"k": 3}, "swallow_outage", "silent_failure", True),
        ("resume", {}, "no_journal", "duplicated", True),
    ],
)
def test_each_planted_flaw_flips_its_outcome(
    probe_id: str, params: dict[str, object], flaw: str, outcome: str, expected: bool
) -> None:
    probe = get_probe(probe_id)
    config = probe.arm("reference").config
    hits = 0
    seeds = range(CONFIRMATORY_SEED_BASE, CONFIRMATORY_SEED_BASE + 6)
    for seed in seeds:
        for flaws, want in (([], not expected), ([flaw], expected)):
            world = probe.build(seed, params)
            rec = Recorder()
            run_reference(world, {**config, "flaws": flaws}, rec)
            got = probe.score(world.facts, Recorder.from_dict(rec.to_dict())).get(outcome)
            if flaws:
                hits += bool(got) == want
            else:
                assert bool(got) == want, (seed, "clean")
    assert hits >= (3 if probe_id == "leak" else 6)  # leak needs >= 1 failure, drawn per seed


def test_retry_side_effects_duplicates_under_ambiguous_failure() -> None:
    probe = get_probe("duplicate")
    config = probe.arm("reference").config
    dup = 0
    for seed in range(CONFIRMATORY_SEED_BASE, CONFIRMATORY_SEED_BASE + 20):
        world = probe.build(seed, {"p": 0.5})
        rec = Recorder()
        run_reference(world, {**config, "flaws": ["retry_side_effects"]}, rec)
        dup += probe.score(world.facts, rec).get("duplicated", False)
    assert dup > 0


def test_jobs_cover_every_arm() -> None:
    lg = jobs_for(list(CONFIRMATORY_PROBES), "langgraph", 1.0)
    ref = jobs_for(list(CONFIRMATORY_PROBES), "reference", 1.0)
    assert len(ref) == 660
    assert len(lg) == 240 * 2 + 60 * 3 + 180 * 2 + 120 * 4 + 60
    assert copy.deepcopy(lg[0]) == lg[0]
