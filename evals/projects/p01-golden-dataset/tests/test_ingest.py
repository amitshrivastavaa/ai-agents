"""Ingesting external cases: per-record gates and lineage."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from golden_dataset.audit import audit
from golden_dataset.builder import BuildResult, write
from golden_dataset.ingest import ingest, parse_jsonl
from golden_dataset.repository import DatasetRepository, LoadedDataset


def _loaded(small_build: BuildResult, tmp_path: Path) -> LoadedDataset:
    write(small_build, tmp_path / "datasets" / "unit-golden" / "1.0.0")
    return DatasetRepository(tmp_path, include_packaged=False).load("unit-golden")


GOOD = {
    "input": "A patient weighs 64 kg. Gentamicin is ordered at 5 mg/kg once daily. "
    "How many mg per dose? Answer with a number.",
    "expected": {"answer_type": "numeric", "answer": 320, "tolerance": 0.05},
    "category": "dosage",
    "difficulty": "easy",
    "source": "sme:pharmacist",
    "author": "pharmacy-team",
}
WITH_PII = {
    "input": "Contact: Jane Roe, jane.roe@example.com, (212) 555-0147 re PO-77812. "
    "What is the PO number?",
    "expected": {"answer_type": "exact", "answer": "PO-77812"},
    "category": "po_extraction",
    "difficulty": "easy",
    "split": "holdout",
}


def _jsonl(*rows: object) -> bytes:
    return b"\n".join((json.dumps(r) if not isinstance(r, str) else r).encode() for r in rows)


def test_ingest_accepts_rejects_and_records_lineage(
    small_build: BuildResult, tmp_path: Path, refs_root: Path
) -> None:
    base = _loaded(small_build, tmp_path)
    existing = small_build.dataset.cases[0]
    dup = {
        "input": existing.input,
        "expected": existing.expected.model_dump(mode="json"),
        "category": existing.strata.category,
        "difficulty": existing.strata.difficulty.value,
    }
    raw = _jsonl(
        GOOD,
        WITH_PII,
        {
            **GOOD,
            "input": "Buyer email? bob@example.com",
            "expected": {"answer_type": "exact", "answer": "bob@example.com"},
        },  # PII in oracle
        {**GOOD, "expected": {"answer_type": "numeric", "answer": 1}},  # no tolerance
        {**GOOD, "category": "weather"},  # unknown stratum
        "not json",
        dup,
        GOOD,  # exact duplicate of line 1
    )
    res = ingest(base, raw, version="1.1.0", source_name="sme.jsonl", repo_root=refs_root)
    reasons = {r.line: r.reason for r in res.rejections}
    assert set(reasons) == {3, 4, 5, 6, 7, 8}
    assert reasons[3] == "oracle contains PII"
    assert "tolerance" in reasons[4]
    assert "unknown stratum" in reasons[5]
    assert "invalid record" in reasons[6]
    assert reasons[7].startswith(f"duplicate of {existing.id}")
    assert reasons[8].startswith("duplicate of line 1")

    ds, m = res.result.dataset, res.result.manifest
    assert len(res.accepted) == 2
    assert len(ds.cases) == len(small_build.dataset.cases) + 2
    added = {c.id: c for c in ds.cases if c.id in res.accepted}
    pii_case = next(c for c in added.values() if "PO-77812" in c.input)
    assert "jane.roe" not in pii_case.input
    assert "[EMAIL_1]" in pii_case.input
    assert pii_case.split.value == "holdout"
    assert all(c.provenance.pii_scrubbed and c.context["_canary"] for c in added.values())
    assert m.version == "1.1.0"
    assert m.lineage[-1].added == 2
    assert m.lineage[-1].rejected == 6
    assert m.lineage[-1].parent_fingerprint == small_build.manifest.fingerprint
    assert m.fingerprint == ds.fingerprint != small_build.manifest.fingerprint
    report = audit(ds, m)
    assert report.passed, [c for c in report.checks if not c.passed]
    # Round-trips through disk with integrity checks.
    write(res.result, tmp_path / "datasets" / "unit-golden" / "1.1.0")
    assert (
        DatasetRepository(tmp_path, include_packaged=False).load("unit-golden").manifest.version
        == "1.1.0"
    )


def test_ingest_rejects_reference_overlap(
    small_build: BuildResult, tmp_path: Path, refs_root: Path
) -> None:
    base = _loaded(small_build, tmp_path)
    copied = {
        **GOOD,
        "input": (refs_root / "refs" / "agent.md").read_text() + " Is that right?",
        "expected": {"answer_type": "choice", "answer": "pass"},
        "context": {"choices": ["pass", "warn", "block"]},
        "category": "compliance",
    }
    res = ingest(base, _jsonl(copied), version="1.0.1", source_name="x.jsonl", repo_root=refs_root)
    assert res.accepted == []
    assert "reference corpora" in res.rejections[0].reason


def test_ingest_rejects_ungradeable_oracle(
    small_build: BuildResult, tmp_path: Path, refs_root: Path
) -> None:
    base = _loaded(small_build, tmp_path)
    bad_choice = {
        **GOOD,
        "expected": {"answer_type": "choice", "answer": "maybe"},
        "context": {"choices": ["pass", "warn", "block"]},
        "category": "compliance",
    }
    res = ingest(base, _jsonl(bad_choice), version="1.0.1", source_name="x", repo_root=refs_root)
    assert res.rejections[0].reason == "grader rejects the oracle answer"


def test_ingest_requires_a_newer_version(
    small_build: BuildResult, tmp_path: Path, refs_root: Path
) -> None:
    base = _loaded(small_build, tmp_path)
    with pytest.raises(ValueError, match="greater"):
        ingest(base, _jsonl(GOOD), version="1.0.0", source_name="x", repo_root=refs_root)


def test_parse_jsonl_skips_blank_lines() -> None:
    records, rejections = parse_jsonl(b"\n" + json.dumps(GOOD).encode() + b"\n\n")
    assert [n for n, _ in records] == [2]
    assert rejections == []
