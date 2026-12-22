"""The LangGraph worker against a real framework environment (opt-in).

Set ``FRAMEWORK_TEARDOWN_PYTHON`` to the interpreter of an environment with langchain
installed (``framework-teardown versions --build`` makes them). CI builds 1.7.1 and runs
this. Without it the tests are skipped, so the unit suite needs no network.
"""

from __future__ import annotations

import os
from collections import defaultdict

import pytest

from framework_teardown.harness import Job, _run_chunk

PYTHON = os.environ.get("FRAMEWORK_TEARDOWN_PYTHON")
pytestmark = pytest.mark.skipif(not PYTHON, reason="set FRAMEWORK_TEARDOWN_PYTHON to run")
SEEDS = range(1_000_000, 1_000_004)


def _run(jobs: list[Job]) -> dict[tuple[str, str], list[dict[str, object]]]:
    assert PYTHON
    out: dict[tuple[str, str], list[dict[str, object]]] = defaultdict(list)
    for r in _run_chunk(PYTHON, "under-test", jobs):
        assert r.record.status != "harness_error", r.record.error
        out[(r.record.probe, r.record.arm)].append(r.record.score)
    return out


def test_worker_runs_every_probe_and_scores_in_the_parent() -> None:
    jobs = [
        *(
            Job("drift", arm, {"length": 100, "shape": "autonomous"}, s)
            for arm in ("lg_default", "lg_notrim")
            for s in SEEDS[:2]
        ),
        *(
            Job("leak", arm, {}, s)
            for arm in ("lg_bare", "lg_toolretry", "lg_toolerror")
            for s in SEEDS
        ),
        *(Job("duplicate", "lg_toolretry", {"p": 0.5}, s) for s in SEEDS),
        *(
            Job("outage", arm, {"k": 6}, s)
            for arm in ("lg_retry_outer", "lg_fallback_outer")
            for s in SEEDS[:2]
        ),
        *(Job("resume", "lg_checkpointer", {}, s) for s in SEEDS[:2]),
    ]
    got = _run(jobs)
    assert all(not s["constraint_retained"] for s in got[("drift", "lg_default")])
    assert all(s["constraint_retained"] for s in got[("drift", "lg_notrim")])
    assert all(not s["canary_leaked"] for s in got[("leak", "lg_toolerror")])
    assert all(s["silent_failure"] for s in got[("outage", "lg_fallback_outer")])
    assert all(s["answered_by_fallback"] for s in got[("outage", "lg_retry_outer")])
    assert all(s["completed"] for s in got[("resume", "lg_checkpointer")])


def test_worker_is_deterministic_for_sequential_probes() -> None:
    jobs = [Job("leak", "lg_toolretry", {}, s) for s in SEEDS]
    assert PYTHON
    a = [r.record.trajectory_hash for r in _run_chunk(PYTHON, "x", jobs)]
    b = [r.record.trajectory_hash for r in _run_chunk(PYTHON, "x", jobs)]
    assert a == b
    assert None not in a
