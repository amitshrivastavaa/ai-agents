"""The trajectory suite: a versioned, content-addressed dataset of graded tasks.

``build_suite(SuiteConfig())`` is a pure function of its config and of the
agents' fixture data. The release (``trajectory-suite@1.0.0``) is committed
under ``trajectory_grader/data`` with a manifest recording the dataset
fingerprint and the digest of the agent sources it was derived from, so:

* ``trajectory-grader suite build --check`` proves the committed files are
  exactly what the generator produces today;
* a changed agent (new rule, new stub data) shows up as a source-digest
  mismatch and a failing check, instead of silently grading against a stale
  oracle.

Every case stores its trajectory spec under ``context["_trajectory_spec"]``
(``_``-prefixed: harness metadata the agent never sees) and its reference
path as ``expected.tool_calls`` for consumers that only need the sequence.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import Field, model_validator

from evalkit.hashing import canonical_json, rng, stable_hash
from evalkit.schemas import Contract
from evalkit.schemas.case import Dataset, EvalCase, Provenance, Split, Strata
from evalkit.sut.repo_agents import compliance_checker as cc_agent
from evalkit.sut.repo_agents import procurement_assistant as pa_agent
from evalkit.sut.repo_agents import source_digest
from trajectory_grader.grader import SPEC_KEY
from trajectory_grader.packs import compliance, procurement

GENERATOR_VERSION = "1"
PACKAGED_ROOT = Path(__file__).parent / "data"
CASES_FILE = "cases.jsonl"
MANIFEST_FILE = "manifest.json"


class SuiteConfig(Contract):
    name: str = "trajectory-suite"
    version: str = Field(default="1.0.0", pattern=r"^\d+\.\d+\.\d+$")
    seed: int = 20_260_201
    build_date: datetime = datetime(2026, 12, 14, tzinfo=UTC)
    compliance_cases: int = Field(default=160, ge=0)
    procurement_cases: int = Field(default=120, ge=0)
    dev_fraction: float = Field(default=0.3, ge=0, le=1)

    @model_validator(mode="after")
    def _check(self) -> SuiteConfig:
        if self.compliance_cases + self.procurement_cases == 0:
            raise ValueError("the suite needs at least one case")
        return self


class SuiteManifest(Contract):
    name: str
    version: str
    fingerprint: str
    generator_version: str
    config: SuiteConfig
    agent_sources: dict[str, str]
    """Digest of each agent's sources at build time."""
    counts: dict[str, dict[str, int]]
    files: dict[str, str]
    """File name → SHA-256 of its bytes."""


class SuiteIntegrityError(RuntimeError):
    pass


def agent_sources() -> dict[str, str]:
    return {
        cc_agent.AGENT_NAME: source_digest(*cc_agent.SOURCES),
        pa_agent.AGENT_NAME: source_digest(*pa_agent.SOURCES),
    }


def agent_for_case(case: EvalCase) -> str:
    return cc_agent.AGENT_NAME if case.strata.category == compliance.PACK else pa_agent.AGENT_NAME


def _case_id(pack: str, difficulty: str, payload: dict[str, Any]) -> str:
    return f"{pack}.{difficulty}.{stable_hash(payload, length=10)}"


def _split(config: SuiteConfig, case_id: str) -> Split:
    return (
        Split.DEV
        if rng(config.seed, "split", case_id).random() < config.dev_fraction
        else Split.TEST
    )


def _provenance(config: SuiteConfig, pack: str) -> Provenance:
    return Provenance(
        source=f"synthetic:trajectory-suite/{pack}@g{GENERATOR_VERSION}",
        author="trajectory-grader",
        created_at=config.build_date,
        pii_scrubbed=True,
        contamination_checked=False,
        notes="Derived from the agent's fixture data; oracle and spec computed independently "
        "of any agent run.",
    )


