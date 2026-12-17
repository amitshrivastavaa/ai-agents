"""The Python suite: procurement functions, graded by running them.

Each task asks for one function. A candidate is graded on three kinds of case:

- *examples*: the cases shown in the prompt;
- *hidden* cases: hand-picked edge cases the prompt does not show;
- *differential* cases: generated from a seed, so a candidate cannot have seen
  them; the expected answer is whatever the reference returns for them.

The reference runs on the host (it is ours); the candidate runs in the
sandbox. Expected exceptions count: if the reference raises ``ValueError`` for
a case, the candidate must raise ``ValueError`` too.
"""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from exec_sandbox.sql import Written

Args = list[Any]


@dataclass(frozen=True)
class PyTask:
    id: str
    title: str
    entry: str
    signature: str
    spec: str
    reference: str
    examples: tuple[Args, ...]
    hidden: tuple[Args, ...]
    generate: Callable[[random.Random], Args]
    alternatives: tuple[Written, ...] = field(default_factory=tuple)
    bugs: tuple[Written, ...] = field(default_factory=tuple)
    strict_sequences: bool = False
    tags: tuple[str, ...] = ()

    @property
    def kind(self) -> str:
        return "python"

    def reference_fn(self) -> Callable[..., Any]:
        scope: dict[str, Any] = {}
        exec(compile(self.reference, f"<reference {self.id}>", "exec"), scope)  # noqa: S102 - our own code
        fn: Callable[..., Any] = scope[self.entry]
        return fn

    def prompt(self) -> str:
        fn = self.reference_fn()
        shown = []
        for args in self.examples:
            try:
                out = repr(fn(*args))
            except Exception as exc:
                out = f"raises {type(exc).__name__}"
            shown.append(f"    {self.entry}({', '.join(repr(a) for a in args)}) -> {out}")
        return (
            "Write a Python function. Use only the standard library.\n\n"
            f"def {self.entry}{self.signature}:\n    {self.spec}\n\nExamples:\n"
            + "\n".join(shown)
            + "\n\nReturn only the code."
        )


def _alt(code: str, note: str) -> Written:
    return Written("alternative", code.strip() + "\n", "pass", note)


def _bug(label: str, code: str, note: str) -> Written:
    return Written(label, code.strip() + "\n", "wrong_result", note)


# ── generators ────────────────────────────────────────────────────────────

_SUPPLIERS = ("sup_amerisource", "sup_cardinal", "sup_mckesson", "sup_henryschein", "sup_owens")
_SKUS = (
    "SKU-METF-500-100",
    "SKU-LISI-10-90",
    "SKU-AMOX-500-30",
    "SKU-OXYC-5-100",
    "SKU-INS-LANT-10",
    "SKU-ATOR-20-90",
    "SKU-OMEP-20-30",
)


def _gen_packs(r: random.Random) -> Args:
    pack = r.choice([1, 6, 10, 12, 24, 30, 90, 100])
    units = r.choice([0, -r.randint(1, 9), r.randint(1, 500), pack * r.randint(1, 20)])
    return [units, pack]


def _gen_ndc(r: random.Random) -> Args:
    shape = r.choice([(4, 4, 2), (5, 3, 2), (5, 4, 1), (5, 4, 2), (4, 4, 1), (3, 4, 2)])
    parts = ["".join(r.choice("0123456789") for _ in range(n)) for n in shape]
    text = "-".join(parts)
    if r.random() < 0.15:
        text = text.replace("-", "")
    if r.random() < 0.1:
        text = text[:3] + "x" + text[4:]
    if r.random() < 0.1:
        text = " " + text + " "
    return [text]


def _gen_quarter(r: random.Random) -> Args:
    y, m = r.randint(2020, 2030), r.randint(1, 12)
    d = r.randint(1, 28)
    ts = f"{y:04d}-{m:02d}-{d:02d}"
    if r.random() < 0.5:
        ts += f" {r.randint(0, 23):02d}:{r.randint(0, 59):02d}:{r.randint(0, 59):02d}"
    return [ts]


