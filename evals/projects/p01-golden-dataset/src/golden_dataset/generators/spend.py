"""Category ``spend``: analytics over a purchase-history table.

Mirrors ``agents/spend_analyzer``. Easy and medium questions are NUMERIC
(totals, month-over-month change); hard questions ask for the SET of
suppliers above a concentration threshold. Hard cases are rejection-sampled
so no supplier's share lies within one percentage point of the threshold — a
correct method must never be one rounding step from the wrong answer.
Percentage changes that are exact rounding ties are resampled, so numeric
tolerances can be half a unit of the requested precision.
"""

from __future__ import annotations

import random
from collections import defaultdict
from decimal import Decimal

from evalkit.schemas import AnswerType, Difficulty, Expected
from golden_dataset.generators.base import CATEGORIES, VENDORS, GeneratedCase, round_half_up
from golden_dataset.generators.dosage import half_unit, is_rounding_tie

MONTHS = ("2026-01", "2026-02", "2026-03", "2026-04", "2026-05", "2026-06")

Row = tuple[str, str, str, Decimal]  # month, supplier, category, amount


def _table(r: random.Random, n_rows: int, suppliers: list[str], cats: list[str]) -> list[Row]:
    rows = [
        (
            r.choice(MONTHS),
            r.choice(suppliers),
            r.choice(cats),
            Decimal(r.randint(5000, 2500000)) / 100,
        )
        for _ in range(n_rows)
    ]
    return sorted(rows)


def _render(rows: list[Row]) -> str:
    return "month,supplier,category,amount_usd\n" + "\n".join(
        f"{m},{s},{c},{a:.2f}" for m, s, c, a in rows
    )


class SpendGenerator:
    category = "spend"

    def generate(self, difficulty: Difficulty, r: random.Random) -> GeneratedCase:
        if difficulty is Difficulty.EASY:
            suppliers = r.sample(VENDORS, 3)
            rows = _table(r, r.randint(6, 10), suppliers, r.sample(CATEGORIES, 2))
            target = r.choice(sorted({s for _, s, _, _ in rows}))
            answer = sum((a for _, s, _, a in rows if s == target), Decimal(0))
            q = (
                f"Using the purchase history below, what is the total amount spent with "
                f"{target} across all months and categories? Answer in USD rounded to 2 "
                "decimal places, as a number."
            )
            return GeneratedCase(
                input=f"{q}\n\n{_render(rows)}",
                expected=Expected(
                    answer_type=AnswerType.NUMERIC, answer=float(answer), tolerance=half_unit(2)
                ),
                tags=("aggregation",),
            )

        if difficulty is Difficulty.MEDIUM:
            for _ in range(500):
                suppliers = r.sample(VENDORS, 4)
                cats = r.sample(CATEGORIES, 3)
                rows = _table(r, r.randint(14, 22), suppliers, cats)
                cat = r.choice(cats)
                m1, m2 = sorted(r.sample(MONTHS, 2))
                by_month: dict[str, Decimal] = defaultdict(Decimal)
                for m, _, c, a in rows:
                    if c == cat:
                        by_month[m] += a
                if by_month[m1] > 0 and by_month[m2] > 0:
                    change = (by_month[m2] - by_month[m1]) / by_month[m1] * 100
                    if not is_rounding_tie(change, 1):
                        break
            else:  # pragma: no cover - a valid table is found within a few draws
                raise RuntimeError("could not generate a medium spend scenario")
            answer = round_half_up(change, 1)
            q = (
                f"Using the purchase history below, by what percentage did {cat} spend change "
                f"from {m1} to {m2}? Compute (spend in {m2} - spend in {m1}) / spend in {m1} x "
                "100. Answer as a number rounded to 1 decimal place (negative for a decrease)."
            )
            return GeneratedCase(
                input=f"{q}\n\n{_render(rows)}",
                expected=Expected(
                    answer_type=AnswerType.NUMERIC, answer=float(answer), tolerance=half_unit(1)
                ),
                tags=("period_comparison", "percentage"),
            )

        threshold = r.choice((20, 25, 30))
        for _ in range(1000):
            suppliers = r.sample(VENDORS, 5)
            cats = r.sample(CATEGORIES, 3)
            rows = _table(r, r.randint(24, 34), suppliers, cats)
            cat = r.choice(cats)
            q1 = [(s, a) for m, s, c, a in rows if c == cat and m <= "2026-03"]
            total = sum((a for _, a in q1), Decimal(0))
            if total == 0:
                continue
            share: dict[str, Decimal] = defaultdict(Decimal)
            for s, a in q1:
                share[s] += a / total * 100
            if all(abs(v - threshold) >= 1 for v in share.values()):
                break
        else:  # pragma: no cover - a valid table is found within a few draws
            raise RuntimeError("could not generate a hard spend scenario")
        winners = sorted(s for s, v in share.items() if v > threshold)
        q = (
            f"Using the purchase history below, which suppliers each account for more than "
            f"{threshold}% of {cat} spend in Q1 2026 (January-March)? Answer with a JSON "
            "array of supplier names (an empty array if none)."
        )
        return GeneratedCase(
            input=f"{q}\n\n{_render(rows)}",
            expected=Expected(answer_type=AnswerType.SET, answer=winners),
            tags=("concentration", "filtering"),
        )
