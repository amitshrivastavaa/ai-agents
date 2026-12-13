"""Build a golden dataset from a :class:`BuildConfig`.

Pipeline (every stage is deterministic in the config):

1. **Allocate** the target size across strata (category × difficulty).
2. **Generate** an oversampled candidate pool per stratum. Candidate *i* of a
   stratum draws from its own RNG stream, so pools are stable under changes
   to other strata.
3. **Scrub PII** from every candidate, verifying that scrubbing removed no
   evidence the oracle depends on and that the oracle itself holds no PII.
4. **Decontaminate**: drop exact and near duplicates, and candidates whose
   distinguishing n-grams overlap the reference corpora.
5. **Sample** each stratum's allocation in keyed-hash order, then **assign
   splits** stratum by stratum so every split mirrors the strata mix.
6. **Stamp** provenance and the canary, compute the fingerprint and write
   ``cases.jsonl`` + ``manifest.json``.
"""

from __future__ import annotations

import hashlib
import json
import math
import secrets
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from evalkit.hashing import canonical_json, rng, stable_hash
from evalkit.logging import get_logger
from evalkit.schemas import (
    Dataset,
    Difficulty,
    EvalCase,
    Expected,
    Provenance,
    Split,
    Strata,
)
from golden_dataset.config import BuildConfig
from golden_dataset.contamination import (
    NGramIndex,
    canary_for,
    deduplicate,
    reference_overlap,
    shared_ngrams,
)
from golden_dataset.generators import GENERATOR_VERSION, GENERATORS
from golden_dataset.manifest import (
    ContaminationReport,
    Counts,
    DatasetManifest,
    DuplicateGroup,
    PIIReport,
    ReferenceHit,
    ReferenceSource,
)
from golden_dataset.pii import Scrubber, scan
from golden_dataset.sampling import allocate, assign_splits, stratified_sample

LOG = get_logger("golden_dataset.builder")
CASES_FILE = "cases.jsonl"
MANIFEST_FILE = "manifest.json"


class BuildError(RuntimeError):
    """The config cannot be satisfied (e.g. too few unique candidates in a stratum)."""


@dataclass
class Candidate:
    cid: str
    category: str
    difficulty: Difficulty
    input: str
    expected: Expected
    context: dict[str, Any]
    tags: tuple[str, ...]
    pii_counts: Counter[str] = field(default_factory=Counter)

    @property
    def stratum(self) -> str:
        return f"{self.category}/{self.difficulty.value}"

    @property
    def content_key(self) -> str:
        return stable_hash({"input": self.input, "expected": self.expected})


@dataclass(frozen=True)
class BuildResult:
    dataset: Dataset
    manifest: DatasetManifest


# ── stages ────────────────────────────────────────────────────────────────