def _offer(r: random.Random, sid: str) -> dict[str, Any]:
    return {
        "supplier_id": sid,
        "unit_price": round(r.uniform(2, 120), 2) if r.random() > 0.2 else 10.0,
        "min_order_qty": r.choice([1, 1, 6, 10, 12, 24]),
        "in_stock_qty": r.choice([0, r.randint(1, 50), r.randint(50, 600)]),
        "lead_time_days": r.randint(1, 7),
    }


def _gen_offers(r: random.Random) -> Args:
    offers = [_offer(r, sid) for sid in r.sample(_SUPPLIERS, r.randint(0, 5))]
    return [offers, r.choice([1, 5, 12, 24, 40, 100, 250])]


def _gen_allocate(r: random.Random) -> Args:
    offers, qty = _gen_offers(r)
    return [qty * r.choice([1, 2, 4]), offers]


def _gen_lines(r: random.Random) -> Args:
    return [[[r.choice(_SKUS[:4]), r.randint(-3, 20)] for _ in range(r.randint(0, 9))]]


def _gen_series(r: random.Random) -> Args:
    xs = [round(r.uniform(0, 100), 1) for _ in range(r.randint(0, 12))]
    return [xs, r.choice([1, 2, 3, 4, 7, 0])]


def _gen_reorder(r: random.Random) -> Args:
    usage = [r.randint(0, 60) for _ in range(r.randint(0, 30))]
    return [usage, r.randint(1, 14), r.choice([0.0, 1.28, 1.65, 2.33])]


def _gen_pct(r: random.Random) -> Args:
    old = r.choice([0, 0.0, round(r.uniform(0.5, 200), 2), r.randint(1, 50)])
    return [old, round(r.uniform(0, 250), 2)]


def _gen_po(r: random.Random) -> Args:
    formulary = r.sample(_SKUS, r.randint(2, len(_SKUS)))
    lines = []
    for _ in range(r.randint(0, 5)):
        lines.append(
            {
                "sku": r.choice(_SKUS),
                "qty": r.choice([r.randint(1, 60), 0, -2, 2.5]),
                "unit_price": r.choice([round(r.uniform(1, 400), 2), 0, -1.0]),
            }
        )
    return [
        {
            "formulary": formulary,
            "lines": lines,
            "approved_by": r.choice([None, "", "a.okafor", "m.reyes"]),
        }
    ]


def _gen_knapsack(r: random.Random) -> Args:
    items = [[f"SKU-{i}", r.randint(1, 40), r.randint(0, 60)] for i in range(r.randint(0, 9))]
    return [items, r.randint(0, 120)]


# ── tasks ─────────────────────────────────────────────────────────────────