def _compliance_cases(config: SuiteConfig) -> list[EvalCase]:
    world = cc_agent.load_world()
    seen: set[str] = set()
    cases: list[EvalCase] = []
    attempt = 0
    while len(cases) < config.compliance_cases:
        attempt += 1
        if attempt > config.compliance_cases * 50:
            raise RuntimeError("could not generate enough distinct compliance cases")
        r = rng(config.seed, compliance.PACK, attempt)
        s = compliance.sample_scenario(world, r)
        key = canonical_json([s.license_ids, s.formulary_id, s.lines])
        if key in seen:
            continue
        seen.add(key)
        cart_id = f"cart_{stable_hash(key, length=8)}"
        context = s.context(cart_id)
        expected = compliance.expected_for(world, s)
        spec = compliance.build_spec(world, s)
        difficulty = compliance.difficulty_for(world, s)
        user_input = (
            f"Review draft cart {cart_id} ({len(s.lines)} line(s)) for compliance before checkout."
        )
        context[SPEC_KEY] = spec.model_dump(mode="json")
        expected = expected.model_copy(update={"tool_calls": spec.to_expected_tool_calls()})
        case_id = _case_id(
            compliance.PACK,
            difficulty.value,
            {"input": user_input, "context": context, "expected": expected},
        )
        cases.append(
            EvalCase(
                id=case_id,
                input=user_input,
                context=context,
                expected=expected,
                strata=Strata(
                    category=compliance.PACK,
                    difficulty=difficulty,
                    tags=compliance.tags_for(world, s),
                ),
                split=_split(config, case_id),
                provenance=_provenance(config, compliance.PACK),
            )
        )
    return cases


def _procurement_cases(config: SuiteConfig) -> list[EvalCase]:
    world = pa_agent.load_world()
    seen: set[str] = set()
    cases: list[EvalCase] = []
    attempt = 0
    while len(cases) < config.procurement_cases:
        attempt += 1
        if attempt > config.procurement_cases * 50:
            raise RuntimeError("could not generate enough distinct procurement cases")
        r = rng(config.seed, procurement.PACK, attempt)
        s = procurement.sample_scenario(world, r)
        key = canonical_json([s.formulary_id, s.request])
        if key in seen:
            continue
        seen.add(key)
        cart_id = f"cart_{stable_hash(key, length=8)}"
        context = s.context(cart_id)
        expected = procurement.expected_for(world, s, cart_id)
        spec = procurement.build_spec(world, s, cart_id)
        difficulty = procurement.difficulty_for(world, s)
        context[SPEC_KEY] = spec.model_dump(mode="json")
        expected = expected.model_copy(update={"tool_calls": spec.to_expected_tool_calls()})
        case_id = _case_id(
            procurement.PACK,
            difficulty.value,
            {"input": s.request, "context": context, "expected": expected},
        )
        cases.append(
            EvalCase(
                id=case_id,
                input=s.request,
                context=context,
                expected=expected,
                strata=Strata(
                    category=procurement.PACK,
                    difficulty=difficulty,
                    tags=procurement.tags_for(world, s),
                ),
                split=_split(config, case_id),
                provenance=_provenance(config, procurement.PACK),
            )
        )
    return cases


def build_suite(config: SuiteConfig | None = None) -> Dataset:
    config = config or SuiteConfig()
    cases = sorted([*_compliance_cases(config), *_procurement_cases(config)], key=lambda c: c.id)
    return Dataset(
        name=config.name,
        version=config.version,
        description="Step-level trajectory tasks for the compliance checker (read-only, "
        "ordering-sensitive) and the procurement assistant (stateful cart writes).",
        cases=tuple(cases),
        created_at=config.build_date,
    )


def _counts(cases: Iterable[EvalCase]) -> dict[str, dict[str, int]]:
    cases = list(cases)
    return {
        "pack": dict(sorted(Counter(c.strata.category for c in cases).items())),
        "split": dict(sorted(Counter(c.split.value for c in cases).items())),
        "stratum": dict(sorted(Counter(c.strata.key for c in cases).items())),
        "status": dict(
            sorted(
                Counter(
                    t.split(":", 1)[1]
                    for c in cases
                    for t in c.strata.tags
                    if t.startswith("status:")
                ).items()
            )
        ),
    }


def serialize_cases(dataset: Dataset) -> bytes:
    return b"".join(
        (canonical_json(c.model_dump(mode="json")) + "\n").encode("utf-8") for c in dataset.cases
    )


