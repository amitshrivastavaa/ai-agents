"""Allocation, stratified sampling and split assignment."""

from __future__ import annotations

from collections import Counter

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from golden_dataset.sampling import (
    AllocationError,
    AllocationMethod,
    allocate,
    assign_splits,
    hash_order,
    stratified_sample,
)


def test_equal_allocation_largest_remainder() -> None:
    alloc = allocate({"a": 100, "b": 100, "c": 100}, 100, method=AllocationMethod.EQUAL)
    assert sum(alloc.values()) == 100
    assert sorted(alloc.values()) == [33, 33, 34]


def test_proportional_allocation() -> None:
    alloc = allocate({"a": 300, "b": 100}, 100, method=AllocationMethod.PROPORTIONAL)
    assert alloc == {"a": 75, "b": 25}


def test_neyman_allocation_favours_uncertain_strata() -> None:
    cap = {"easy": 1000, "hard": 1000}
    alloc = allocate(
        cap, 100, method=AllocationMethod.NEYMAN, pilot_pass_rates={"easy": 0.98, "hard": 0.5}
    )
    assert alloc["hard"] > 3 * alloc["easy"]
    # A stratum the pilot aced is still sampled (σ floor).
    perfect = allocate(
        cap, 100, method=AllocationMethod.NEYMAN, pilot_pass_rates={"easy": 1.0, "hard": 0.5}
    )
    assert perfect["easy"] > 0
    with pytest.raises(AllocationError, match="pilot"):
        allocate(cap, 100, method=AllocationMethod.NEYMAN)


def test_minimum_and_capacity_are_respected() -> None:
    # Equal shares would give b 40; it is capped at 12 and the surplus redistributed.
    alloc = allocate(
        {"a": 1000, "b": 12, "c": 1000}, 120, method=AllocationMethod.EQUAL, min_per_stratum=10
    )
    assert alloc == {"a": 54, "b": 12, "c": 54}
    assert sum(alloc.values()) == 120
    assert min(alloc.values()) >= 10


@pytest.mark.parametrize(
    ("capacity", "total", "minimum", "match"),
    [
        ({"a": 5}, 6, 0, "exceeds available"),
        ({"a": 50, "b": 50}, 10, 6, "min_per_stratum"),
        ({"a": 2, "b": 50}, 10, 3, "below min_per_stratum"),
        ({}, 1, 0, "no strata"),
    ],
)
def test_allocation_errors(capacity: dict[str, int], total: int, minimum: int, match: str) -> None:
    with pytest.raises(AllocationError, match=match):
        allocate(capacity, total, min_per_stratum=minimum)


@settings(max_examples=200, deadline=None)
@given(
    capacity=st.dictionaries(
        st.text("abcdef", min_size=1, max_size=3), st.integers(1, 200), min_size=1, max_size=8
    ),
    frac=st.floats(0.0, 1.0),
    method=st.sampled_from([AllocationMethod.EQUAL, AllocationMethod.PROPORTIONAL]),
)
def test_allocation_properties(
    capacity: dict[str, int], frac: float, method: AllocationMethod
) -> None:
    total = int(frac * sum(capacity.values()))
    alloc = allocate(capacity, total, method=method)
    assert sum(alloc.values()) == total
    assert all(0 <= alloc[k] <= capacity[k] for k in capacity)
    assert alloc == allocate(dict(reversed(capacity.items())), total, method=method)


def test_hash_order_is_a_stable_permutation() -> None:
    items = [f"i{n}" for n in range(50)]
    a = hash_order(items, str, "salt")
    assert sorted(a) == sorted(items)
    assert a == hash_order(list(reversed(items)), str, "salt")
    assert a != hash_order(items, str, "other")


def test_stratified_sample_is_isolated_per_stratum() -> None:
    items = [("x", i) for i in range(40)] + [("y", i) for i in range(40)]

    def stratum(t: tuple[str, int]) -> str:
        return t[0]

    def key(t: tuple[str, int]) -> str:
        return f"{t[0]}{t[1]}"

    base = stratified_sample(items, stratum, key, {"x": 10, "y": 10}, salt="s")
    more = stratified_sample(
        items + [("y", i) for i in range(40, 80)], stratum, key, {"x": 10, "y": 10}, salt="s"
    )
    assert [t for t in base if t[0] == "x"] == [t for t in more if t[0] == "x"]
    with pytest.raises(AllocationError, match="needs"):
        stratified_sample(items, stratum, key, {"x": 41}, salt="s")


def test_assign_splits_mirrors_strata() -> None:
    items = [(s, i) for s in "abc" for i in range(40)]
    splits = assign_splits(
        items,
        lambda t: t[0],
        lambda t: f"{t[0]}{t[1]}",
        {"dev": 0.25, "test": 0.5, "holdout": 0.25},
        salt="z",
    )
    assert sum(len(v) for v in splits.values()) == len(items)
    assert len({t for v in splits.values() for t in v}) == len(items)
    for name, want in (("dev", 10), ("test", 20), ("holdout", 10)):
        assert Counter(t[0] for t in splits[name]) == dict.fromkeys("abc", want)
    with pytest.raises(AllocationError, match="sum to 1"):
        assign_splits(items, lambda t: t[0], str, {"a": 0.5}, salt="z")
