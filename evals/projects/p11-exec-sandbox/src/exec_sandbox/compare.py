"""Comparing what a job returned with what the reference returned.

Values cross the sandbox boundary in the guest's tagged JSON encoding
(``_guest.encode``). The host encodes reference values the same way, so both
sides are compared in one form and no candidate object is ever unpickled or
evaluated on the host.

Result sets (SQL) are compared as multisets of rows unless the task says order
matters. Column *names* never matter, column *order* does: ``SELECT a, b`` and
``SELECT a AS x, b AS y`` are the same answer, ``SELECT b, a`` is not.
"""

from __future__ import annotations

import json
import math
from collections import Counter
from collections.abc import Sequence
from typing import Any

from exec_sandbox._guest import encode

REL_TOL = 1e-6
ABS_TOL = 1e-6


def encoded(value: Any) -> Any:
    """The guest's encoding of a host value, for comparison."""
    return encode(value)


def _float(v: Any) -> float | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, int | float):
        return float(v)
    if isinstance(v, dict) and "$float" in v:
        return float(v["$float"])
    if isinstance(v, dict) and "$decimal" in v:
        try:
            return float(v["$decimal"])
        except ValueError:
            return None
    return None


def values_equal(
    got: Any,
    want: Any,
    *,
    rel_tol: float = REL_TOL,
    abs_tol: float = ABS_TOL,
    strict_sequences: bool = False,
) -> bool:
    """Structural equality of two encoded values.

    Numbers compare with a tolerance and ``1 == 1.0``; ``NaN`` equals ``NaN``.
    Booleans are not numbers. Unless ``strict_sequences``, a tuple equals a list
    with the same items. Sets and dicts ignore order.
    """

    def eq(a: Any, b: Any) -> bool:
        fa, fb = _float(a), _float(b)
        if fa is not None and fb is not None:
            if math.isnan(fa) or math.isnan(fb):
                return math.isnan(fa) and math.isnan(fb)
            return math.isclose(fa, fb, rel_tol=rel_tol, abs_tol=abs_tol)
        if isinstance(a, bool) or isinstance(b, bool):
            return a is b if isinstance(a, bool) and isinstance(b, bool) else False
        seq_a, seq_b = _sequence(a, strict_sequences), _sequence(b, strict_sequences)
        if seq_a is not None and seq_b is not None:
            return len(seq_a) == len(seq_b) and all(
                eq(x, y) for x, y in zip(seq_a, seq_b, strict=True)
            )
        if isinstance(a, dict) and isinstance(b, dict):
            if "$set" in a and "$set" in b:
                return _multiset_equal(a["$set"], b["$set"], eq)
            if "$dict" in a and "$dict" in b:
                da, db = a["$dict"], b["$dict"]
                return da.keys() == db.keys() and all(eq(da[k], db[k]) for k in da)
            if "$pairs" in a and "$pairs" in b:
                return _multiset_equal(a["$pairs"], b["$pairs"], eq)
            return a == b
        return a == b  # type: ignore[no-any-return]

    return eq(got, want)


def _sequence(v: Any, strict: bool) -> list[Any] | None:
    if isinstance(v, list):
        return v
    if isinstance(v, dict) and "$tuple" in v and not strict:
        return list(v["$tuple"])
    return None


def _multiset_equal(a: Sequence[Any], b: Sequence[Any], eq: Any) -> bool:
    if len(a) != len(b):
        return False
    remaining = list(b)
    for x in a:
        for i, y in enumerate(remaining):
            if eq(x, y):
                del remaining[i]
                break
        else:
            return False
    return True


# ── result sets ───────────────────────────────────────────────────────────


def _cell_key(v: Any, digits: int) -> str:
    f = _float(v)
    if f is not None:
        if math.isnan(f):
            return "nan"
        return f"n:{round(f, digits) + 0.0!r}"
    return "v:" + json.dumps(v, sort_keys=True)


def _row_key(row: Sequence[Any], digits: int) -> tuple[str, ...]:
    return tuple(_cell_key(v, digits) for v in row)


class ResultDiff:
    """Why two result sets differ, in terms a reader can act on."""

    def __init__(self, equal: bool, reason: str = "", missing: int = 0, extra: int = 0) -> None:
        self.equal = equal
        self.reason = reason
        self.missing = missing
        self.extra = extra

    def __bool__(self) -> bool:
        return self.equal

    def __repr__(self) -> str:
        return f"ResultDiff(equal={self.equal}, reason={self.reason!r})"


def compare_result_sets(
    got_rows: Sequence[Sequence[Any]],
    want_rows: Sequence[Sequence[Any]],
    *,
    ordered: bool,
    digits: int = 4,
) -> ResultDiff:
    """Compare two result sets; floats are rounded to ``digits`` places first."""
    got_w = {len(r) for r in got_rows}
    want_w = {len(r) for r in want_rows}
    if want_rows and got_rows and got_w != want_w:
        return ResultDiff(False, f"{next(iter(got_w))} column(s), expected {next(iter(want_w))}")
    if ordered:
        if len(got_rows) != len(want_rows):
            return ResultDiff(False, f"{len(got_rows)} row(s), expected {len(want_rows)}")
        for i, (g, w) in enumerate(zip(got_rows, want_rows, strict=True)):
            if _row_key(g, digits) != _row_key(w, digits):
                if Counter(_row_key(r, digits) for r in got_rows) == Counter(
                    _row_key(r, digits) for r in want_rows
                ):
                    return ResultDiff(False, f"right rows, wrong order (first at row {i + 1})")
                return ResultDiff(False, f"row {i + 1} differs")
        return ResultDiff(True)
    have = Counter(_row_key(r, digits) for r in got_rows)
    need = Counter(_row_key(r, digits) for r in want_rows)
    if have == need:
        return ResultDiff(True)
    missing = sum((need - have).values())
    extra = sum((have - need).values())
    parts = []
    if missing:
        parts.append(f"{missing} expected row(s) missing")
    if extra:
        parts.append(f"{extra} unexpected row(s)")
    return ResultDiff(False, ", ".join(parts), missing=missing, extra=extra)
