"""The golden trajectory store: approved runs the gate replays on every PR.

A golden store is captured from an *approved* driver (the scripted reference
agent offline, or a live model) over the Project 02 trajectory suite. For
every case it keeps:

* the cassette: a fingerprint of each model request and the full response;
* the trajectory the agent produced, normalised (timing stripped) so that
  re-capturing an unchanged checkout reproduces the store byte for byte;
* the grade it received when it was approved.

``<dir>/manifest.json`` pins the driver, the suite (name, version,
fingerprint), the grader, and the agent source and prompt versions at
capture time. ``<dir>/cases.jsonl.gz`` holds the records; the manifest
carries the SHA-256 of the *uncompressed* JSONL and a content fingerprint,
both verified on every load. Updating the goldens is an explicit, reviewable
act: run ``regression-gate golden capture`` and commit the result.
"""

from __future__ import annotations

import asyncio
import gzip
import hashlib
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import Field

from evalkit.hashing import canonical_json, stable_hash
from evalkit.runner import detect_git_sha
from evalkit.schemas import Contract
from evalkit.schemas.case import Dataset, EvalCase, Split
from evalkit.schemas.grade import Severity, Verdict
from evalkit.schemas.trajectory import MessageStep, Trajectory
from evalkit.sut.protocol import RunContext
from regression_gate.cassette import RecordedExchange, RecordingClient
from trajectory_grader.agents import DriverSpec, build_agent
from trajectory_grader.grader import GRADER_ID, GradePolicy, TrajectoryGrader
from trajectory_grader.suite import load_suite, select

GOLDEN_SCHEMA = "1"
MANIFEST_FILE = "manifest.json"
CASES_FILE = "cases.jsonl.gz"
PACKAGED_ROOT = Path(__file__).resolve().parent / "data" / "goldens"
DEFAULT_GOLDEN = "repo-agents"

_EPOCH = datetime(2000, 1, 1, tzinfo=UTC)


class GoldenIntegrityError(RuntimeError):
    pass


class GoldenCase(Contract):
    case_id: str
    pack: str
    stratum: str
    tags: tuple[str, ...]
    exchanges: tuple[RecordedExchange, ...]
    trajectory: Trajectory
    verdict: Verdict
    codes: tuple[str, ...] = ()
    """Codes of the MAJOR/CRITICAL findings the approved run received."""
    digest: str
    """Behaviour digest of the trajectory (see :func:`behavior_digest`)."""


class GoldenManifest(Contract):
    name: str
    schema_version: str = GOLDEN_SCHEMA
    driver: str
    model: str
    suite: str
    suite_version: str
    suite_fingerprint: str
    split: Split | None = None
    pack: str | None = None
    grader: str
    agent_versions: dict[str, str]
    prompt_versions: dict[str, str]
    n_cases: int
    counts: dict[str, int] = Field(default_factory=dict)
    """Cases per pack."""
    approved_pass: int
    """Cases the approved run passed (default grading policy)."""
    content_sha256: str
    fingerprint: str
    created_at: datetime
    git_sha: str | None = None


class GoldenStore(Contract):
    manifest: GoldenManifest
    cases: tuple[GoldenCase, ...]

    def by_id(self) -> dict[str, GoldenCase]:
        return {c.case_id: c for c in self.cases}


# ── normalisation ─────────────────────────────────────────────────────────


def normalize_trajectory(trajectory: Trajectory, *, trajectory_id: str) -> Trajectory:
    """Strip wall-clock timing so the trajectory records behaviour only."""
    steps = tuple(
        s.model_copy(
            update={"timestamp": _EPOCH + timedelta(milliseconds=s.index), "latency_ms": None}
        )
        for s in trajectory.steps
    )
    return trajectory.model_copy(
        update={
            "trajectory_id": trajectory_id,
            "steps": steps,
            "started_at": _EPOCH,
            "finished_at": _EPOCH + timedelta(milliseconds=len(steps)),
        }
    )


def behavior_digest(trajectory: Trajectory) -> str:
    """Hash of what the agent *did*: steps (minus timing and token usage), output, state.

    The agent identity is excluded so a PR that changes source but not
    behaviour (a refactor) yields the same digest.
    """
    steps = []
    for s in trajectory.steps:
        dumped = s.model_dump(mode="json", exclude={"timestamp", "latency_ms"})
        if isinstance(s, MessageStep):
            dumped.pop("usage", None)
        steps.append(dumped)
    return stable_hash(
        {
            "steps": steps,
            "final_output": trajectory.final_output,
            "final_state": trajectory.final_state,
            "aborted": trajectory.aborted,
            "abort_reason": trajectory.abort_reason,
        },
        length=16,
    )


