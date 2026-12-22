"""A study: every probe, in every environment and the reference loop, run twice.

The second pass re-runs every episode from its seed and compares trajectory hashes
(the determinism check of PREREGISTRATION.md §4). A study is *confirmatory* only when
it is the whole pre-registered design: full sample sizes, every pre-registered
environment, every probe, the determinism pass, an unchanged plan, and a start after
the plan was committed.

Layout under ``<data_dir>/framework-teardown/studies/<id>/``:

- ``study.json``: spec, environments, the plan check, determinism and the analysis.
- ``episodes.jsonl.gz``: one scored record per episode.
- ``trajectories/<probe>__<arm>__<env>.jsonl.gz``: the replayable trajectories.
"""

from __future__ import annotations

import gzip
import json
import re
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import Field

from evalkit.schemas import Contract
from framework_teardown.analysis import Analysis, analyse
from framework_teardown.environments import ENV_KEYS, ENVIRONMENTS, EnvInfo, env_spec
from framework_teardown.harness import (
    REFERENCE,
    EpisodeRecord,
    EpisodeResult,
    jobs_for,
    run_framework_jobs,
    run_reference_job,
)
from framework_teardown.prereg import PreregStatus, check, ran_after_preregistration
from framework_teardown.probekit.probes import CONFIRMATORY_PROBES, PROBES
from framework_teardown.probekit.trace import digest

STUDY_ID = re.compile(r"^ft-[0-9a-f]{12}$")
HARNESS_DEVIATIONS = (
    "H5's margin cannot be met at its registered sample size. Zero duplicates in 60 runs "
    "has a Wilson upper bound of 0.0602, above the 0.06 margin, so 'equivalence shown' "
    "was unreachable as written. The self-test found this after registration. The rule "
    "is applied unchanged and reported as 'equivalence not shown'. The duplicate count, "
    "the bound and the comparison with the reference loop are shown next to it.",
    "Every framework run sets recursion_limit to 10,000. The plan does not mention it: "
    "older LangGraph releases default to 25 steps, which would stop the long H1 runs for "
    "a reason unrelated to the hypotheses. It changes no arm's middleware.",
    "The trajectory hash used by the determinism check ignores two things: the order of "
    "tool calls inside one concurrent batch, and random UUIDs (langchain 1.0.0 embeds "
    "message ids in its summarization prompt). Both were found in development runs. "
    "Scores never depended on either. Stored trajectories keep the raw order and text.",
    "E1, an exploratory probe of side effects in flight during a failure, was added after "
    "registration, when a development run's determinism pass showed H5's outcome varying "
    "between identical runs. It is descriptive only and has no test or decision.",
    "The self-test's planted outage defect was corrected after registration. It first "
    "tried the fallback before swallowing the error, so the defect never showed. This "
    "changes the instrument check, not H4.",
)

Progress = Callable[[str, int, int], None]


class StudyError(RuntimeError):
    pass


class StudySpec(Contract):
    name: str = ""
    envs: list[str] = Field(default_factory=lambda: list(ENV_KEYS))
    probes: list[str] = Field(default_factory=lambda: list(PROBES))
    scale: float = Field(default=1.0, gt=0, le=1.0)
    determinism: bool = True
    workers: int = Field(default=4, ge=1, le=32)

    def study_id(self) -> str:
        body = self.model_dump(exclude={"name", "workers"})
        return "ft-" + digest(body, 12)

    @property
    def full_design(self) -> bool:
        pre = {e.key for e in ENVIRONMENTS if e.preregistered}
        return (
            self.scale == 1.0
            and pre <= set(self.envs)
            and set(CONFIRMATORY_PROBES) <= set(self.probes)
            and self.determinism
        )


class DeterminismCell(Contract):
    probe: str
    runtime: str
    checked: int = 0
    trajectory_mismatches: int = 0
    score_mismatches: int = 0


class DeterminismReport(Contract):
    checked: int = 0
    trajectory_mismatches: int = 0
    score_mismatches: int = 0
    by_probe: list[DeterminismCell] = Field(default_factory=list)
    """Per probe and runtime (``framework`` or ``reference``)."""
    examples: list[dict[str, Any]] = Field(default_factory=list)

    def reference_deterministic(self) -> bool:
        return all(c.trajectory_mismatches == 0 for c in self.by_probe if c.runtime == "reference")


class TeardownStudySummary(Contract):
    id: str
    name: str
    created_at: datetime
    duration_s: float
    confirmatory: bool
    episodes: int
    harness_errors: int
    not_applicable: int
    supported: list[str]
    envs: list[str]
    scale: float


class Study(Contract):
    id: str
    name: str
    spec: StudySpec
    created_at: datetime
    duration_s: float
    confirmatory: bool
    confirmatory_reasons: list[str]
    """Why the study is not confirmatory (empty when it is)."""
    prereg: PreregStatus
    environments: list[EnvInfo]
    env_notes: dict[str, str]
    deviations: list[str]
    counts: dict[str, int]
    determinism: DeterminismReport
    analysis: Analysis

    def summary(self) -> TeardownStudySummary:
        return TeardownStudySummary(
            id=self.id,
            name=self.name,
            created_at=self.created_at,
            duration_s=self.duration_s,
            confirmatory=self.confirmatory,
            episodes=sum(self.counts.values()),
            harness_errors=self.counts.get("harness_error", 0),
            not_applicable=self.counts.get("not_applicable", 0),
            supported=self.analysis.supported,
            envs=self.spec.envs,
            scale=self.spec.scale,
        )


