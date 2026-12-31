"""Ingest externally authored cases (SME-written, mined from production) into a new version.

External cases pass the same gates as generated ones, applied per record so
one bad row never blocks the rest:

* schema validation and a known stratum;
* PII scrubbing (rejecting rows whose *answer* contains PII, or where
  scrubbing would destroy answer evidence);
* the oracle self-check (the grader must accept the answer and reject a
  corrupted one);
* exact / near duplicates against the base dataset and the other rows;
* reference-corpus overlap.

The result is a new dataset version whose manifest records the ingest in
its ``lineage``.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import Field, ValidationError

from evalkit.grading import grade_answer
from evalkit.hashing import stable_hash
from evalkit.schemas import (
    Contract,
    Dataset,
    Difficulty,
    EvalCase,
    Expected,
    Provenance,
    Split,
    Strata,
    Verdict,
    utcnow,
)
from evalkit.sut import corrupt_answer
from golden_dataset.builder import (
    BuildResult,
    Candidate,
    case_id_for,
    count_cases,
    new_scrubber,
    resolve_references,
    scrub_candidate,
    serialize_cases,
)
from golden_dataset.contamination import (
    NGramIndex,
    deduplicate,
    reference_overlap,
    shared_ngrams,
)
from golden_dataset.manifest import (
    ContaminationReport,
    DuplicateGroup,
    LineageEntry,
    PIIReport,
    ReferenceHit,
)
from golden_dataset.pii import scan
from golden_dataset.repository import LoadedDataset


class IngestRecord(Contract):
    """One externally authored case, as a line of the ingest JSONL file."""

    input: str = Field(min_length=1)
    expected: Expected
    category: str
    difficulty: Difficulty
    context: dict[str, Any] = Field(default_factory=dict)
    tags: tuple[str, ...] = ()
    split: Split | None = None
    """Leave unset to assign deterministically from the dataset's split fractions."""
    source: str = Field(default="external", min_length=1)
    author: str | None = None
    notes: str | None = None


class Rejection(Contract):
    line: int
    reason: str


@dataclass(frozen=True)
class IngestResult:
    result: BuildResult
    accepted: list[str]
    rejections: list[Rejection]


def _assign_split(fractions: dict[Split, float], key: str, salt: str) -> Split:
    u = int(stable_hash({"salt": salt, "key": key}, length=15), 16) / 16**15
    acc = 0.0
    for split in sorted(fractions, key=lambda s: s.value):
        acc += fractions[split]
        if u < acc:
            return split
    return max(fractions, key=lambda s: fractions[s])


