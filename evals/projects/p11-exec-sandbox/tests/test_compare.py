from __future__ import annotations

import datetime as dt
import math
from decimal import Decimal

from exec_sandbox.compare import compare_result_sets, encoded, values_equal


def test_numbers_compare_with_tolerance_and_across_int_float() -> None:
    assert values_equal(encoded(1), encoded(1.0))
    assert values_equal(encoded(0.1 + 0.2), encoded(0.3))
    assert not values_equal(encoded(1.0), encoded(1.01))
    assert values_equal(encoded(math.nan), encoded(float("nan")))
    assert not values_equal(encoded(math.inf), encoded(-math.inf))


def test_booleans_are_not_numbers() -> None:
    assert not values_equal(encoded(True), encoded(1))
    assert values_equal(encoded(False), encoded(False))


def test_sequences_sets_and_dicts() -> None:
    assert values_equal(encoded((1, 2)), encoded([1, 2]))
    assert not values_equal(encoded((1, 2)), encoded([1, 2]), strict_sequences=True)
    assert values_equal(encoded({3, 1, 2}), encoded({1, 2, 3}))
    assert values_equal(encoded({"a": 1, "b": [1.0]}), encoded({"b": [1], "a": 1}))
    assert not values_equal(encoded({"a": 1}), encoded({"a": 1, "b": 2}))
    assert not values_equal(encoded([1, 2]), encoded([2, 1]))


def test_rich_types_survive_encoding() -> None:
    assert encoded(Decimal("1.50")) == {"$decimal": "1.50"}
    assert encoded(dt.date(2026, 3, 31)) == {"$date": "2026-03-31"}
    assert values_equal(encoded(Decimal("1.5")), encoded(1.5))
    assert not values_equal(encoded(dt.date(2026, 3, 31)), encoded("2026-03-31"))


def test_result_sets_ignore_row_order_unless_ordered() -> None:
    a = [["x", 1], ["y", 2]]
    b = [["y", 2], ["x", 1]]
    assert compare_result_sets(a, b, ordered=False)
    diff = compare_result_sets(a, b, ordered=True)
    assert not diff
    assert "wrong order" in diff.reason


def test_result_sets_are_multisets() -> None:
    diff = compare_result_sets([["x"], ["x"]], [["x"]], ordered=False)
    assert not diff
    assert diff.extra == 1
    assert diff.missing == 0
    diff = compare_result_sets([["x"]], [["x"], ["y"]], ordered=False)
    assert not diff
    assert diff.missing == 1


def test_result_sets_round_floats_and_check_width() -> None:
    assert compare_result_sets([[0.30000000004]], [[0.3]], ordered=True)
    assert compare_result_sets([[1]], [[1.0]], ordered=True)
    assert not compare_result_sets([[12.35]], [[12.34]], ordered=True, digits=2)
    diff = compare_result_sets([["a", 1, 2]], [["a", 1]], ordered=False)
    assert not diff
    assert "column" in diff.reason
