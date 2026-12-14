"""The golden store: integrity, determinism and capture rules."""

from __future__ import annotations

import gzip
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from evalkit.schemas.grade import Verdict
from regression_gate.golden import (
    CASES_FILE,
    MANIFEST_FILE,
    GoldenIntegrityError,
    GoldenStore,
    behavior_digest,
    capture,
    content_fingerprint,
    golden_dataset,
    load_golden,
    normalize_trajectory,
    serialize_cases,
    write_golden,
)


def test_packaged_golden_is_verified_and_approved(golden: GoldenStore) -> None:
    m = golden.manifest
    assert m.n_cases == len(golden.cases) == sum(m.counts.values())
    assert m.approved_pass == m.n_cases, "every packaged golden is an approved pass"
    assert all(c.verdict is Verdict.PASS and c.exchanges for c in golden.cases)
    assert [c.case_id for c in golden.cases] == sorted(c.case_id for c in golden.cases)
    _, by_id = golden_dataset(golden)
    assert all(c.case_id in by_id for c in golden.cases)


def test_roundtrip_is_byte_identical(golden: GoldenStore, tmp_path: Path) -> None:
    write_golden(golden, tmp_path / "a")
    reloaded = load_golden(tmp_path / "a")
    assert reloaded == golden
    write_golden(reloaded, tmp_path / "b")
    for name in (CASES_FILE, MANIFEST_FILE):
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes()


def test_tampered_content_is_rejected(golden: GoldenStore, tmp_path: Path) -> None:
    write_golden(golden, tmp_path)
    path = tmp_path / CASES_FILE
    lines = gzip.decompress(path.read_bytes()).decode().splitlines()
    first = json.loads(lines[0])
    first["verdict"] = "fail"
    lines[0] = json.dumps(first)
    path.write_bytes(gzip.compress(("\n".join(lines) + "\n").encode()))
    with pytest.raises(GoldenIntegrityError, match="SHA-256"):
        load_golden(tmp_path)


def test_manifest_fingerprint_mismatch_is_rejected(golden: GoldenStore, tmp_path: Path) -> None:
    forged = golden.model_copy(
        update={"manifest": golden.manifest.model_copy(update={"fingerprint": "0" * 16})}
    )
    write_golden(forged, tmp_path)
    with pytest.raises(GoldenIntegrityError, match="fingerprint"):
        load_golden(tmp_path)


def test_missing_store_is_reported(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_golden(tmp_path)


def test_fingerprint_tracks_behaviour(golden: GoldenStore) -> None:
    cases = list(golden.cases[:5])
    fp = content_fingerprint(cases)
    assert content_fingerprint(list(cases)) == fp
    changed = [cases[0].model_copy(update={"digest": "x" * 16}), *cases[1:]]
    assert content_fingerprint(changed) != fp
    assert serialize_cases(cases).count(b"\n") == 5


def test_normalisation_strips_timing(golden: GoldenStore) -> None:
    trajectory = golden.cases[0].trajectory
    digest = behavior_digest(trajectory)
    later = datetime(2030, 1, 1, tzinfo=UTC)
    timed = trajectory.model_copy(
        update={
            "steps": tuple(
                s.model_copy(update={"timestamp": later, "latency_ms": 123.0})
                for s in trajectory.steps
            )
        }
    )
    assert behavior_digest(timed) == digest, "timing is not behaviour"
    renamed = normalize_trajectory(timed, trajectory_id="other")
    assert renamed.trajectory_id == "other"
    assert behavior_digest(renamed) == digest
    assert all(s.latency_ms is None for s in renamed.steps)


async def test_capture_refuses_fault_drivers() -> None:
    with pytest.raises(ValueError, match="fault-injecting"):
        await capture("scripted:cc.skip_expiry")


async def test_capture_is_deterministic_for_a_slice(golden: GoldenStore) -> None:
    store = await capture("scripted:reference", pack="compliance", concurrency=4)
    assert store.manifest.pack == "compliance"
    assert store.manifest.counts == {"compliance": store.manifest.n_cases}
    packaged = golden.by_id()
    for case in store.cases:
        assert serialize_cases([case]) == serialize_cases([packaged[case.case_id]])
