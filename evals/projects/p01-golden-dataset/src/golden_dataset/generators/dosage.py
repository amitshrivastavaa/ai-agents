"""Category ``dosage``: weight-based dose and volume calculations.

Answer type: NUMERIC. Every convention that could make the answer ambiguous
(unit conversion factor, dosing interval, rounding rule) is stated in the
question, and the oracle is computed in :class:`~decimal.Decimal` with
round-half-up so it does not inherit binary floating-point error.

Scenarios whose exact value is a rounding tie (e.g. 8.125 to 2 places) are
resampled, so round-half-up and round-half-even always agree. That lets the
tolerance be half a unit in the last requested place: any correctly rounded
answer (or the unrounded value) passes, while a truncated or mis-rounded
answer, one full step away, fails.
"""

from __future__ import annotations

import random
from decimal import ROUND_FLOOR, Decimal

from evalkit.schemas import AnswerType, Difficulty, Expected
from golden_dataset.generators.base import GeneratedCase, round_half_up

# (drug, mg/kg per dose range, available concentration mg/mL, max single dose mg)
DRUGS = (
    ("vancomycin", (Decimal("10"), Decimal("20")), Decimal("50"), Decimal("2000")),
    ("cefazolin", (Decimal("20"), Decimal("30")), Decimal("100"), Decimal("2000")),
    ("gentamicin", (Decimal("1.5"), Decimal("2.5")), Decimal("40"), Decimal("160")),
    ("acetaminophen", (Decimal("10"), Decimal("15")), Decimal("10"), Decimal("1000")),
    ("ibuprofen", (Decimal("5"), Decimal("10")), Decimal("20"), Decimal("400")),
    ("ondansetron", (Decimal("0.1"), Decimal("0.15")), Decimal("2"), Decimal("4")),
    ("morphine", (Decimal("0.05"), Decimal("0.1")), Decimal("1"), Decimal("4")),
    ("ceftriaxone", (Decimal("50"), Decimal("75")), Decimal("100"), Decimal("2000")),
)
LB_PER_KG = Decimal("2.2")


def _dose_per_kg(r: random.Random, lo: Decimal, hi: Decimal) -> Decimal:
    steps = int((hi - lo) / (lo / 10)) or 1
    return lo + (lo / 10) * r.randint(0, steps)


def is_rounding_tie(value: Decimal, places: int) -> bool:
    """True when ``value`` lies exactly halfway between two ``places``-decimal numbers."""
    scaled = value.scaleb(places)
    return scaled - scaled.to_integral_value(rounding=ROUND_FLOOR) == Decimal("0.5")


def half_unit(places: int) -> float:
    return float(Decimal(5).scaleb(-places - 1))


class DosageGenerator:
    category = "dosage"

    def generate(self, difficulty: Difficulty, r: random.Random) -> GeneratedCase:
        for _ in range(100):
            case, exact, places = self._attempt(difficulty, r)
            if not is_rounding_tie(exact, places):
                return case
        raise RuntimeError("could not generate a non-tie dosage scenario")  # pragma: no cover

    def _attempt(
        self, difficulty: Difficulty, r: random.Random
    ) -> tuple[GeneratedCase, Decimal, int]:
        drug, (lo, hi), conc, max_dose = r.choice(DRUGS)
        per_kg = _dose_per_kg(r, lo, hi)
        tags: list[str] = []

        if difficulty is Difficulty.EASY:
            weight = Decimal(r.randint(80, 1100)) / 10  # 8.0 – 110.0 kg
            exact = per_kg * weight
            answer = round_half_up(exact, 1)
            question = (
                f"A patient weighing {weight} kg is ordered {drug} {per_kg} mg/kg as a single "
                "dose. What is the dose in mg? Round only the final answer to 1 decimal place."
            )
            places = 1
        elif difficulty is Difficulty.MEDIUM:
            weight = Decimal(r.randint(80, 1100)) / 10
            exact = per_kg * weight / conc
            answer = round_half_up(exact, 2)
            question = (
                f"A patient weighing {weight} kg is ordered {drug} {per_kg} mg/kg as a single "
                f"dose. The available solution is {conc} mg/mL. How many mL should be "
                "administered? Do not round intermediate values; round only the final "
                "answer to 2 decimal places."
            )
            places = 2
            tags.append("volume")
        else:
            weight_lb = Decimal(r.randint(20, 300))
            doses_per_day = r.choice((2, 3, 4))
            interval = 24 // doses_per_day
            daily_per_kg = per_kg * doses_per_day
            per_dose = daily_per_kg * (weight_lb / LB_PER_KG) / doses_per_day
            capped = min(per_dose, max_dose)
            exact = capped / conc
            answer = round_half_up(exact, 2)
            question = (
                f"A patient weighs {weight_lb} lb (use 1 kg = 2.2 lb). {drug.capitalize()} is "
                f"ordered at {daily_per_kg} mg/kg/day, divided every {interval} hours "
                f"({doses_per_day} equal doses per day), with a maximum single dose of "
                f"{max_dose} mg. The available solution is {conc} mg/mL. How many mL should be "
                "given per dose? Do not round intermediate values; round only the final "
                "answer to 2 decimal places."
            )
            places = 2
            tags += ["unit_conversion", "divided_dose"]
            if per_dose > max_dose:
                tags.append("max_dose_cap")

        case = GeneratedCase(
            input=question,
            expected=Expected(
                answer_type=AnswerType.NUMERIC,
                answer=float(answer),
                tolerance=half_unit(places),
            ),
            context={"units": "mL" if places == 2 else "mg"},
            tags=tuple(sorted(tags)),
        )
        return case, exact, places
