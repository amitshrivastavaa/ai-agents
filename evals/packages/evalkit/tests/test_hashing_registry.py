from __future__ import annotations

from evalkit.hashing import canonical_json, derive_seed, rng, stable_hash
from evalkit.registry import PROJECTS


def test_canonical_json_key_order() -> None:
    assert canonical_json({"b": 1, "a": 2}) == canonical_json({"a": 2, "b": 1})
    assert stable_hash({"b": 1, "a": 2}) == stable_hash({"a": 2, "b": 1})


def test_derived_seeds_are_independent_and_stable() -> None:
    assert derive_seed(1, "x") == derive_seed(1, "x")
    assert derive_seed(1, "x") != derive_seed(1, "y")
    assert rng(1, "x").random() == rng(1, "x").random()


def test_registry_is_complete_and_unique() -> None:
    assert [p.number for p in PROJECTS] == list(range(1, 13))
    assert len({p.slug for p in PROJECTS}) == 12
    assert len({p.package for p in PROJECTS}) == 12
