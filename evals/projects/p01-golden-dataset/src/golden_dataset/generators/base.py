"""Generator protocol and shared synthetic vocabularies.

Every generator is a pure function of ``(difficulty, random.Random)``: given
the same seeded RNG it produces the same case, so the dataset is reproducible
byte for byte. Each generated case carries a *programmatic oracle* computed
from the same structured scenario that is rendered into the prompt — the
answer is derived, never hand-typed.

All people, organisations, contact details and addresses are fictional:
emails use reserved ``.example`` domains (RFC 2606) and phone numbers use the
reserved 555-01xx range. They are nonetheless *PII-shaped*, which is what
lets the PII scrubber be exercised end to end.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Protocol

from evalkit.schemas import Difficulty, Expected

GENERATOR_VERSION = "1.0.0"


@dataclass(frozen=True, slots=True)
class GeneratedCase:
    input: str
    expected: Expected
    context: dict[str, Any] = field(default_factory=dict)
    tags: tuple[str, ...] = ()


class Generator(Protocol):
    category: str

    def generate(self, difficulty: Difficulty, r: random.Random) -> GeneratedCase: ...


def round_half_up(value: Decimal | float | int, places: int) -> Decimal:
    q = Decimal(1).scaleb(-places)
    return Decimal(str(value)).quantize(q, rounding=ROUND_HALF_UP)


def money(value: Decimal) -> str:
    return f"{value:,.2f}"


FIRST_NAMES = (
    "Dana",
    "Priya",
    "Marcus",
    "Elena",
    "Tomás",
    "Aiko",
    "Kwame",
    "Sofia",
    "Liam",
    "Noor",
    "Grace",
    "Mateo",
    "Hannah",
    "Ravi",
    "Chloe",
    "Diego",
    "Amara",
    "Jonas",
    "Leila",
    "Owen",
)
LAST_NAMES = (
    "Whitfield",
    "Raman",
    "Okafor",
    "Lindqvist",
    "Moreau",
    "Tanaka",
    "Mensah",
    "Costa",
    "Brennan",
    "Haddad",
    "Novak",
    "Ferreira",
    "Kowalski",
    "Iyer",
    "Dubois",
    "Alvarez",
    "Nakamura",
    "Osei",
    "Petrov",
    "Sullivan",
)
STREETS = (
    "Maple",
    "Harbor",
    "Cedar",
    "Lakeview",
    "Industrial",
    "Commerce",
    "Willow",
    "Granite",
    "Riverside",
    "Summit",
    "Juniper",
    "Foundry",
)
STREET_SUFFIXES = ("Street", "Avenue", "Road", "Boulevard", "Drive", "Lane", "Way", "Parkway")
CITIES = (
    ("Springfield", "IL", "627"),
    ("Riverton", "WY", "825"),
    ("Fairview", "OR", "970"),
    ("Georgetown", "TX", "786"),
    ("Madison", "WI", "537"),
    ("Clinton", "NC", "283"),
    ("Franklin", "TN", "370"),
    ("Salem", "MA", "019"),
)
VENDORS = (
    "Northwind Pharma Supply",
    "Bluepeak Medical Distributors",
    "Cardinal Ridge Wholesale",
    "Meridian Rx Logistics",
    "Harborline Pharmaceuticals",
    "Sterling Health Partners",
    "Evergreen Specialty Pharmacy",
    "Summit Biologics Supply",
)
CATEGORIES = (
    "Oncology",
    "Cardiology",
    "Anti-infectives",
    "Analgesics",
    "Endocrinology",
    "Vaccines",
)


def person(r: random.Random) -> tuple[str, str]:
    """A fictional (full name, email) pair."""
    first, last = r.choice(FIRST_NAMES), r.choice(LAST_NAMES)
    domain = (
        r.choice(("pharmacy", "health", "rx", "clinic"))
        + "-"
        + r.choice(("north", "lake", "metro", "valley"))
        + ".example"
    )
    ascii_first = first.encode("ascii", "ignore").decode() or "user"
    return f"{first} {last}", f"{ascii_first.lower()}.{last.lower()}@{domain}"


def phone(r: random.Random) -> str:
    """A fictional NANP number in the reserved 555-0100..0199 range."""
    area = r.choice(("312", "415", "617", "702", "214", "503", "919", "608"))
    line = f"01{r.randint(0, 99):02d}"
    fmt = r.choice(("({a}) 555-{l}", "{a}-555-{l}", "{a}.555.{l}", "+1 {a} 555 {l}"))
    return fmt.format(a=area, l=line)


def address(r: random.Random) -> str:
    city, state, zip3 = r.choice(CITIES)
    return (
        f"{r.randint(10, 9899)} {r.choice(STREETS)} {r.choice(STREET_SUFFIXES)}, "
        f"{city}, {state} {zip3}{r.randint(10, 99)}"
    )


def dea_number(r: random.Random, surname: str) -> str:
    """A checksum-valid, fictional DEA registration number."""
    first = r.choice("ABFGM")
    second = surname[0].upper()
    d = [r.randint(0, 9) for _ in range(6)]
    check = (d[0] + d[2] + d[4] + 2 * (d[1] + d[3] + d[5])) % 10
    return f"{first}{second}{''.join(map(str, d))}{check}"


def sku(r: random.Random) -> str:
    return f"SKU-{r.randint(10000, 99999)}"
