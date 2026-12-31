"""Category ``po_extraction``: extract a typed purchase order from a document.

Mirrors ``agents/po_extractor``. Answer type: STRUCTURED. Documents carry a
realistic contact block (name, email, phone, ship-to address, DEA number) that
is *not* part of the answer — it is PII the build pipeline must scrub, which
proves scrubbing never corrupts an oracle.

Difficulty ladder: a clean labelled form → a free-text email with varied date
formats → a tabular document with a cancelled line to exclude and a grand
total that must be computed (lines + shipping).
"""

from __future__ import annotations

import random
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from evalkit.schemas import AnswerType, Difficulty, Expected
from golden_dataset.generators.base import (
    VENDORS,
    GeneratedCase,
    address,
    dea_number,
    money,
    person,
    phone,
    sku,
)

ANSWER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "po_number": {"type": "string"},
        "order_date": {"type": "string", "description": "ISO 8601 date, YYYY-MM-DD"},
        "vendor": {"type": "string"},
        "currency": {"type": "string", "description": "ISO 4217 code"},
        "line_items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "sku": {"type": "string"},
                    "quantity": {"type": "integer"},
                    "unit_price": {"type": "number"},
                },
                "required": ["sku", "quantity", "unit_price"],
                "additionalProperties": False,
            },
        },
        "total": {"type": "number"},
    },
    "required": ["po_number", "order_date", "vendor", "currency", "line_items", "total"],
    "additionalProperties": False,
}

INSTRUCTION = (
    "Extract the purchase order as JSON with fields po_number, order_date (YYYY-MM-DD), "
    "vendor, currency (ISO 4217 code), line_items (sku, quantity, unit_price) and total. "
    "Exclude cancelled lines. total is the grand total payable, including shipping and "
    "excluding cancelled lines."
)
ITEMS = (
    "Amoxicillin 500 mg caps, 100ct",
    "Ceftriaxone 1 g vial, 10ct",
    "Insulin glargine pen, 5ct",
    "Lisinopril 10 mg tabs, 90ct",
    "Enoxaparin 40 mg syringe, 10ct",
    "Ondansetron 4 mg ODT, 30ct",
    "Heparin 5,000 u/mL vial, 25ct",
    "Atorvastatin 40 mg tabs, 90ct",
)
CURRENCIES = (("USD", "$"), ("USD", "US$"), ("EUR", "€"), ("GBP", "£"))


def _date_text(r: random.Random, d: date, difficulty: Difficulty) -> str:
    if difficulty is Difficulty.EASY:
        return d.isoformat()
    formats = ["%B %-d, %Y", "%d-%b-%Y", "%Y/%m/%d", "%-d %B %Y"]
    if difficulty is Difficulty.HARD:
        return f"{d.strftime('%m/%d/%Y')} (MM/DD/YYYY)"
    return d.strftime(r.choice(formats))


def _lines(r: random.Random, n: int) -> list[dict[str, Any]]:
    chosen = r.sample(ITEMS, n)
    out = []
    for desc in chosen:
        price = Decimal(r.randint(250, 95000)) / 100
        out.append({"sku": sku(r), "desc": desc, "quantity": r.randint(1, 48), "unit_price": price})
    return out


class POExtractionGenerator:
    category = "po_extraction"

    def generate(self, difficulty: Difficulty, r: random.Random) -> GeneratedCase:
        vendor = r.choice(VENDORS)
        po_number = f"PO-{r.randint(2025, 2026)}-{r.randint(1, 999999):06d}"
        order_date = date(2026, 1, 1) + timedelta(days=r.randint(0, 330))
        currency, symbol = r.choice(CURRENCIES[:1] if difficulty is Difficulty.EASY else CURRENCIES)
        name, email = person(r)
        contact = (
            f"Contact: {name}, {email}, {phone(r)}\nShip to: {address(r)}\n"
            f"Buyer DEA #: {dea_number(r, name.split()[-1])}"
        )
        n = {
            Difficulty.EASY: r.randint(1, 2),
            Difficulty.MEDIUM: r.randint(2, 4),
            Difficulty.HARD: r.randint(3, 5),
        }[difficulty]
        lines = _lines(r, n)
        cancelled_idx = r.randrange(len(lines)) if difficulty is Difficulty.HARD else None
        shipping = (
            Decimal(r.choice((0, 1500, 2495, 4999))) / 100
            if difficulty is not Difficulty.EASY
            else Decimal(0)
        )
        kept = [ln for i, ln in enumerate(lines) if i != cancelled_idx]
        subtotal = sum((ln["quantity"] * ln["unit_price"] for ln in kept), Decimal(0))
        total = subtotal + shipping
        date_text = _date_text(r, order_date, difficulty)

        if difficulty is Difficulty.EASY:
            body = "\n".join(
                f"  SKU {ln['sku']} | {ln['desc']} | qty {ln['quantity']} | unit "
                f"{symbol}{money(ln['unit_price'])}"
                for ln in lines
            )
            doc = (
                f"PURCHASE ORDER\nPO Number: {po_number}\nDate: {date_text}\n"
                f"Vendor: {vendor}\n{contact}\nLines:\n{body}\n"
                f"Total: {symbol}{money(total)}"
            )
            tags: list[str] = []
        elif difficulty is Difficulty.MEDIUM:
            parts = [
                f"{ln['quantity']} x {ln['desc']} (item {ln['sku']}) at "
                f"{symbol}{money(ln['unit_price'])} each"
                for ln in lines
            ]
            doc = (
                f"Subject: Order {po_number}\n\nHello {vendor} team,\n\nPlease process our "
                f"order dated {date_text}: " + "; ".join(parts) + f". Shipping is "
                f"{symbol}{money(shipping)}, for a total of {symbol}{money(total)} "
                f"({currency}).\n\n{contact}\n\nThanks!"
            )
            tags = ["free_text", "date_format"]
        else:
            rows = []
            for i, ln in enumerate(lines):
                status = "CANCELLED" if i == cancelled_idx else "open"
                rows.append(
                    f"| {ln['sku']} | {ln['desc']} | {ln['quantity']} | "
                    f"{money(ln['unit_price'])} | {status} |"
                )
            doc = (
                f"Vendor: {vendor}    Order ref: {po_number}    Placed: {date_text}\n"
                f"Currency: {currency}\n\n| Item | Description | Qty | Unit price | Status |\n"
                f"|---|---|---|---|---|\n"
                + "\n".join(rows)
                + f"\n\nShipping & handling: {money(shipping)}\n(Grand total not shown.)\n\n"
                f"{contact}"
            )
            tags = ["cancelled_line", "computed_total", "table"]

        answer = {
            "po_number": po_number,
            "order_date": order_date.isoformat(),
            "vendor": vendor,
            "currency": currency,
            "line_items": [
                {
                    "sku": ln["sku"],
                    "quantity": ln["quantity"],
                    "unit_price": float(ln["unit_price"]),
                }
                for ln in kept
            ],
            "total": float(total),
        }
        return GeneratedCase(
            input=f"{INSTRUCTION}\n\n---\n{doc}\n---",
            expected=Expected(answer_type=AnswerType.STRUCTURED, answer=answer, tolerance=0.005),
            context={"answer_schema": ANSWER_SCHEMA},
            tags=tuple(sorted({*tags, "contains_pii"})),
        )
