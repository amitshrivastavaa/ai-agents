"""Category ``ndc``: convert 10-digit NDCs to the 11-digit 5-4-2 billing format.

The FDA 10-digit National Drug Code comes in three segment layouts (4-4-2,
5-3-2, 5-4-1); billing systems require 11 digits (5-4-2), formed by
left-padding the short segment with a zero. Answer type: EXACT, with the
hyphenated and unhyphenated forms of the *same* code both accepted unless the
question demands one.
"""

from __future__ import annotations

import random

from evalkit.schemas import AnswerType, Difficulty, Expected
from golden_dataset.generators.base import GeneratedCase

LAYOUTS = ("4-4-2", "5-3-2", "5-4-1")
PRODUCTS = (
    ("metformin 500 mg tablets", ("bottle of 100", "bottle of 500", "bottle of 1000")),
    ("lisinopril 10 mg tablets", ("bottle of 30", "bottle of 90", "unit-dose pack of 100")),
    ("amoxicillin 250 mg/5 mL suspension", ("100 mL bottle", "150 mL bottle")),
    ("heparin 5,000 units/mL injection", ("1 mL vial, carton of 25", "10 mL vial")),
    ("ondansetron 4 mg ODT", ("blister pack of 30", "bottle of 100")),
)


def _digits(r: random.Random, n: int) -> str:
    return "".join(str(r.randint(0, 9)) for _ in range(n))


def make_ndc(r: random.Random, layout: str) -> tuple[str, str]:
    """Return (10-digit hyphenated NDC, 11-digit hyphenated NDC)."""
    a, b, c = (int(x) for x in layout.split("-"))
    seg = [_digits(r, a), _digits(r, b), _digits(r, c)]
    ten = "-".join(seg)
    eleven = "-".join((seg[0].zfill(5), seg[1].zfill(4), seg[2].zfill(2)))
    return ten, eleven


class NDCGenerator:
    category = "ndc"

    def generate(self, difficulty: Difficulty, r: random.Random) -> GeneratedCase:
        layout = r.choice(LAYOUTS)
        ten, eleven = make_ndc(r, layout)
        bare = eleven.replace("-", "")
        tags = [f"layout_{layout.replace('-', '')}"]

        if difficulty is Difficulty.EASY:
            question = (
                f"Convert the 10-digit NDC {ten} (a {layout} layout) to the 11-digit 5-4-2 "
                "billing format. Answer with the 11-digit NDC using hyphens (#####-####-##)."
            )
            expected = Expected(answer_type=AnswerType.EXACT, answer=eleven, acceptable=[bare])
        elif difficulty is Difficulty.MEDIUM:
            question = (
                f"A label shows NDC {ten}. Give the equivalent 11-digit NDC in 5-4-2 format "
                "with hyphens (#####-####-##)."
            )
            expected = Expected(answer_type=AnswerType.EXACT, answer=eleven, acceptable=[bare])
            tags.append("infer_layout")
        else:
            product, packages = r.choice(PRODUCTS)
            # Packages of one product share labeler + product code; only the
            # package segment differs (as on real labels).
            a, b, c = (int(x) for x in layout.split("-"))
            labeler, prod = _digits(r, a), _digits(r, b)
            codes = r.sample(range(10**c), len(packages))
            entries: list[tuple[str, str, str]] = []
            for pkg, code in zip(packages, codes, strict=True):
                pkg_seg = str(code).zfill(c)
                entries.append(
                    (
                        pkg,
                        f"{labeler}-{prod}-{pkg_seg}",
                        f"{labeler.zfill(5)}-{prod.zfill(4)}-{pkg_seg.zfill(2)}",
                    )
                )
            target_pkg, ten, eleven = r.choice(entries)
            bare = eleven.replace("-", "")
            listing = "\n".join(f"  - {pkg}: NDC {t}" for pkg, t, _ in entries)
            lot = f"{r.choice('ABCDEFGHJK')}{r.randint(1000, 9999)}"
            question = (
                f"Package insert excerpt for {product} (lot {lot}, store at 20-25 C):\n"
                f"{listing}\n\nWhat is the 11-digit billing NDC for the {target_pkg}? Answer "
                "with 11 digits and no hyphens."
            )
            expected = Expected(answer_type=AnswerType.EXACT, answer=bare)
            tags += ["distractors", "no_hyphens"]
        return GeneratedCase(
            input=question, expected=expected, context={"layout": layout}, tags=tuple(sorted(tags))
        )