def blocking_codes(findings: Sequence[Any]) -> tuple[str, ...]:
    return tuple(
        sorted({f.code for f in findings if f.severity in (Severity.MAJOR, Severity.CRITICAL)})
    )


# ── capture ───────────────────────────────────────────────────────────────


class _Recorder:
    """Client factory that wraps every client it builds in a :class:`RecordingClient`."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.client: RecordingClient | None = None

    def __call__(self) -> RecordingClient:
        self.client = RecordingClient(self._inner())
        return self.client


async def capture(
    driver: str,
    *,
    name: str = DEFAULT_GOLDEN,
    suite: str = "trajectory-suite",
    suite_version: str = "1.0.0",
    split: Split | None = None,
    pack: str | None = None,
    concurrency: int = 8,
    timeout_s: float = 300.0,
) -> GoldenStore:
    """Run ``driver`` over the suite and record every case as a golden."""
    spec = DriverSpec(driver)
    if spec.fault is not None:
        raise ValueError(
            f"{driver!r} is a fault-injecting policy; goldens must come from an approved driver"
        )
    dataset, suite_manifest = load_suite(suite, suite_version)
    cases = select(dataset, split=split, pack=pack)
    if not cases:
        raise ValueError("no suite cases match the capture selection")
    factories = spec.client_factories()
    grader = TrajectoryGrader(GradePolicy())
    ctx = RunContext(run_id="golden", seed=0, timeout_s=timeout_s)
    semaphore = asyncio.Semaphore(concurrency)
    versions: dict[str, str] = {}
    prompts: dict[str, str] = {}

    async def one(case: EvalCase) -> GoldenCase:
        pack_name = case.strata.category
        recorder = _Recorder(factories[pack_name])
        agent = build_agent(pack_name, recorder, model=spec.model, label=spec.model)
        versions[pack_name] = agent.identity.version
        prompts[pack_name] = agent.identity.prompt_version or ""
        async with semaphore:
            raw = await asyncio.wait_for(agent.run(case, ctx), timeout=timeout_s)
        if recorder.client is None:
            raise RuntimeError(f"{case.id}: the agent never created a model client")
        trajectory = normalize_trajectory(raw, trajectory_id=f"golden:{case.id}")
        grade = grader.grade_trajectory(case, trajectory)
        return GoldenCase(
            case_id=case.id,
            pack=pack_name,
            stratum=case.strata.key,
            tags=case.strata.tags,
            exchanges=tuple(recorder.client.exchanges),
            trajectory=trajectory,
            verdict=grade.verdict,
            codes=blocking_codes(grade.findings),
            digest=behavior_digest(trajectory),
        )

    golden_cases = sorted(await asyncio.gather(*(one(c) for c in cases)), key=lambda g: g.case_id)
    body = serialize_cases(golden_cases)
    manifest = GoldenManifest(
        name=name,
        driver=driver,
        model=spec.model,
        suite=suite,
        suite_version=suite_version,
        suite_fingerprint=suite_manifest.fingerprint,
        split=split,
        pack=pack,
        grader=GRADER_ID,
        agent_versions=dict(sorted(versions.items())),
        prompt_versions=dict(sorted(prompts.items())),
        n_cases=len(golden_cases),
        counts=dict(sorted(Counter(c.pack for c in golden_cases).items())),
        approved_pass=sum(c.verdict is Verdict.PASS for c in golden_cases),
        content_sha256=hashlib.sha256(body).hexdigest(),
        fingerprint=content_fingerprint(golden_cases),
        created_at=datetime.now(UTC).replace(microsecond=0),
        git_sha=detect_git_sha(),
    )
    return GoldenStore(manifest=manifest, cases=tuple(golden_cases))


# ── serialisation ─────────────────────────────────────────────────────────


def serialize_cases(cases: Sequence[GoldenCase]) -> bytes:
    return "".join(canonical_json(c.model_dump(mode="json")) + "\n" for c in cases).encode()


def content_fingerprint(cases: Sequence[GoldenCase]) -> str:
    """Content address of a golden store: depends on behaviour, not on capture time."""
    return stable_hash(
        [
            {
                "case_id": c.case_id,
                "digest": c.digest,
                "exchanges": stable_hash(c.model_dump(mode="json")["exchanges"]),
                "verdict": c.verdict,
            }
            for c in cases
        ],
        length=16,
    )


def golden_dir(name: str = DEFAULT_GOLDEN, root: Path | None = None) -> Path:
    return (root or PACKAGED_ROOT) / name


def write_golden(store: GoldenStore, directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    body = serialize_cases(store.cases)
    # mtime=0 and no filename: identical input gives identical bytes.
    (directory / CASES_FILE).write_bytes(gzip.compress(body, compresslevel=9, mtime=0))
    (directory / MANIFEST_FILE).write_text(
        store.manifest.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
    return directory


def read_manifest(directory: Path) -> GoldenManifest:
    path = directory / MANIFEST_FILE
    if not path.is_file():
        raise FileNotFoundError(f"no golden store at {directory}")
    return GoldenManifest.model_validate_json(path.read_bytes())


def load_golden(directory: Path | None = None) -> GoldenStore:
    """Load and verify a golden store (content SHA-256 and fingerprint)."""
    directory = directory or golden_dir()
    manifest = read_manifest(directory)
    if manifest.schema_version != GOLDEN_SCHEMA:
        raise GoldenIntegrityError(
            f"golden schema {manifest.schema_version} is not supported (expected {GOLDEN_SCHEMA})"
        )
    path = directory / CASES_FILE
    if not path.is_file():
        raise FileNotFoundError(f"{path} is missing")
    body = gzip.decompress(path.read_bytes())
    digest = hashlib.sha256(body).hexdigest()
    if digest != manifest.content_sha256:
        raise GoldenIntegrityError(f"{path}: SHA-256 {digest} does not match the manifest")
    cases = tuple(
        GoldenCase.model_validate_json(line) for line in body.decode("utf-8").splitlines() if line
    )
    if content_fingerprint(cases) != manifest.fingerprint:
        raise GoldenIntegrityError("golden content fingerprint does not match the manifest")
    if len(cases) != manifest.n_cases:
        raise GoldenIntegrityError(f"{len(cases)} cases on disk, manifest says {manifest.n_cases}")
    return GoldenStore(manifest=manifest, cases=cases)


def golden_dataset(store: GoldenStore) -> tuple[Dataset, dict[str, EvalCase]]:
    """The suite the goldens were captured against, verified by fingerprint."""
    m = store.manifest
    dataset, suite_manifest = load_suite(m.suite, m.suite_version)
    if suite_manifest.fingerprint != m.suite_fingerprint:
        raise GoldenIntegrityError(
            f"goldens were captured against {m.suite}@{m.suite_version} fingerprint "
            f"{m.suite_fingerprint}, but the suite on disk is {suite_manifest.fingerprint}; "
            "re-capture the goldens"
        )
    by_id = {c.id: c for c in dataset.cases}
    missing = [c.case_id for c in store.cases if c.case_id not in by_id]
    if missing:
        raise GoldenIntegrityError(
            f"{len(missing)} golden case(s) are not in the suite: {missing[:3]}"
        )
    return dataset, by_id


class GoldenCheck(Contract):
    ok: bool
    fingerprint_expected: str
    fingerprint_actual: str
    content_identical: bool
    changed_cases: list[str]


async def check_capture(directory: Path | None = None) -> GoldenCheck:
    """Re-capture with the store's own driver and selection; compare content byte for byte."""
    store = load_golden(directory)
    m = store.manifest
    fresh = await capture(
        m.driver,
        name=m.name,
        suite=m.suite,
        suite_version=m.suite_version,
        split=m.split,
        pack=m.pack,
    )
    old = {c.case_id: c for c in store.cases}
    changed = sorted(
        c.case_id
        for c in fresh.cases
        if c.case_id not in old or serialize_cases([c]) != serialize_cases([old[c.case_id]])
    )
    changed += sorted(set(old) - {c.case_id for c in fresh.cases})
    identical = serialize_cases(fresh.cases) == serialize_cases(store.cases)
    return GoldenCheck(
        ok=identical,
        fingerprint_expected=m.fingerprint,
        fingerprint_actual=fresh.manifest.fingerprint,
        content_identical=identical,
        changed_cases=changed,
    )