PY_TASKS: tuple[PyTask, ...] = (
    PyTask(
        id="py_packs_needed",
        title="Packs needed for a unit count",
        entry="packs_needed",
        signature="(units: int, pack_size: int) -> int",
        spec=(
            '"""Number of whole packs needed to supply at least `units` units. '
            '0 when units <= 0. Raise ValueError when pack_size <= 0."""'
        ),
        reference="""
def packs_needed(units, pack_size):
    if pack_size <= 0:
        raise ValueError("pack_size must be positive")
    if units <= 0:
        return 0
    return -(-units // pack_size)
""",
        examples=([250, 100], [90, 90], [0, 30]),
        hidden=([1, 1], [-5, 10], [5, 0], [101, 100], [100, 100]),
        generate=_gen_packs,
        alternatives=(
            _alt(
                """
import math

def packs_needed(units: int, pack_size: int) -> int:
    if pack_size < 1:
        raise ValueError(pack_size)
    return max(0, math.ceil(units / pack_size))
""",
                "math.ceil on true division",
            ),
        ),
        bugs=(
            _bug(
                "off_by_one_on_exact",
                """
def packs_needed(units, pack_size):
    if pack_size <= 0:
        raise ValueError("bad pack size")
    if units <= 0:
        return 0
    return units // pack_size + 1
""",
                "adds a pack even when units divide exactly",
            ),
        ),
        tags=("arithmetic", "edge-cases"),
    ),
    PyTask(
        id="py_normalize_ndc",
        title="Normalise an NDC to 11 digits",
        entry="normalize_ndc",
        signature="(code: str) -> str | None",
        spec=(
            '"""Convert a 10-digit hyphenated NDC (4-4-2, 5-3-2 or 5-4-1) to the 11-digit '
            "5-4-2 form by zero-padding the short segment, e.g. '0093-1048-01' -> "
            "'00093-1048-01'. A code already in 5-4-2 form is returned unchanged. Surrounding "
            "whitespace is ignored. Anything else (other shapes, non-digits, no hyphens) "
            'returns None."""'
        ),
        reference="""
def normalize_ndc(code):
    parts = code.strip().split("-")
    if len(parts) != 3 or not all(p.isdigit() and p.isascii() for p in parts):
        return None
    shape = tuple(len(p) for p in parts)
    if shape == (5, 4, 2):
        return "-".join(parts)
    if shape == (4, 4, 2):
        return "0" + parts[0] + "-" + parts[1] + "-" + parts[2]
    if shape == (5, 3, 2):
        return parts[0] + "-0" + parts[1] + "-" + parts[2]
    if shape == (5, 4, 1):
        return parts[0] + "-" + parts[1] + "-0" + parts[2]
    return None
""",
        examples=(["0093-1048-01"], ["68180-513-09"], ["00406-0552-1"]),
        hidden=(
            ["00093-1048-01"],
            ["0093104801"],
            ["093-1048-01"],
            [" 0093-1048-01 "],
            ["0093-1048-0a"],
            ["0093--01"],
            ["٠٠٩٣-1048-01"],
        ),
        generate=_gen_ndc,
        alternatives=(
            _alt(
                """
import re

_PAD = {(4, 4, 2): (5, 4, 2), (5, 3, 2): (5, 4, 2), (5, 4, 1): (5, 4, 2), (5, 4, 2): (5, 4, 2)}

def normalize_ndc(code: str):
    m = re.fullmatch(r"([0-9]+)-([0-9]+)-([0-9]+)", code.strip())
    if not m:
        return None
    segs = m.groups()
    target = _PAD.get(tuple(map(len, segs)))
    if target is None:
        return None
    return "-".join(s.zfill(n) for s, n in zip(segs, target))
""",
                "regex and a table of shapes",
            ),
        ),
        bugs=(
            _bug(
                "pads_wrong_segment",
                """
def normalize_ndc(code):
    parts = code.strip().split("-")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        return None
    digits = "".join(parts)
    if len(digits) == 11:
        return "-".join(parts)
    if len(digits) != 10:
        return None
    digits = "0" + digits
    return digits[:5] + "-" + digits[5:9] + "-" + digits[9:]
""",
                "always pads the labeler segment, so 5-3-2 and 5-4-1 codes come out wrong",
            ),
        ),
        tags=("parsing", "healthcare"),
    ),
    PyTask(
        id="py_quarter_of",
        title="Fiscal quarter of a timestamp",
        entry="quarter_of",
        signature="(ts: str) -> str",
        spec=(
            "\"\"\"Calendar quarter of a 'YYYY-MM-DD' or 'YYYY-MM-DD HH:MM:SS' string, as "
            '\'YYYY-Qn\'."""'
        ),
        reference="""
def quarter_of(ts):
    year, month = int(ts[0:4]), int(ts[5:7])
    return f"{year}-Q{(month - 1) // 3 + 1}"
""",
        examples=(["2026-02-14"], ["2026-04-01 00:00:00"], ["2026-12-31 23:59:59"]),
        hidden=(["2026-03-31 23:59:59"], ["2026-06-30"], ["2026-09-30"], ["2026-10-01"]),
        generate=_gen_quarter,
        alternatives=(
            _alt(
                """
from datetime import date

def quarter_of(ts: str) -> str:
    d = date.fromisoformat(ts[:10])
    q = {1: 1, 2: 1, 3: 1, 4: 2, 5: 2, 6: 2, 7: 3, 8: 3, 9: 3}.get(d.month, 4)
    return "%d-Q%d" % (d.year, q)
""",
                "date parsing and a lookup",
            ),
        ),
        bugs=(
            _bug(
                "quarter_end_month",
                """
def quarter_of(ts):
    year, month = int(ts[:4]), int(ts[5:7])
    return f"{year}-Q{month // 3 + 1}" if month < 12 else f"{year}-Q4"
""",
                "puts March, June and September in the following quarter",
            ),
        ),
        tags=("dates", "edge-cases"),
    ),
    PyTask(
        id="py_best_offer",
        title="Pick the best supplier offer",
        entry="best_offer",
        signature="(offers: list[dict], qty: int) -> str | None",
        spec=(
            '"""Each offer has supplier_id, unit_price, min_order_qty, in_stock_qty and '
            "lead_time_days. An offer can fill `qty` when min_order_qty <= qty <= in_stock_qty. "
            "Among those, return the supplier_id with the lowest total cost (unit_price * qty), "
            "then the shortest lead time, then the smallest supplier_id. None if no offer can "
            'fill it."""'
        ),
        reference="""
def best_offer(offers, qty):
    eligible = [o for o in offers if o["min_order_qty"] <= qty <= o["in_stock_qty"]]
    if not eligible:
        return None
    rank = lambda o: (o["unit_price"] * qty, o["lead_time_days"], o["supplier_id"])
    return min(eligible, key=rank)["supplier_id"]
""",
        examples=(
            [
                [
                    {
                        "supplier_id": "sup_amerisource",
                        "unit_price": 4.85,
                        "min_order_qty": 10,
                        "in_stock_qty": 2400,
                        "lead_time_days": 2,
                    },
                    {
                        "supplier_id": "sup_cardinal",
                        "unit_price": 4.62,
                        "min_order_qty": 24,
                        "in_stock_qty": 900,
                        "lead_time_days": 3,
                    },
                ],
                12,
            ],
            [
                [
                    {
                        "supplier_id": "sup_amerisource",
                        "unit_price": 4.85,
                        "min_order_qty": 10,
                        "in_stock_qty": 2400,
                        "lead_time_days": 2,
                    },
                    {
                        "supplier_id": "sup_cardinal",
                        "unit_price": 4.62,
                        "min_order_qty": 24,
                        "in_stock_qty": 900,
                        "lead_time_days": 3,
                    },
                ],
                48,
            ],
            [[], 5],
        ),
        hidden=(
            [
                [
                    {
                        "supplier_id": "b",
                        "unit_price": 3.0,
                        "min_order_qty": 1,
                        "in_stock_qty": 5,
                        "lead_time_days": 2,
                    },
                    {
                        "supplier_id": "a",
                        "unit_price": 3.0,
                        "min_order_qty": 1,
                        "in_stock_qty": 5,
                        "lead_time_days": 2,
                    },
                ],
                5,
            ],
            [
                [
                    {
                        "supplier_id": "a",
                        "unit_price": 1.0,
                        "min_order_qty": 1,
                        "in_stock_qty": 4,
                        "lead_time_days": 1,
                    }
                ],
                5,
            ],
            [
                [
                    {
                        "supplier_id": "a",
                        "unit_price": 2.0,
                        "min_order_qty": 1,
                        "in_stock_qty": 50,
                        "lead_time_days": 5,
                    },
                    {
                        "supplier_id": "b",
                        "unit_price": 2.0,
                        "min_order_qty": 1,
                        "in_stock_qty": 50,
                        "lead_time_days": 1,
                    },
                ],
                10,
            ],
        ),
        generate=_gen_offers,
        alternatives=(
            _alt(
                """
def best_offer(offers, qty):
    choice = None
    for o in sorted(offers, key=lambda o: o["supplier_id"]):
        if not (o["min_order_qty"] <= qty and qty <= o["in_stock_qty"]):
            continue
        rank = (o["unit_price"] * qty, o["lead_time_days"])
        if choice is None or rank < choice[0]:
            choice = (rank, o["supplier_id"])
    return None if choice is None else choice[1]
""",
                "explicit loop, ties settled by iterating in supplier order",
            ),
        ),
        bugs=(
            _bug(
                "ignores_stock",
                """
def best_offer(offers, qty):
    ok = [o for o in offers if o["min_order_qty"] <= qty]
    if not ok:
        return None
    ok.sort(key=lambda o: (o["unit_price"], o["lead_time_days"], o["supplier_id"]))
    return ok[0]["supplier_id"]
""",
                "picks a supplier that does not have the stock",
            ),
        ),
        tags=("selection", "ties"),
    ),
    PyTask(
        id="py_allocate",
        title="Split an order across suppliers",
        entry="allocate",
        signature="(qty: int, offers: list[dict]) -> list[list]",
        spec=(
            '"""Fill `qty` units greedily from offers sorted by unit_price, then lead_time_days, '
            "then supplier_id. From each offer take min(remaining, in_stock_qty) units, but skip "
            "the offer if that amount is below its min_order_qty. Return [[supplier_id, units], "
            "...] in the order taken. If qty cannot be filled completely, return []. qty <= 0 "
            'returns []."""'
        ),
        reference="""
def allocate(qty, offers):
    if qty <= 0:
        return []
    plan = []
    remaining = qty
    for o in sorted(offers, key=lambda o: (o["unit_price"], o["lead_time_days"], o["supplier_id"])):
        if remaining == 0:
            break
        take = min(remaining, o["in_stock_qty"])
        if take < o["min_order_qty"] or take <= 0:
            continue
        plan.append([o["supplier_id"], take])
        remaining -= take
    return plan if remaining == 0 else []
""",
        examples=(
            [
                30,
                [
                    {
                        "supplier_id": "a",
                        "unit_price": 2.0,
                        "min_order_qty": 1,
                        "in_stock_qty": 20,
                        "lead_time_days": 2,
                    },
                    {
                        "supplier_id": "b",
                        "unit_price": 3.0,
                        "min_order_qty": 5,
                        "in_stock_qty": 50,
                        "lead_time_days": 1,
                    },
                ],
            ],
            [10, []],
        ),
        hidden=(
            [
                23,
                [
                    {
                        "supplier_id": "a",
                        "unit_price": 2.0,
                        "min_order_qty": 1,
                        "in_stock_qty": 20,
                        "lead_time_days": 2,
                    },
                    {
                        "supplier_id": "b",
                        "unit_price": 3.0,
                        "min_order_qty": 5,
                        "in_stock_qty": 50,
                        "lead_time_days": 1,
                    },
                ],
            ],
            [
                0,
                [
                    {
                        "supplier_id": "a",
                        "unit_price": 2.0,
                        "min_order_qty": 1,
                        "in_stock_qty": 20,
                        "lead_time_days": 2,
                    }
                ],
            ],
            [
                25,
                [
                    {
                        "supplier_id": "a",
                        "unit_price": 2.0,
                        "min_order_qty": 1,
                        "in_stock_qty": 20,
                        "lead_time_days": 2,
                    }
                ],
            ],
        ),
        generate=_gen_allocate,
        alternatives=(
            _alt(
                """
from operator import itemgetter

def allocate(qty: int, offers: list) -> list:
    order = sorted(offers, key=itemgetter("unit_price", "lead_time_days", "supplier_id"))
    out, left = [], qty
    for offer in order:
        if left <= 0:
            break
        n = offer["in_stock_qty"] if offer["in_stock_qty"] < left else left
        if n > 0 and n >= offer["min_order_qty"]:
            out.append([offer["supplier_id"], n])
            left -= n
    if qty <= 0 or left:
        return []
    return out
""",
                "itemgetter sort, checks at the end",
            ),
        ),
        bugs=(
            _bug(
                "ignores_moq",
                """
def allocate(qty, offers):
    if qty <= 0:
        return []
    plan, remaining = [], qty
    for o in sorted(offers, key=lambda o: (o["unit_price"], o["lead_time_days"], o["supplier_id"])):
        take = min(remaining, o["in_stock_qty"])
        if take > 0:
            plan.append([o["supplier_id"], take])
            remaining -= take
        if remaining == 0:
            break
    return plan if remaining == 0 else []
""",
                "takes amounts below a supplier's minimum order quantity",
            ),
        ),
        tags=("greedy", "constraints"),
    ),
    PyTask(
        id="py_merge_lines",
        title="Merge duplicate order lines",
        entry="merge_lines",
        signature="(lines: list[list]) -> list[list]",
        spec=(
            '"""lines is a list of [sku, qty]. Merge lines with the same sku by summing qty, '
            "keep skus in the order they first appear, and drop skus whose total is 0 or less. "
            'Return a list of [sku, qty]."""'
        ),
        reference="""
def merge_lines(lines):
    totals = {}
    for sku, qty in lines:
        totals[sku] = totals.get(sku, 0) + qty
    return [[sku, qty] for sku, qty in totals.items() if qty > 0]
""",
        examples=(
            [[["SKU-METF-500-100", 10], ["SKU-LISI-10-90", 5], ["SKU-METF-500-100", 2]]],
            [[]],
        ),
        hidden=(
            [[["B", 1], ["A", 1]]],
            [[["A", 3], ["A", -3], ["B", 2]]],
            [[["A", -1]]],
        ),
        generate=_gen_lines,
        alternatives=(
            _alt(
                """
from collections import Counter

def merge_lines(lines):
    c = Counter()
    for sku, qty in lines:
        c[sku] += qty
    return [[k, v] for k, v in c.items() if v > 0]
""",
                "Counter keeps insertion order",
            ),
        ),
        bugs=(
            _bug(
                "sorted_not_first_seen",
                """
def merge_lines(lines):
    totals = {}
    for sku, qty in lines:
        totals[sku] = totals.get(sku, 0) + qty
    return [[sku, totals[sku]] for sku in sorted(totals) if totals[sku] > 0]
""",
                "sorts by sku instead of keeping first-seen order",
            ),
        ),
        tags=("ordering",),
    ),
    PyTask(
        id="py_moving_average",
        title="Moving average of usage",
        entry="moving_average",
        signature="(xs: list[float], k: int) -> list[float]",
        spec=(
            '"""The mean of every window of k consecutive values, in order. Returns [] when '
            'there are fewer than k values. Raise ValueError when k <= 0."""'
        ),
        reference="""
def moving_average(xs, k):
    if k <= 0:
        raise ValueError("k must be positive")
    return [sum(xs[i:i + k]) / k for i in range(len(xs) - k + 1)]
""",
        examples=([[1, 2, 3, 4], 2], [[5.0], 3]),
        hidden=([[1, 2, 3], 3], [[1, 2, 3], 0], [[], 1], [[2, 4], 1]),
        generate=_gen_series,
        alternatives=(
            _alt(
                """
from collections import deque

def moving_average(xs, k):
    if k < 1:
        raise ValueError(k)
    window, total, out = deque(), 0.0, []
    for x in xs:
        window.append(x)
        total += x
        if len(window) > k:
            total -= window.popleft()
        if len(window) == k:
            out.append(total / k)
    return out
""",
                "running sum over a deque",
            ),
        ),
        bugs=(
            _bug(
                "drops_last_window",
                """
def moving_average(xs, k):
    if k <= 0:
        raise ValueError("k")
    return [sum(xs[i:i + k]) / k for i in range(len(xs) - k)]
""",
                "range stops one window short",
            ),
        ),
        tags=("off-by-one",),
    ),
    PyTask(
        id="py_reorder_point",
        title="Reorder point",
        entry="reorder_point",
        signature="(daily_usage: list[int], lead_time_days: int, z: float) -> int",
        spec=(
            '"""mean * L + z * sd * sqrt(L), rounded up to a whole unit, where mean and sd are '
            "the mean and *population* standard deviation of daily_usage and L is "
            'lead_time_days. Returns 0 for an empty history."""'
        ),
        reference="""
import math

def reorder_point(daily_usage, lead_time_days, z):
    if not daily_usage:
        return 0
    n = len(daily_usage)
    mean = sum(daily_usage) / n
    sd = math.sqrt(sum((u - mean) ** 2 for u in daily_usage) / n)
    return math.ceil(mean * lead_time_days + z * sd * math.sqrt(lead_time_days) - 1e-9)
""",
        examples=([[10, 12, 8, 10], 3, 1.65], [[], 5, 1.65]),
        hidden=([[7], 4, 2.33], [[0, 0, 0], 3, 1.65], [[5, 15], 1, 0.0]),
        generate=_gen_reorder,
        alternatives=(
            _alt(
                """
import math
import statistics

def reorder_point(daily_usage, lead_time_days, z):
    if len(daily_usage) == 0:
        return 0
    mu = statistics.fmean(daily_usage)
    sigma = statistics.pstdev(daily_usage)
    value = mu * lead_time_days + z * sigma * lead_time_days ** 0.5
    return math.ceil(round(value, 9))
""",
                "statistics.pstdev",
            ),
        ),
        bugs=(
            _bug(
                "sample_sd",
                """
import math
import statistics

def reorder_point(daily_usage, lead_time_days, z):
    if not daily_usage:
        return 0
    sd = statistics.stdev(daily_usage) if len(daily_usage) > 1 else 0.0
    mean = statistics.mean(daily_usage)
    return math.ceil(mean * lead_time_days + z * sd * math.sqrt(lead_time_days))
""",
                "sample standard deviation instead of population",
            ),
        ),
        tags=("statistics", "rounding"),
    ),
    PyTask(
        id="py_price_change_pct",
        title="Price change percentage",
        entry="price_change_pct",
        signature="(old: float, new: float) -> float | None",
        spec=(
            '"""Percentage change from old to new, rounded to 2 decimals. None when old is 0."""'
        ),
        reference="""
def price_change_pct(old, new):
    if old == 0:
        return None
    return round((new - old) / old * 100, 2)
""",
        examples=([4.85, 4.62], [0, 3.0], [100, 150]),
        hidden=([10, 10], [0.0, 0.0], [3.10, 3.25]),
        generate=_gen_pct,
        alternatives=(
            _alt(
                """
def price_change_pct(old, new):
    try:
        return round(100 * (new / old - 1), 2)
    except ZeroDivisionError:
        return None
""",
                "ratio form, catches the zero",
            ),
        ),
        bugs=(
            _bug(
                "divides_by_new",
                """
def price_change_pct(old, new):
    if not old or not new:
        return None
    return round((new - old) / new * 100, 2)
""",
                "uses the new price as the base",
            ),
        ),
        tags=("arithmetic",),
    ),
    PyTask(
        id="py_validate_po",
        title="Validate a purchase order",
        entry="validate_po",
        signature="(po: dict) -> list[str]",
        spec=(
            '"""po has formulary (list of approved skus), lines (list of {sku, qty, '
            "unit_price}) and approved_by. Return the sorted, de-duplicated error codes: "
            "'no_lines' if there are no lines; 'bad_qty' if any qty is not a positive int; "
            "'bad_price' if any unit_price <= 0; 'off_formulary' if any sku is not approved; "
            "'duplicate_sku' if a sku appears on two lines; 'unapproved' if approved_by is None "
            "or empty and the order total (sum of qty * unit_price over all lines) exceeds "
            '1000."""'
        ),
        reference="""
def validate_po(po):
    errors = set()
    lines = po["lines"]
    if not lines:
        errors.add("no_lines")
    seen = set()
    total = 0
    for line in lines:
        qty, price = line["qty"], line["unit_price"]
        if not isinstance(qty, int) or isinstance(qty, bool) or qty <= 0:
            errors.add("bad_qty")
        if price <= 0:
            errors.add("bad_price")
        if line["sku"] not in po["formulary"]:
            errors.add("off_formulary")
        if line["sku"] in seen:
            errors.add("duplicate_sku")
        seen.add(line["sku"])
        total += qty * price
    if not po["approved_by"] and total > 1000:
        errors.add("unapproved")
    return sorted(errors)
""",
        examples=(
            [
                {
                    "formulary": ["SKU-METF-500-100"],
                    "approved_by": None,
                    "lines": [{"sku": "SKU-METF-500-100", "qty": 10, "unit_price": 4.85}],
                }
            ],
            [{"formulary": [], "approved_by": "m.reyes", "lines": []}],
        ),
        hidden=(
            [
                {
                    "formulary": ["A"],
                    "approved_by": "",
                    "lines": [{"sku": "A", "qty": 300, "unit_price": 4.0}],
                }
            ],
            [
                {
                    "formulary": ["A"],
                    "approved_by": None,
                    "lines": [
                        {"sku": "A", "qty": 2.0, "unit_price": 4.0},
                        {"sku": "A", "qty": 1, "unit_price": 0},
                    ],
                }
            ],
            [
                {
                    "formulary": ["A"],
                    "approved_by": None,
                    "lines": [{"sku": "B", "qty": 1, "unit_price": 1000.01}],
                }
            ],
        ),
        generate=_gen_po,
        alternatives=(
            _alt(
                """
def validate_po(po: dict) -> list:
    lines = po.get("lines") or []
    skus = [l["sku"] for l in lines]
    checks = {
        "no_lines": not lines,
        "bad_qty": any(type(l["qty"]) is not int or l["qty"] < 1 for l in lines),
        "bad_price": any(l["unit_price"] <= 0 for l in lines),
        "off_formulary": any(s not in set(po["formulary"]) for s in skus),
        "duplicate_sku": len(set(skus)) < len(skus),
        "unapproved": (po.get("approved_by") in (None, ""))
        and sum(l["qty"] * l["unit_price"] for l in lines) > 1000,
    }
    return sorted(code for code, failed in checks.items() if failed)
""",
                "table of checks",
            ),
        ),
        bugs=(
            _bug(
                "empty_approver_ok",
                """
def validate_po(po):
    errors = []
    if not po["lines"]:
        errors.append("no_lines")
    skus = [l["sku"] for l in po["lines"]]
    if any(not isinstance(l["qty"], int) or l["qty"] <= 0 for l in po["lines"]):
        errors.append("bad_qty")
    if any(l["unit_price"] <= 0 for l in po["lines"]):
        errors.append("bad_price")
    if any(s not in po["formulary"] for s in skus):
        errors.append("off_formulary")
    if len(set(skus)) != len(skus):
        errors.append("duplicate_sku")
    total = sum(l["qty"] * l["unit_price"] for l in po["lines"])
    if po["approved_by"] is None and total > 1000:
        errors.append("unapproved")
    return sorted(errors)
""",
                "an empty approver string counts as approved",
            ),
        ),
        tags=("validation", "compliance"),
    ),
    PyTask(
        id="py_budget_pick",
        title="Best value within a budget",
        entry="budget_pick",
        signature="(items: list[list], budget: int) -> int",
        spec=(
            '"""items is a list of [sku, cost, value] with integer cost and value. Choose a '
            "subset whose total cost is at most budget and return the largest total value "
            'possible (each item at most once)."""'
        ),
        reference="""
def budget_pick(items, budget):
    best = [0] * (budget + 1)
    for _, cost, value in items:
        for b in range(budget, cost - 1, -1):
            if best[b - cost] + value > best[b]:
                best[b] = best[b - cost] + value
    return best[budget] if budget >= 0 else 0
""",
        examples=([[["A", 10, 60], ["B", 20, 100], ["C", 30, 120]], 50], [[], 10]),
        hidden=(
            [[["A", 5, 10]], 4],
            [[["A", 1, 1], ["B", 1, 1]], 0],
            [[["A", 6, 30], ["B", 3, 14], ["C", 4, 16], ["D", 2, 9]], 10],
        ),
        generate=_gen_knapsack,
        alternatives=(
            _alt(
                """
from functools import lru_cache

def budget_pick(items, budget):
    costs = [c for _, c, _ in items]
    values = [v for _, _, v in items]

    @lru_cache(maxsize=None)
    def go(i, left):
        if i == len(items):
            return 0
        skip = go(i + 1, left)
        if costs[i] <= left:
            return max(skip, values[i] + go(i + 1, left - costs[i]))
        return skip

    return go(0, budget)
""",
                "memoised recursion",
            ),
        ),
        bugs=(
            _bug(
                "greedy_ratio",
                """
def budget_pick(items, budget):
    total = 0
    for _, cost, value in sorted(items, key=lambda it: it[2] / max(it[1], 1), reverse=True):
        if cost <= budget:
            budget -= cost
            total += value
    return total
""",
                "greedy by value per cost is not optimal",
            ),
        ),
        tags=("optimisation",),
    ),
)

PY_BY_ID = {t.id: t for t in PY_TASKS}


def differential_cases(task: PyTask, seed: int, n: int) -> list[Args]:
    from evalkit.hashing import rng

    r = rng(seed, "exec-sandbox/py", task.id)
    return [task.generate(r) for _ in range(n)]