# ------------------------------------------------------------------- persistence


def studies_dir(data_dir: Path) -> Path:
    return data_dir / "framework-teardown" / "studies"


def _study_dir(data_dir: Path, study_id: str) -> Path:
    if not STUDY_ID.match(study_id):
        raise StudyError(f"not a study id: {study_id!r}")
    return studies_dir(data_dir) / study_id


def _traj_name(probe: str, arm: str, env: str) -> str:
    return f"{probe}__{arm}__{env.replace('@', '-at-')}.jsonl.gz"


def save(study: Study, results: list[EpisodeResult], data_dir: Path) -> Path:
    root = _study_dir(data_dir, study.id)
    (root / "trajectories").mkdir(parents=True, exist_ok=True)
    for old in (root / "trajectories").glob("*.jsonl.gz"):
        old.unlink()
    with gzip.open(root / "episodes.jsonl.gz", "wt", encoding="utf-8") as f:
        for r in results:
            f.write(r.record.model_dump_json() + "\n")
    groups: dict[str, list[EpisodeResult]] = {}
    for r in results:
        if r.trajectory is not None:
            groups.setdefault(_traj_name(r.record.probe, r.record.arm, r.record.env), []).append(r)
    for name, rows in groups.items():
        with gzip.open(root / "trajectories" / name, "wt", encoding="utf-8") as f:
            for r in rows:
                line = {
                    "seed": r.record.seed,
                    "params": r.record.params,
                    "facts": r.facts,
                    "trajectory": r.trajectory,
                }
                f.write(json.dumps(line, separators=(",", ":")) + "\n")
    (root / "study.json").write_text(study.model_dump_json(indent=2))
    return root


# Things that went wrong during a specific stored run, found after it and disclosed with
# it. They are added to the study's deviations whenever it is loaded, so the report, the
# API and the UI all state them; the stored data itself is never edited.
RUN_INCIDENTS: dict[str, tuple[str, ...]] = {
    "ft-bf517bd85c51": (
        "Incident during the run (disclosed after it): for about 20 seconds of the first "
        "pass, the probe kit's outage exception was renamed (ModelDown to ModelDownError) "
        "and then reverted. Workers that started in that window recorded the other name. "
        "Effects: (a) 180 stored trajectories of the outage probe on langchain 1.4.0, arms "
        "lg_fallback_only and lg_retry_only, contain the other name, which is all 180 of "
        "the outage probe's trajectory mismatches in the repeatability check; their scores "
        "match the second pass exactly. (b) 20 exploratory E1 episodes on 1.4.0 "
        "(charge_latency_ms = 50) failed to import and are recorded as harness errors. No "
        "confirmatory arm and no primary-version episode was affected.",
    ),
}


def load(study_id: str, data_dir: Path) -> Study:
    path = _study_dir(data_dir, study_id) / "study.json"
    if not path.exists():
        raise StudyError(f"study {study_id!r} not found")
    study = Study.model_validate_json(path.read_text())
    incidents = [i for i in RUN_INCIDENTS.get(study_id, ()) if i not in study.deviations]
    if incidents:
        study = study.model_copy(update={"deviations": [*study.deviations, *incidents]})
    return study


def load_episodes(study_id: str, data_dir: Path) -> list[EpisodeRecord]:
    path = _study_dir(data_dir, study_id) / "episodes.jsonl.gz"
    if not path.exists():
        raise StudyError(f"episodes of {study_id!r} not found")
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return [EpisodeRecord.model_validate_json(line) for line in f if line.strip()]


def load_trajectory(
    study_id: str, data_dir: Path, probe: str, arm: str, env: str, seed: int, params: dict[str, Any]
) -> dict[str, Any] | None:
    path = _study_dir(data_dir, study_id) / "trajectories" / _traj_name(probe, arm, env)
    if not path.exists():
        return None
    want = json.dumps(params, sort_keys=True)
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for line in f:
            row = json.loads(line)
            if row["seed"] == seed and json.dumps(row["params"], sort_keys=True) == want:
                return dict(row)
    return None


def list_studies(data_dir: Path) -> list[TeardownStudySummary]:
    root = studies_dir(data_dir)
    if not root.exists():
        return []
    out = []
    for path in root.glob("ft-*/study.json"):
        try:
            out.append(Study.model_validate_json(path.read_text()).summary())
        except ValueError:
            continue
    return sorted(out, key=lambda s: s.created_at, reverse=True)


# --------------------------------------------------------------------- running


def _key(r: EpisodeRecord) -> tuple[str, str, str, int, str]:
    return (r.probe, r.arm, r.env, r.seed, json.dumps(r.params, sort_keys=True))


