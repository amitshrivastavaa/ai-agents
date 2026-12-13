"""Stratified allocation, sampling and split assignment.

Everything here is a pure function of its inputs: candidates are ordered by a
keyed hash rather than by insertion order or a stateful RNG, so adding a
candidate to one stratum never changes which items another stratum selects.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable, Hashable, Mapping, Sequence
from enum import StrEnum
from typing import TypeVar

from evalkit.hashing import stable_hash

K = TypeVar("K", bound=Hashable)
T = TypeVar("T")


class AllocationMethod(StrEnum):
    PROPORTIONAL = "proportional"
    """Sample size proportional to stratum population (mirrors the source mix)."""
    EQUAL = "equal"
    """Same size per stratum (maximises the precision of per-slice estimates)."""
    NEYMAN = "neyman"
    """Proportional to N_h·σ_h (minimises the variance of the overall estimate).

    σ_h = sqrt(p_h(1-p_h)) from a pilot run's per-stratum pass rate.
    """


class AllocationError(ValueError):
    pass


def _largest_remainder[K: Hashable](weights: Mapping[K, float], total: int) -> dict[K, int]:
    keys = sorted(weights, key=str)
    s = sum(weights[k] for k in keys)
    if s <= 0:
        raise AllocationError("allocation weights must have a positive sum")
    quotas = {k: total * weights[k] / s for k in keys}
    out = {k: math.floor(quotas[k]) for k in keys}
    leftover = total - sum(out.values())
    # Ties broken by key so the result is deterministic.
    for k in sorted(keys, key=lambda k: (-(quotas[k] - out[k]), str(k)))[:leftover]:
        out[k] += 1
    return out


def allocate[K: Hashable](
    capacity: Mapping[K, int],
    total: int,
    *,
    method: AllocationMethod = AllocationMethod.EQUAL,
    min_per_stratum: int = 0,
    pilot_pass_rates: Mapping[K, float] | None = None,
) -> dict[K, int]:
    """Split ``total`` across strata subject to ``min_per_stratum`` and ``capacity``.

    The minimum is reserved first; the remainder is distributed by ``method``
    with the largest-remainder method, and any stratum that would exceed its
    capacity is capped and its surplus redistributed (iteratively).
    """
    keys = sorted(capacity, key=str)
    if not keys:
        raise AllocationError("no strata")
    if total > sum(capacity.values()):
        raise AllocationError(f"total {total} exceeds available capacity {sum(capacity.values())}")
    if min_per_stratum * len(keys) > total:
        raise AllocationError(
            f"min_per_stratum={min_per_stratum} × {len(keys)} strata exceeds total {total}"
        )
    short = [k for k in keys if capacity[k] < min_per_stratum]
    if short:
        raise AllocationError(f"strata below min_per_stratum capacity: {short}")

    if method is AllocationMethod.EQUAL:
        weights = {k: 1.0 for k in keys}
    elif method is AllocationMethod.PROPORTIONAL:
        weights = {k: float(capacity[k]) for k in keys}
    else:
        if pilot_pass_rates is None:
            raise AllocationError("neyman allocation requires pilot_pass_rates")
        # Floor σ so a stratum the pilot aced still gets sampled.
        weights = {}
        for k in keys:
            p = min(max(pilot_pass_rates.get(k, 0.5), 0.0), 1.0)
            weights[k] = capacity[k] * max(math.sqrt(p * (1 - p)), 0.05)

    alloc = {k: min_per_stratum for k in keys}
    open_keys = set(keys)
    remaining = total - sum(alloc.values())
    while remaining > 0:
        share = _largest_remainder({k: weights[k] for k in open_keys}, remaining)
        for k, n in share.items():
            alloc[k] += n
        remaining = 0
        for k in sorted(open_keys, key=str):
            if alloc[k] >= capacity[k]:
                remaining += alloc[k] - capacity[k]
                alloc[k] = capacity[k]
                open_keys.discard(k)
        if remaining and not open_keys:  # pragma: no cover - guarded by the capacity check
            raise AllocationError("capacity exhausted")
    return alloc


def hash_order[T](items: Sequence[T], key_of: Callable[[T], str], salt: str) -> list[T]:
    """Deterministic pseudo-random permutation keyed on each item's identity."""
    return sorted(items, key=lambda it: stable_hash({"s": salt, "k": key_of(it)}, length=32))


def stratified_sample[T, K: Hashable](
    items: Sequence[T],
    stratum_of: Callable[[T], K],
    key_of: Callable[[T], str],
    allocation: Mapping[K, int],
    *,
    salt: str,
) -> list[T]:
    groups: dict[K, list[T]] = defaultdict(list)
    for it in items:
        groups[stratum_of(it)].append(it)
    out: list[T] = []
    for k in sorted(allocation, key=str):
        ordered = hash_order(groups.get(k, []), key_of, f"{salt}:{k}")
        if len(ordered) < allocation[k]:
            raise AllocationError(f"stratum {k!r} has {len(ordered)} items, needs {allocation[k]}")
        out.extend(ordered[: allocation[k]])
    return out


def assign_splits[T, K: Hashable](
    items: Sequence[T],
    stratum_of: Callable[[T], K],
    key_of: Callable[[T], str],
    fractions: Mapping[str, float],
    *,
    salt: str,
) -> dict[str, list[T]]:
    """Stratified split assignment: each stratum is split by ``fractions``.

    Within each stratum the largest-remainder method fixes the per-split
    counts, and items are dealt in hash order, so every split mirrors the
    overall strata mix.
    """
    if not math.isclose(sum(fractions.values()), 1.0, abs_tol=1e-9):
        raise AllocationError("split fractions must sum to 1")
    groups: dict[K, list[T]] = defaultdict(list)
    for it in items:
        groups[stratum_of(it)].append(it)
    out: dict[str, list[T]] = {name: [] for name in fractions}
    for k in sorted(groups, key=str):
        ordered = hash_order(groups[k], key_of, f"{salt}:split:{k}")
        counts = _largest_remainder(dict(fractions), len(ordered))
        i = 0
        for name in sorted(fractions):
            out[name].extend(ordered[i : i + counts[name]])
            i += counts[name]
    return out