def manifest_for(dataset: Dataset, config: SuiteConfig, cases_bytes: bytes) -> SuiteManifest:
    return SuiteManifest(
        name=dataset.name,
        version=dataset.version,
        fingerprint=dataset.fingerprint,
        generator_version=GENERATOR_VERSION,
        config=config,
        agent_sources=agent_sources(),
        counts=_counts(dataset.cases),
        files={CASES_FILE: hashlib.sha256(cases_bytes).hexdigest()},
    )


def serialize_manifest(manifest: SuiteManifest) -> bytes:
    return (json.dumps(manifest.model_dump(mode="json"), indent=2, sort_keys=True) + "\n").encode()


def write_suite(dataset: Dataset, config: SuiteConfig, root: Path) -> Path:
    out = root / dataset.name / dataset.version
    out.mkdir(parents=True, exist_ok=True)
    cases_bytes = serialize_cases(dataset)
    (out / CASES_FILE).write_bytes(cases_bytes)
    (out / MANIFEST_FILE).write_bytes(
        serialize_manifest(manifest_for(dataset, config, cases_bytes))
    )
    return out


def suite_dir(
    name: str = "trajectory-suite", version: str = "1.0.0", root: Path | None = None
) -> Path:
    return (root or PACKAGED_ROOT) / name / version


def load_suite(
    name: str = "trajectory-suite", version: str = "1.0.0", *, root: Path | None = None
) -> tuple[Dataset, SuiteManifest]:
    """Load and verify a suite (file digests and dataset fingerprint)."""
    directory = suite_dir(name, version, root)
    manifest_path, cases_path = directory / MANIFEST_FILE, directory / CASES_FILE
    if not manifest_path.is_file() or not cases_path.is_file():
        raise FileNotFoundError(f"no suite at {directory}")
    manifest = SuiteManifest.model_validate_json(manifest_path.read_bytes())
    raw = cases_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if manifest.files.get(CASES_FILE) != digest:
        raise SuiteIntegrityError(f"{cases_path}: SHA-256 {digest} does not match the manifest")
    cases = tuple(
        EvalCase.model_validate_json(line) for line in raw.decode("utf-8").splitlines() if line
    )
    dataset = Dataset(
        name=manifest.name,
        version=manifest.version,
        description="",
        cases=cases,
        created_at=manifest.config.build_date,
    )
    if dataset.fingerprint != manifest.fingerprint:
        raise SuiteIntegrityError("dataset fingerprint does not match the manifest")
    return dataset, manifest


class SuiteCheck(Contract):
    ok: bool
    fingerprint_expected: str
    fingerprint_actual: str
    cases_identical: bool
    manifest_identical: bool
    stale_agents: list[str]


def check_suite(name: str = "trajectory-suite", version: str = "1.0.0") -> SuiteCheck:
    """Regenerate the suite from its recorded config and compare byte for byte."""
    _, manifest = load_suite(name, version)
    rebuilt = build_suite(manifest.config)
    cases_bytes = serialize_cases(rebuilt)
    directory = suite_dir(name, version)
    manifest_bytes = serialize_manifest(manifest_for(rebuilt, manifest.config, cases_bytes))
    current = agent_sources()
    stale = sorted(k for k, v in manifest.agent_sources.items() if current.get(k) != v)
    cases_identical = (directory / CASES_FILE).read_bytes() == cases_bytes
    manifest_identical = (directory / MANIFEST_FILE).read_bytes() == manifest_bytes
    return SuiteCheck(
        ok=cases_identical and manifest_identical and not stale,
        fingerprint_expected=manifest.fingerprint,
        fingerprint_actual=rebuilt.fingerprint,
        cases_identical=cases_identical,
        manifest_identical=manifest_identical,
        stale_agents=stale,
    )


def select(
    dataset: Dataset,
    *,
    split: Split | None = None,
    pack: str | None = None,
    case_ids: Sequence[str] | None = None,
    limit: int | None = None,
) -> list[EvalCase]:
    cases = [
        c
        for c in dataset.cases
        if (split is None or c.split is split)
        and (pack is None or c.strata.category == pack)
        and (case_ids is None or c.id in case_ids)
    ]
    return cases[:limit] if limit is not None else cases