def _execute(
    spec: StudySpec, data_dir: Path, progress: Progress | None, phase: str, total: int
) -> tuple[list[EnvInfo], list[EpisodeResult]]:
    done = 0
    envs: list[EnvInfo] = []
    results: list[EpisodeResult] = []

    def tick(n: int) -> None:
        nonlocal done
        done += n
        if progress:
            progress(phase, done, total)

    for job in jobs_for(spec.probes, "reference", spec.scale):
        results.append(run_reference_job(job))
        tick(1)
    framework_jobs = jobs_for(spec.probes, "langgraph", spec.scale)
    for key in spec.envs:
        info, rows = run_framework_jobs(
            key, framework_jobs, data_dir, workers=spec.workers, progress=tick
        )
        if info is not None:
            envs.append(info)
        results.extend(rows)
    return envs, results


def compare_runs(first: list[EpisodeRecord], second: list[EpisodeRecord]) -> DeterminismReport:
    """Compare two runs of the same episodes by trajectory hash and score."""
    by_key = {_key(r): r for r in first}
    checked = traj_bad = score_bad = 0
    examples: list[dict[str, Any]] = []
    cells: dict[tuple[str, str], list[int]] = {}
    for b in second:
        a = by_key.get(_key(b))
        if a is None or a.status != "ok" or b.status != "ok":
            continue
        checked += 1
        traj = a.trajectory_hash != b.trajectory_hash
        score = a.score != b.score
        traj_bad += traj
        score_bad += score
        cell = cells.setdefault(
            (a.probe, "reference" if a.env == REFERENCE else "framework"), [0, 0, 0]
        )
        cell[0] += 1
        cell[1] += traj
        cell[2] += score
        if (traj or score) and len(examples) < 20:
            examples.append(
                {
                    "probe": a.probe,
                    "arm": a.arm,
                    "env": a.env,
                    "seed": a.seed,
                    "params": a.params,
                    "trajectory": traj,
                    "score": score,
                }
            )
    return DeterminismReport(
        checked=checked,
        trajectory_mismatches=traj_bad,
        score_mismatches=score_bad,
        by_probe=[
            DeterminismCell(
                probe=p, runtime=rt, checked=c[0], trajectory_mismatches=c[1], score_mismatches=c[2]
            )
            for (p, rt), c in sorted(cells.items())
        ],
        examples=examples,
    )


def episode_count(spec: StudySpec) -> int:
    ref = len(jobs_for(spec.probes, "reference", spec.scale))
    fw = len(jobs_for(spec.probes, "langgraph", spec.scale))
    return ref + fw * len(spec.envs)


def run_study(spec: StudySpec, data_dir: Path, progress: Progress | None = None) -> Study:
    for key in spec.envs:
        env_spec(key)  # raises on an unknown environment
    unknown = [p for p in spec.probes if p not in PROBES]
    if unknown:
        raise StudyError(f"unknown probes: {', '.join(unknown)}")
    started = datetime.now(UTC)
    t0 = time.perf_counter()
    plan = check()
    total = episode_count(spec)
    envs, results = _execute(spec, data_dir, progress, "run", total)

    det = DeterminismReport()
    if spec.determinism:
        _, again = _execute(spec, data_dir, progress, "determinism", total)
        det = compare_runs([r.record for r in results], [r.record for r in again])

    records = [r.record for r in results]
    counts: dict[str, int] = {}
    for r in records:
        counts[r.status] = counts.get(r.status, 0) + 1
    reasons = []
    if not spec.full_design:
        reasons.append(
            "not the full pre-registered design (sizes, environments, probes or determinism pass)"
        )
    if not plan.matches:
        reasons.append("PREREGISTRATION.md differs from the committed plan")
    if not ran_after_preregistration(started):
        reasons.append("started before the plan was committed")
    env_keys = [*spec.envs]
    study = Study(
        id=spec.study_id(),
        name=spec.name
        or ("confirmatory study" if not reasons else f"exploratory study (scale {spec.scale:g})"),
        spec=spec,
        created_at=started,
        duration_s=round(time.perf_counter() - t0, 1),
        confirmatory=not reasons,
        confirmatory_reasons=reasons,
        prereg=plan,
        environments=envs,
        env_notes={e.key: e.note for e in ENVIRONMENTS if e.key in env_keys and e.note},
        deviations=[
            *(
                f"{e.key}: {e.note}"
                for e in ENVIRONMENTS
                if e.key in env_keys and not e.preregistered
            ),
            *HARNESS_DEVIATIONS,
        ],
        counts=counts,
        determinism=det,
        analysis=analyse(records, [*env_keys]),
    )
    save(study, results, data_dir)
    return study


def iter_records(study_id: str, data_dir: Path) -> Iterator[EpisodeRecord]:
    yield from load_episodes(study_id, data_dir)


__all__ = [
    "REFERENCE",
    "Study",
    "StudyError",
    "StudySpec",
    "TeardownStudySummary",
    "list_studies",
    "load",
    "load_episodes",
    "load_trajectory",
    "run_study",
]
