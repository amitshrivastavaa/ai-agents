"""Runs probe episodes in every environment and in the reference loop, and scores them.

The framework runs out of process: in each version's own environment, a worker
(``adapters/langgraph_worker.py``) executes batches of episodes and streams
trajectories back. The reference loop runs in process. Scoring happens here, once,
for both, so the two arms are judged by the same code.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from evalkit.schemas import Contract
from framework_teardown.environments import EnvBuildError, EnvInfo, ensure_env
from framework_teardown.probekit.probes import get_probe
from framework_teardown.probekit.reference import run_reference
from framework_teardown.probekit.trace import Recorder

SRC = Path(__file__).resolve().parent.parent
WORKER = Path(__file__).resolve().parent / "adapters" / "langgraph_worker.py"
REFERENCE = "reference"
CHUNK = 40
WORKER_TIMEOUT_S = 1_800

Status = Literal["ok", "not_applicable", "harness_error"]


class EpisodeRecord(Contract):
    probe: str
    arm: str
    env: str
    """The environment key, or ``"reference"`` for the reference loop."""
    params: dict[str, Any]
    seed: int
    status: Status
    error: str | None = None
    score: dict[str, Any] = Field(default_factory=dict)
    trajectory_hash: str | None = None

    @property
    def block(self) -> int:
        return (self.seed % 1_000_000) % 3  # the episode index i, mod 3 (PREREGISTRATION.md §4)


@dataclass(frozen=True)
class Job:
    probe: str
    arm: str
    params: dict[str, Any]
    seed: int

    def wire(self) -> dict[str, Any]:
        return {"probe": self.probe, "arm": self.arm, "params": self.params, "seed": self.seed}


@dataclass
class EpisodeResult:
    record: EpisodeRecord
    facts: dict[str, Any] = field(default_factory=dict)
    trajectory: dict[str, Any] | None = None


def jobs_for(probes: Iterable[str], runtime: str, scale: float = 1.0) -> list[Job]:
    out: list[Job] = []
    for pid in probes:
        probe = get_probe(pid)
        for arm in probe.arms:
            if arm.runtime != runtime:
                continue
            for params, seed in probe.episodes(scale):
                out.append(Job(pid, arm.id, dict(params), seed))
    return out


def _score(job: Job, env: str, facts: dict[str, Any], trajectory: dict[str, Any]) -> EpisodeResult:
    probe = get_probe(job.probe)
    score = probe.score(facts, Recorder.from_dict(trajectory))
    return EpisodeResult(
        EpisodeRecord(
            probe=job.probe,
            arm=job.arm,
            env=env,
            params=job.params,
            seed=job.seed,
            status="ok",
            score=score,
            trajectory_hash=trajectory["hash"],
        ),
        facts=facts,
        trajectory=trajectory,
    )


def _failed(job: Job, env: str, status: Status, error: str) -> EpisodeResult:
    return EpisodeResult(
        EpisodeRecord(
            probe=job.probe,
            arm=job.arm,
            env=env,
            params=job.params,
            seed=job.seed,
            status=status,
            error=error[-2000:],
        )
    )


# ---------------------------------------------------------------- reference loop


def run_reference_job(job: Job) -> EpisodeResult:
    probe = get_probe(job.probe)
    world = probe.build(job.seed, job.params)
    rec = Recorder()
    run_reference(world, probe.arm(job.arm).config, rec)
    return _score(job, REFERENCE, world.facts, rec.to_dict())


# --------------------------------------------------------------- framework worker


def _run_chunk(python: str, env: str, chunk: list[Job]) -> list[EpisodeResult]:
    payload = json.dumps({"src": str(SRC), "jobs": [j.wire() for j in chunk]})
    try:
        done = subprocess.run(  # noqa: S603 - the environment's own python, no shell
            [python, str(WORKER)],
            input=payload,
            capture_output=True,
            text=True,
            timeout=WORKER_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        return [_failed(j, env, "harness_error", "worker timed out") for j in chunk]
    by_key: dict[tuple[str, str, int, str], dict[str, Any]] = {}
    for line in done.stdout.splitlines():
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if obj.get("kind") == "episode":
            key = (
                obj["probe"],
                obj["arm"],
                int(obj["seed"]),
                json.dumps(obj["params"], sort_keys=True),
            )
            by_key[key] = obj
    out: list[EpisodeResult] = []
    for j in chunk:
        obj = by_key.get((j.probe, j.arm, j.seed, json.dumps(j.params, sort_keys=True)))
        if obj is None:
            reason = done.stderr.strip().splitlines()[-1:] or ["no output"]
            out.append(
                _failed(j, env, "harness_error", f"worker exited {done.returncode}: {reason[0]}")
            )
        elif obj["status"] == "ok":
            out.append(_score(j, env, obj["facts"], obj["trajectory"]))
        else:
            out.append(_failed(j, env, obj["status"], obj.get("error") or ""))
    return out


def run_framework_jobs(
    env_key: str,
    jobs: list[Job],
    data_dir: Path,
    *,
    workers: int = 4,
    progress: Callable[[int], None] | None = None,
) -> tuple[EnvInfo | None, list[EpisodeResult]]:
    try:
        info = ensure_env(env_key, data_dir)
    except EnvBuildError as e:
        return None, [_failed(j, env_key, "harness_error", f"environment: {e}") for j in jobs]
    chunks = [jobs[i : i + CHUNK] for i in range(0, len(jobs), CHUNK)]
    results: list[EpisodeResult] = []
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for batch in pool.map(lambda c: _run_chunk(info.python, env_key, c), chunks):
            results.extend(batch)
            if progress:
                progress(len(batch))
    return info, results


def replay_episode(
    probe: str, arm: str, env: str, params: dict[str, Any], seed: int, data_dir: Path
) -> EpisodeResult:
    """Re-run one episode from its definition (for ``replay`` and the determinism check)."""
    job = Job(probe, arm, dict(params), int(seed))
    if env == REFERENCE:
        return run_reference_job(job)
    info = ensure_env(env, data_dir)
    return _run_chunk(info.python, env, [job])[0]
