"""Deterministic hashing and seeding.

Determinism is a first-class requirement: the same dataset + config + seed
must produce byte-identical artefacts. Everything that needs a stable
identity (case IDs, config fingerprints, per-case RNG streams) goes through
these helpers.
"""

from __future__ import annotations

import hashlib
import json
import random
from typing import Any

from pydantic_core import to_jsonable_python


def canonical_json(value: Any) -> str:
    """Serialise to JSON with sorted keys and no insignificant whitespace.

    Values (including nested Pydantic models, datetimes, enums, UUIDs) are
    first converted to JSON-native types by pydantic-core, so the output is
    identical on every platform.
    """
    return json.dumps(
        to_jsonable_python(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )


def stable_hash(value: Any, *, length: int = 16) -> str:
    """SHA-256 of the canonical JSON form, truncated to ``length`` hex chars."""
    digest = hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()
    return digest[:length]


def derive_seed(root_seed: int, *parts: str | int) -> int:
    """Derive an independent 63-bit seed for a named sub-stream.

    ``derive_seed(seed, "sampling", case_id)`` gives every component its own
    RNG stream, so adding a new consumer never perturbs existing ones.
    """
    material = ":".join([str(root_seed), *map(str, parts)]).encode("utf-8")
    return int.from_bytes(hashlib.sha256(material).digest()[:8], "big") >> 1


def rng(root_seed: int, *parts: str | int) -> random.Random:
    """A ``random.Random`` seeded from :func:`derive_seed`."""
    return random.Random(derive_seed(root_seed, *parts))  # noqa: S311 - not crypto
