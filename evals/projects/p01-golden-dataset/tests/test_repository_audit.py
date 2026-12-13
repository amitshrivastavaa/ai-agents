"""Loading with integrity verification, and the audit gate."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from evalkit.schemas import Dataset, Split
from golden_dataset.audit import audit
from golden_dataset.builder import BuildResult, write
from golden_dataset.repository import (
    DatasetNotFoundError,
    DatasetRef,
    DatasetRepository,
    IntegrityError,
    load_dir,
)


def _write(small_build: BuildResult, root: Path, version: str = "1.0.0") -> Path:
    return write(small_build, root / "datasets" / small_build.manifest.name / version)


def test_repository_lists_and_shadows(small_build: BuildResult, tmp_path: Path) -> None:
    _write(small_build, tmp_path)
    repo = DatasetRepository(tmp_path)
    refs = repo.list()
    names = {(r.name, r.version, r.packaged) for r in refs}
    assert ("unit-golden", "1.0.0", False) in names
    assert ("procurement-golden", "1.0.0", True) in names
    loaded = repo.load("unit-golden")
    assert loaded.dataset.fingerprint == small_build.manifest.fingerprint
    assert loaded.signature_verified is None
    with pytest.raises(DatasetNotFoundError):
        repo.load("unit-golden", "9.9.9")
    with pytest.raises(DatasetNotFoundError):
        DatasetRepository(tmp_path, include_packaged=False).load("procurement-golden")


def test_latest_version_wins(small_build: BuildResult, tmp_path: Path) -> None:
    for v in ("1.2.0", "1.10.0", "1.9.0"):
        _write(small_build, tmp_path, v)
    assert DatasetRepository(tmp_path).resolve("unit-golden").version == "1.10.0"


def test_tampered_bytes_are_rejected(small_build: BuildResult, tmp_path: Path) -> None:
    out = _write(small_build, tmp_path)
    cases = out / "cases.jsonl"
    cases.write_bytes(cases.read_bytes().replace(b'"input":"', b'"input":"X', 1))
    with pytest.raises(IntegrityError, match="sha256"):
        DatasetRepository(tmp_path).load("unit-golden")


def test_consistent_tampering_is_caught_by_fingerprint(
    small_build: BuildResult, tmp_path: Path
) -> None:
    """Editing a case *and* updating the file hash still fails the content fingerprint."""
    import hashlib

    out = _write(small_build, tmp_path)
    cases = out / "cases.jsonl"
    raw = cases.read_bytes().replace(b'"input":"', b'"input":"X', 1)
    cases.write_bytes(raw)
    manifest = json.loads((out / "manifest.json").read_text())
    manifest["cases_sha256"] = hashlib.sha256(raw).hexdigest()
    (out / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(IntegrityError, match="fingerprint"):
        DatasetRepository(tmp_path).load("unit-golden")


def test_signature_verification(small_build: BuildResult, tmp_path: Path) -> None:
    key = b"0123456789abcdef0123"
    signed = BuildResult(dataset=small_build.dataset, manifest=small_build.manifest.sign(key))
    out = write(signed, tmp_path / "datasets" / "unit-golden" / "1.0.0")
    assert DatasetRepository(tmp_path, signing_key=key).load("unit-golden").signature_verified
    with pytest.raises(IntegrityError, match="signature"):
        DatasetRepository(tmp_path, signing_key=b"wrong-key-wrong-key").load("unit-golden")
    # A manifest edit breaks the signature even when the cases are untouched.
    manifest = json.loads((out / "manifest.json").read_text())
    manifest["description"] = "edited"
    (out / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(IntegrityError, match="signature"):
        load_dir(DatasetRef("unit-golden", "1.0.0", out, False), signing_key=key)


def test_audit_passes_on_clean_build(small_build: BuildResult) -> None:
    report = audit(small_build.dataset, small_build.manifest)
    assert report.passed, [c for c in report.checks if not c.passed]
    assert {c.name for c in report.checks} == {
        "content_addressed_ids",
        "residual_pii",
        "strata_balance",
        "holdout_size",
        "split_leakage",
        "canary",
        "provenance",
        "oracle_passes",
        "oracle_discriminates",
        "manifest_counts",
    }


def _failing(report_checks: list, name: str) -> list[str]:  # type: ignore[type-arg]
    check = next(c for c in report_checks if c.name == name)
    assert not check.passed
    return check.failures


def test_audit_catches_problems(small_build: BuildResult) -> None:
    cases = list(small_build.dataset.cases)
    pii = cases[0].model_copy(update={"input": cases[0].input + " call 415-555-0142"})
    no_canary = cases[1].model_copy(
        update={"context": {k: v for k, v in cases[1].context.items() if k != "_canary"}}
    )
    wrong_oracle = cases[2].model_copy(
        update={
            "expected": cases[2].expected.model_copy(
                update={"acceptable": ["definitely not right"]}
            )
        }
    )
    leak = cases[3].model_copy(
        update={
            "id": cases[3].id + "x",
            "split": (Split.HOLDOUT if cases[3].split is not Split.HOLDOUT else Split.DEV),
        }
    )
    unscrubbed = cases[4].model_copy(
        update={"provenance": cases[4].provenance.model_copy(update={"pii_scrubbed": False})}
    )
    tampered = Dataset(
        name="unit-golden",
        version="1.0.0",
        cases=[pii, no_canary, wrong_oracle, cases[3], leak, unscrubbed, *cases[5:]],
    )
    report = audit(tampered, small_build.manifest)
    assert not report.passed
    assert cases[0].id in _failing(report.checks, "residual_pii")
    assert cases[1].id in _failing(report.checks, "canary")
    assert cases[2].id in _failing(report.checks, "oracle_passes")
    assert leak.id in _failing(report.checks, "split_leakage")
    assert cases[4].id in _failing(report.checks, "provenance")
    assert pii.id in _failing(report.checks, "content_addressed_ids")
    assert _failing(report.checks, "manifest_counts")


def test_audit_reports_thin_strata(small_build: BuildResult) -> None:
    cfg = small_build.manifest.config
    ds = Dataset(
        name="unit-golden",
        version="1.0.0",
        cases=[c for c in small_build.dataset.cases if c.strata.category != "ndc"],
    )
    report = audit(ds, small_build.manifest.model_copy(update={"config": cfg}))
    assert any("ndc/" in f for f in _failing(report.checks, "strata_balance"))


def test_packaged_release_passes_audit(release) -> None:  # type: ignore[no-untyped-def]
    assert audit(release.dataset, release.manifest).passed


def test_copy_of_release_loads(tmp_path: Path, release) -> None:  # type: ignore[no-untyped-def]
    dest = tmp_path / "datasets" / "procurement-golden" / "1.0.0"
    shutil.copytree(release.ref.path, dest)
    local = DatasetRepository(tmp_path).load("procurement-golden")
    assert not local.ref.packaged
    assert local.manifest.fingerprint == release.manifest.fingerprint