def parse_jsonl(raw: bytes) -> tuple[list[tuple[int, IngestRecord]], list[Rejection]]:
    records: list[tuple[int, IngestRecord]] = []
    rejections: list[Rejection] = []
    for n, line in enumerate(raw.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            records.append((n, IngestRecord.model_validate(json.loads(line))))
        except (json.JSONDecodeError, ValidationError) as exc:
            msg = exc.errors()[0]["msg"] if isinstance(exc, ValidationError) else str(exc)
            rejections.append(Rejection(line=n, reason=f"invalid record: {msg}"))
    return records, rejections


def ingest(
    base: LoadedDataset,
    raw: bytes,
    *,
    version: str,
    source_name: str,
    repo_root: Path,
    signing_key: bytes | None = None,
) -> IngestResult:
    manifest = base.manifest
    config = manifest.config
    if [int(x) for x in version.split(".")] <= [int(x) for x in manifest.version.split(".")]:
        raise ValueError(f"new version {version} must be greater than {manifest.version}")

    records, rejections = parse_jsonl(raw)
    known = set(config.strata_keys)
    scrubber = new_scrubber()
    candidates: dict[str, tuple[int, IngestRecord, Candidate]] = {}
    for n, rec in records:
        stratum = f"{rec.category}/{rec.difficulty.value}"
        if stratum not in known:
            rejections.append(Rejection(line=n, reason=f"unknown stratum {stratum}"))
            continue
        cand = Candidate(
            cid=f"ingest:{n:06d}",
            category=rec.category,
            difficulty=rec.difficulty,
            input=rec.input,
            expected=rec.expected,
            context=dict(rec.context),
            tags=rec.tags,
        )
        reason = scrub_candidate(cand, scrubber)
        if reason is not None:
            rejections.append(Rejection(line=n, reason=reason))
            continue
        probe = EvalCase(
            id="ingest.probe",
            input=cand.input,
            context=cand.context,
            expected=cand.expected,
            strata=Strata(category=cand.category, difficulty=cand.difficulty),
            provenance=Provenance(source=rec.source),
        )
        if grade_answer(probe, cand.expected.answer).verdict is not Verdict.PASS:
            rejections.append(Rejection(line=n, reason="grader rejects the oracle answer"))
            continue
        if grade_answer(probe, corrupt_answer(probe)).verdict is not Verdict.FAIL:
            rejections.append(Rejection(line=n, reason="grader cannot fail this case"))
            continue
        candidates[cand.cid] = (n, rec, cand)

    # Duplicates against the base dataset and among the new rows.
    docs = {c.id: c.input for c in base.dataset.cases}
    keys = {
        c.id: stable_hash({"input": c.input, "expected": c.expected}) for c in base.dataset.cases
    }
    answers = {c.id: stable_hash(c.expected.answer) for c in base.dataset.cases}
    for cid, (_, _, cand) in candidates.items():
        docs[cid], keys[cid] = cand.input, cand.content_key
        answers[cid] = stable_hash(cand.expected.answer)
    dedup = deduplicate(
        docs,
        keys,
        threshold=config.near_dup_threshold,
        answer_keys=answers,
        same_answer_threshold=config.same_answer_dup_threshold,
        max_df=config.near_dup_max_df,
        k=config.shingle_size,
        seed=config.seed,
    )
    dup_groups: list[DuplicateGroup] = []
    for cluster, sim in [(g, 1.0) for g in dedup.exact_clusters] + [
        (g, g.max_similarity) for g in dedup.near_clusters
    ]:
        new = [m for m in cluster.members if m in candidates]
        old = [m for m in cluster.members if m not in candidates]
        if not new:
            continue
        keep = old[0] if old else new[0]
        dropped = [m for m in new if m != keep]
        kept_label = f"line {candidates[keep][0]}" if keep in candidates else keep
        for m in dropped:
            rejections.append(
                Rejection(
                    line=candidates[m][0],
                    reason=f"duplicate of {kept_label} (similarity {sim:.2f})",
                )
            )
            candidates.pop(m)
        if dropped:
            dup_groups.append(DuplicateGroup(kept=keep, dropped=dropped, similarity=round(sim, 4)))

    index = NGramIndex(config.reference_ngram)
    for path in resolve_references(config, repo_root):
        index.add(path.read_text(encoding="utf-8", errors="replace"), str(path))
    all_docs = {
        **{c.id: c.input for c in base.dataset.cases},
        **{cid: c.input for cid, (_, _, c) in candidates.items()},
    }
    shared = shared_ngrams(all_docs, config.reference_ngram)
    hits = reference_overlap(
        {cid: c.input for cid, (_, _, c) in candidates.items()},
        index,
        min_ngrams=config.max_reference_overlap + 1,
        ignore=shared,
    )
    for h in hits:
        n, _, cand = candidates.pop(h.case_id)
        rejections.append(
            Rejection(line=n, reason=f"overlaps reference corpora ({h.overlapping_ngrams} n-grams)")
        )

    canary = manifest.contamination.canary
    salt = f"{manifest.name}:{version}:ingest"
    new_cases: list[EvalCase] = []
    detected: Counter[str] = Counter(manifest.pii.detected)
    for cid, (n, rec, cand) in sorted(candidates.items()):
        context = {**cand.context, "_canary": canary}
        case_id = case_id_for(cand.category, cand.difficulty, cand.input, context, cand.expected)
        new_cases.append(
            EvalCase(
                id=case_id,
                input=cand.input,
                context=context,
                expected=cand.expected,
                strata=Strata(category=cand.category, difficulty=cand.difficulty, tags=cand.tags),
                split=rec.split or _assign_split(dict(config.splits), cid, salt),
                provenance=Provenance(
                    source=rec.source,
                    author=rec.author,
                    created_at=utcnow(),
                    pii_scrubbed=True,
                    contamination_checked=True,
                    notes=rec.notes or f"ingested from {source_name} line {n}",
                ),
            )
        )
        detected.update(cand.pii_counts)

    cases = sorted([*base.dataset.cases, *new_cases], key=lambda c: c.id)
    dataset = Dataset(
        name=manifest.name,
        version=version,
        description=manifest.description,
        cases=cases,
        created_at=utcnow(),
    )
    residual = scan([c.model_dump(mode="json") for c in new_cases])
    if residual:  # pragma: no cover - scrub_candidate guarantees this
        raise RuntimeError(f"residual PII after scrubbing: {dict(residual)}")
    old_cwp = manifest.pii.cases_with_pii
    contamination = ContaminationReport(
        candidates=manifest.contamination.candidates + len(records),
        exact_duplicates=manifest.contamination.exact_duplicates,
        near_duplicates=[*manifest.contamination.near_duplicates, *dup_groups],
        references=manifest.contamination.references,
        reference_ngrams=manifest.contamination.reference_ngrams,
        reference_hits=[
            *manifest.contamination.reference_hits,
            *(
                ReferenceHit(
                    candidate=h.case_id,
                    stratum="ingest",
                    overlapping_ngrams=h.overlapping_ngrams,
                    total_ngrams=h.total_ngrams,
                )
                for h in hits
            ),
        ],
        canary=canary,
        canary_probes=manifest.contamination.canary_probes,
    )
    cases_bytes = serialize_cases(cases)
    new_manifest = manifest.model_copy(
        update={
            "version": version,
            "created_at": dataset.created_at,
            "fingerprint": dataset.fingerprint,
            "cases_sha256": hashlib.sha256(cases_bytes).hexdigest(),
            "counts": count_cases(cases),
            "pii": PIIReport(
                detected=dict(sorted(detected.items())),
                cases_with_pii=old_cwp + sum(1 for _, _, c in candidates.values() if c.pii_counts),
                residual={},
            ),
            "contamination": contamination,
            "lineage": [
                *manifest.lineage,
                LineageEntry(
                    operation="ingest",
                    parent_version=manifest.version,
                    parent_fingerprint=manifest.fingerprint,
                    source=source_name,
                    source_sha256=hashlib.sha256(raw).hexdigest(),
                    added=len(new_cases),
                    rejected=len(rejections),
                    at=dataset.created_at,
                ),
            ],
            "signature": None,
        }
    )
    if signing_key:
        new_manifest = new_manifest.sign(signing_key)
    rejections.sort(key=lambda r: r.line)
    return IngestResult(
        result=BuildResult(dataset=dataset, manifest=new_manifest),
        accepted=[c.id for c in new_cases],
        rejections=rejections,
    )