def _string_leaves(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _string_leaves(v)
    elif isinstance(value, list | tuple):
        for v in value:
            yield from _string_leaves(v)


def generate_pool(config: BuildConfig, allocation: dict[str, int]) -> list[Candidate]:
    pool: list[Candidate] = []
    for category in config.categories:
        gen = GENERATORS[category]
        for difficulty in config.difficulties:
            key = f"{category}/{difficulty.value}"
            n = math.ceil(allocation[key] * config.oversample)
            width = len(str(n))
            for i in range(n):
                g = gen.generate(
                    difficulty, rng(config.seed, "generate", category, difficulty.value, i)
                )
                pool.append(
                    Candidate(
                        cid=f"cand:{category}:{difficulty.value}:{i:0{width}d}",
                        category=category,
                        difficulty=difficulty,
                        input=g.input,
                        expected=g.expected,
                        context=dict(g.context),
                        tags=g.tags,
                    )
                )
    return pool


def scrub_candidate(c: Candidate, scrubber: Scrubber) -> str | None:
    """Scrub one candidate in place; return a rejection reason, or None when clean.

    Rejects candidates whose oracle contains PII (the answer itself would
    need scrubbing) and candidates where scrubbing removed evidence the
    oracle depends on (an answer string present in the input before, gone after).
    """
    original = c.input
    expected_json = c.expected.model_dump(mode="json")
    res = scrubber.scrub({"input": c.input, "context": c.context, "expected": expected_json})
    if res.value["expected"] != expected_json:
        return "oracle contains PII"
    scrubbed_input: str = res.value["input"]
    for leaf in _string_leaves(c.expected.answer):
        if len(leaf) >= 3 and leaf in original and leaf not in scrubbed_input:
            return f"scrubbing removed answer evidence {leaf!r}"
    c.input = scrubbed_input
    c.context = res.value["context"]
    c.pii_counts = Counter({t.value: n for t, n in res.counts.items()})
    return None


def new_scrubber() -> Scrubber:
    """A scrubber with an ephemeral key.

    Placeholder *numbering* is key-independent and keyed digests are never
    persisted, so builds stay byte-identical while no artefact can be used
    to reverse a placeholder.
    """
    return Scrubber(secrets.token_bytes(32))


def scrub_pool(pool: list[Candidate]) -> None:
    """Scrub generated candidates; any rejection is a generator bug and fails the build."""
    scrubber = new_scrubber()
    for c in pool:
        reason = scrub_candidate(c, scrubber)
        if reason is not None:
            raise BuildError(f"{c.cid}: {reason}")


def resolve_references(config: BuildConfig, repo_root: Path) -> list[Path]:
    paths: set[Path] = set()
    for pattern in config.reference_globs:
        matches = [p for p in repo_root.glob(pattern) if p.is_file()]
        if not matches:
            raise BuildError(f"reference glob {pattern!r} matched no files under {repo_root}")
        paths.update(matches)
    return sorted(paths)


def decontaminate(
    pool: list[Candidate], config: BuildConfig, repo_root: Path
) -> tuple[list[Candidate], ContaminationReport]:
    by_id = {c.cid: c for c in pool}
    dedup = deduplicate(
        {c.cid: c.input for c in pool},
        {c.cid: c.content_key for c in pool},
        threshold=config.near_dup_threshold,
        answer_keys={c.cid: stable_hash(c.expected.answer) for c in pool},
        same_answer_threshold=config.same_answer_dup_threshold,
        max_df=config.near_dup_max_df,
        k=config.shingle_size,
        seed=config.seed,
    )
    survivors = {cid: by_id[cid] for cid in dedup.kept}

    index = NGramIndex(config.reference_ngram)
    sources: list[ReferenceSource] = []
    for path in resolve_references(config, repo_root):
        data = path.read_bytes()
        index.add(data.decode("utf-8", errors="replace"), str(path.relative_to(repo_root)))
        sources.append(
            ReferenceSource(
                path=path.relative_to(repo_root).as_posix(), sha256=hashlib.sha256(data).hexdigest()
            )
        )
    docs = {cid: c.input for cid, c in survivors.items()}
    shared = shared_ngrams(docs, config.reference_ngram)
    hits = reference_overlap(
        docs, index, min_ngrams=config.max_reference_overlap + 1, ignore=shared
    )
    for h in hits:
        survivors.pop(h.case_id)

    report = ContaminationReport(
        candidates=len(pool),
        exact_duplicates=[
            DuplicateGroup(
                kept=g.representative,
                dropped=[m for m in g.members if m != g.representative],
                similarity=1.0,
            )
            for g in dedup.exact_clusters
        ],
        near_duplicates=[
            DuplicateGroup(
                kept=g.representative,
                dropped=[m for m in g.members if m != g.representative],
                similarity=round(g.max_similarity, 4),
            )
            for g in dedup.near_clusters
        ],
        references=sources,
        reference_ngrams=len(index),
        reference_hits=[
            ReferenceHit(
                candidate=h.case_id,
                stratum=by_id[h.case_id].stratum,
                overlapping_ngrams=h.overlapping_ngrams,
                total_ngrams=h.total_ngrams,
            )
            for h in hits
        ],
        canary=canary_for(config.name),
    )
    return sorted(survivors.values(), key=lambda c: c.cid), report


def case_id_for(
    category: str, difficulty: Difficulty, input_: str, context: dict[str, Any], expected: Expected
) -> str:
    """Content-addressed case id: ``<category>.<difficulty>.<10-hex digest>``.

    Editing a case's content changes its id, so a case can never silently
    change meaning while keeping its identity (and its baseline history).
    """
    digest = stable_hash({"input": input_, "context": context, "expected": expected}, length=10)
    return f"{category}.{difficulty.value}.{digest}"


def to_case(c: Candidate, split: Split, config: BuildConfig, canary: str) -> EvalCase:
    context = {**c.context, "_canary": canary}
    return EvalCase(
        id=case_id_for(c.category, c.difficulty, c.input, context, c.expected),
        input=c.input,
        context=context,
        expected=c.expected,
        strata=Strata(category=c.category, difficulty=c.difficulty, tags=c.tags),
        split=split,
        provenance=Provenance(
            source=f"synthetic:golden_dataset@{GENERATOR_VERSION}",
            author="golden_dataset.builder",
            created_at=config.build_date,
            pii_scrubbed=True,
            contamination_checked=True,
            notes=f"seed={config.seed}",
        ),
    )


def count_cases(cases: list[EvalCase]) -> Counts:
    by_split_stratum: dict[str, Counter[str]] = defaultdict(Counter)
    for c in cases:
        by_split_stratum[c.split.value][c.strata.key] += 1
    return Counts(
        total=len(cases),
        by_stratum=dict(sorted(Counter(c.strata.key for c in cases).items())),
        by_split=dict(sorted(Counter(c.split.value for c in cases).items())),
        by_answer_type=dict(sorted(Counter(c.expected.answer_type.value for c in cases).items())),
        by_split_stratum={s: dict(sorted(v.items())) for s, v in sorted(by_split_stratum.items())},
    )


# ── entry point ───────────────────────────────────────────────────────────


def build(config: BuildConfig, *, repo_root: Path, signing_key: bytes | None = None) -> BuildResult:
    keys = config.strata_keys
    allocation = allocate(
        dict.fromkeys(keys, config.size),
        config.size,
        method=config.allocation,
        min_per_stratum=config.min_per_stratum,
        pilot_pass_rates=config.pilot_pass_rates,
    )
    LOG.info("allocated", allocation=allocation)

    pool = generate_pool(config, allocation)
    scrub_pool(pool)
    clean, contamination = decontaminate(pool, config, repo_root)
    available = Counter(c.stratum for c in clean)
    short = {k: (available[k], allocation[k]) for k in keys if available[k] < allocation[k]}
    if short:
        raise BuildError(f"not enough clean candidates (have, need): {short}; raise `oversample`")

    salt = f"{config.name}:{config.seed}"
    chosen = stratified_sample(clean, lambda c: c.stratum, lambda c: c.cid, allocation, salt=salt)
    splits = assign_splits(
        chosen,
        lambda c: c.stratum,
        lambda c: c.cid,
        {s.value: f for s, f in config.splits.items()},
        salt=salt,
    )
    cases = sorted(
        (
            to_case(c, Split(split), config, contamination.canary)
            for split, members in splits.items()
            for c in members
        ),
        key=lambda c: c.id,
    )
    n_holdout = sum(1 for c in cases if c.split is Split.HOLDOUT)
    if n_holdout < config.min_holdout:
        raise BuildError(f"holdout has {n_holdout} cases, below min_holdout={config.min_holdout}")

    dataset = Dataset(
        name=config.name,
        version=config.version,
        description=config.description,
        cases=cases,
        created_at=config.build_date,
    )

    detected: Counter[str] = Counter()
    for c in chosen:
        detected.update(c.pii_counts)
    residual = scan([c.model_dump(mode="json") for c in cases])
    pii = PIIReport(
        detected=dict(sorted(detected.items())),
        cases_with_pii=sum(1 for c in chosen if c.pii_counts),
        residual={t.value: n for t, n in sorted(residual.items())},
    )
    if pii.residual:
        raise BuildError(f"residual PII after scrubbing: {pii.residual}")

    cases_bytes = serialize_cases(cases)
    manifest = DatasetManifest(
        name=config.name,
        version=config.version,
        description=config.description,
        created_at=config.build_date,
        generator_version=GENERATOR_VERSION,
        config=config,
        config_hash=stable_hash(config),
        fingerprint=dataset.fingerprint,
        cases_sha256=hashlib.sha256(cases_bytes).hexdigest(),
        counts=count_cases(cases),
        allocation=allocation,
        pii=pii,
        contamination=contamination,
    )
    if signing_key:
        manifest = manifest.sign(signing_key)
    LOG.info(
        "built",
        name=config.name,
        version=config.version,
        cases=len(cases),
        fingerprint=dataset.fingerprint,
        dropped=contamination.dropped,
    )
    return BuildResult(dataset=dataset, manifest=manifest)


def serialize_cases(cases: Iterable[EvalCase]) -> bytes:
    """One canonical-JSON case per line — stable bytes for hashing and diffs."""
    return b"".join(canonical_json(c.model_dump(mode="json")).encode() + b"\n" for c in cases)


def serialize_manifest(manifest: DatasetManifest) -> bytes:
    return (
        json.dumps(manifest.model_dump(mode="json"), indent=2, sort_keys=True, ensure_ascii=False)
        + "\n"
    ).encode()


def write(result: BuildResult, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / CASES_FILE).write_bytes(serialize_cases(result.dataset.cases))
    (out_dir / MANIFEST_FILE).write_bytes(serialize_manifest(result.manifest))
    return out_dir
