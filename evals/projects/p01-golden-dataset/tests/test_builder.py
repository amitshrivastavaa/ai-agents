"""End-to-end builds: determinism, invariants, failure modes, and the committed release."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest
from pydantic import ValidationError

from evalkit.schemas import Split
from golden_dataset.builder import (
    BuildError,
    BuildResult,
    build,
    serialize_cases,
    serialize_manifest,
    write,
)
from golden_dataset.config import BuildConfig
from golden_dataset.generators import GENERATORS
from golden_dataset.pii import scan
from golden_dataset.repository import LoadedDataset

from .conftest import REPO_ROOT, small_config


def test_small_build_invariants(small_build: BuildResult) -> None:
    ds, m = small_build.dataset, small_build.manifest
    assert len(ds.cases) == 60 == m.counts.total
    assert sum(m.allocation.values()) == 60
    assert m.counts.by_stratum == dict(sorted(m.allocation.items()))
    assert len({c.id for c in ds.cases}) == 60
    assert [c.id for c in ds.cases] == sorted(c.id for c in ds.cases)
    assert all(
        c.id.startswith(f"{c.strata.category}.{c.strata.difficulty.value}.") for c in ds.cases
    )
    assert not scan([c.model_dump(mode="json") for c in ds.cases])
    assert m.pii.residual == {}
    assert m.fingerprint == ds.fingerprint
    assert {c.split for c in ds.cases} == {Split.DEV, Split.TEST, Split.HOLDOUT}
    for c in ds.cases:
        assert c.context["_canary"] == m.contamination.canary
        assert "_canary" not in c.agent_context
        assert c.provenance.created_at == m.config.build_date


def test_build_is_byte_for_byte_deterministic(small_build: BuildResult, refs_root: Path) -> None:
    again = build(small_config(), repo_root=refs_root)
    assert serialize_cases(again.dataset.cases) == serialize_cases(small_build.dataset.cases)
    assert serialize_manifest(again.manifest) == serialize_manifest(small_build.manifest)


def test_seed_changes_dataset(small_build: BuildResult, refs_root: Path) -> None:
    other = build(small_config(seed=99), repo_root=refs_root)
    assert other.manifest.fingerprint != small_build.manifest.fingerprint
    assert other.manifest.config_hash != small_build.manifest.config_hash


def test_category_subset(refs_root: Path) -> None:
    res = build(
        small_config(categories=("dosage", "ndc"), size=30, min_holdout=5), repo_root=refs_root
    )
    assert {c.strata.category for c in res.dataset.cases} == {"dosage", "ndc"}


def test_insufficient_candidates_fail_loudly(refs_root: Path) -> None:
    # Oversample 1.0 leaves no headroom once the reference corpus removes a case.
    (refs_root / "refs" / "copy.md").write_text("")
    cfg = small_config(oversample=1.0)
    first = build(cfg, repo_root=refs_root)
    victim = first.dataset.cases[0]
    (refs_root / "refs" / "copy.md").write_text(victim.input)
    try:
        with pytest.raises(BuildError, match="oversample"):
            build(cfg.model_copy(update={"max_reference_overlap": 0}), repo_root=refs_root)
    finally:
        (refs_root / "refs" / "copy.md").unlink()


def test_reference_overlap_drops_copied_candidates(
    refs_root: Path, small_build: BuildResult
) -> None:
    victim = next(c for c in small_build.dataset.cases if c.strata.key == "spend/hard")
    leak = refs_root / "refs" / "leak.md"
    leak.write_text(f"Example from the agent docs:\n{victim.input}\n")
    try:
        res = build(small_config(), repo_root=refs_root)
    finally:
        leak.unlink()
    hits = res.manifest.contamination.reference_hits
    assert [h.stratum for h in hits] == ["spend/hard"]
    assert hits[0].overlapping_ngrams > 0
    assert victim.content_hash not in {c.content_hash for c in res.dataset.cases}
    assert {r.path for r in res.manifest.contamination.references} == {
        "refs/agent.md",
        "refs/leak.md",
    }


def test_missing_reference_glob_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(BuildError, match="matched no files"):
        build(small_config(), repo_root=tmp_path)


@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        ({"categories": ("nope",)}, "unknown categories"),
        ({"categories": ("ndc", "ndc")}, "unique"),
        ({"splits": {"dev": 0.5, "test": 0.4}}, "sum to 1"),
        ({"min_per_stratum": 10}, "min_per_stratum"),
        ({"allocation": "neyman"}, "pilot_pass_rates"),
        ({"min_holdout": 50}, "min_holdout"),
        ({"version": "1.0"}, "pattern"),
    ],
)
def test_config_validation(overrides: dict[str, object], match: str) -> None:
    with pytest.raises(ValidationError, match=match):
        small_config(**overrides)


def test_write_and_signing(small_build: BuildResult, tmp_path: Path) -> None:
    out = write(small_build, tmp_path / "ds")
    lines = (out / "cases.jsonl").read_bytes().splitlines()
    assert len(lines) == 60
    assert json.loads(lines[0])["id"] == small_build.dataset.cases[0].id
    signed = small_build.manifest.sign(b"secret-key-material")
    assert signed.verify_signature(b"secret-key-material")
    assert not signed.verify_signature(b"another-key-material")
    assert not small_build.manifest.verify_signature(b"secret-key-material")


# ── the committed release ─────────────────────────────────────────────────


def test_release_meets_acceptance_criteria(release: LoadedDataset) -> None:
    m, ds = release.manifest, release.dataset
    assert len(ds.cases) == 500
    strata = Counter(c.strata.key for c in ds.cases)
    assert len(strata) == len(GENERATORS) * 3
    assert min(strata.values()) >= 30
    assert sum(1 for c in ds.cases if c.split is Split.HOLDOUT) >= 100
    assert m.pii.residual == {}
    assert m.pii.cases_with_pii > 0  # the scrubber actually had work to do
    assert m.config == BuildConfig()  # the release is the default recipe


@pytest.mark.skipif(not (REPO_ROOT / "agents").is_dir(), reason="needs the full repository")
def test_release_is_reproducible(release: LoadedDataset) -> None:
    res = build(release.manifest.config, repo_root=REPO_ROOT)
    assert serialize_cases(res.dataset.cases) == (release.ref.path / "cases.jsonl").read_bytes()
    assert serialize_manifest(res.manifest) == (release.ref.path / "manifest.json").read_bytes()
