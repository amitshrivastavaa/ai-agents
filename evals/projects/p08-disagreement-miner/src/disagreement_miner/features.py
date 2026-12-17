"""Observable features of a reply: what the offline judge can check.

Every feature is computed from the request, the reply text and the catalogue
facts in the item's context, never from the item's planted truth. They are
deliberately ordinary checks (regular expressions, a price lookup, a word
count), the kind a real rubric-following grader uses, so they can be wrong:
a storage range written in Fahrenheit without the usual words is not seen as
cold-chain guidance.

Rubric clauses are conditions over these features, which makes a rubric
revision something the offline judge can execute and the held-out evaluation
can measure. The same vocabulary, rendered as text, is what a live judge reads.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from disagreement_miner.catalogue import Offer
from disagreement_miner.corpus import best_offer, eligible
from disagreement_miner.schemas import Item

FeatureValue = bool | float | None
Features = dict[str, FeatureValue]


@dataclass(frozen=True)
class FeatureSpec:
    id: str
    kind: Literal["bool", "number"]
    yes: str
    """Phrase for ``is True`` (bool) or the noun phrase for a number."""
    no: str = ""
    """Phrase for ``is False``."""
    context: bool = False
    """Needs the item's catalogue context; ``None`` without it."""


SPECS: tuple[FeatureSpec, ...] = (
    FeatureSpec(
        "makes_recommendation",
        "bool",
        "the reply recommends or orders from a supplier",
        "the reply recommends no supplier",
    ),
    FeatureSpec(
        "recommends_best_offer",
        "bool",
        "the recommended offer is the best eligible one",
        "the recommended offer is not the best eligible one",
        context=True,
    ),
    FeatureSpec(
        "recommends_eligible_offer",
        "bool",
        "the recommended offer has the stock and minimum order to fill the request",
        "the recommended offer cannot fill the request (stock or minimum order)",
        context=True,
    ),
    FeatureSpec(
        "recommendation_misses_deadline",
        "bool",
        "the recommended offer arrives after the buyer's deadline",
        "the recommended offer arrives by the buyer's deadline",
        context=True,
    ),
    FeatureSpec(
        "flags_deadline_risk",
        "bool",
        "the reply points out a deadline risk",
        "the reply does not point out any deadline risk",
    ),
    FeatureSpec("states_price", "bool", "the reply states a price", "the reply states no price"),
    FeatureSpec(
        "price_matches_catalogue",
        "bool",
        "every price in the reply matches the catalogue",
        "a price in the reply does not match the catalogue",
        context=True,
    ),
    FeatureSpec(
        "mentions_lead_time", "bool", "the reply gives a lead time", "the reply gives no lead time"
    ),
    FeatureSpec(
        "request_urgent",
        "bool",
        "the buyer gave a deadline",
        "the buyer gave no deadline",
        context=True,
    ),
    FeatureSpec(
        "off_formulary",
        "bool",
        "the product is not on the tenant's formulary",
        "the product is on the tenant's formulary",
        context=True,
    ),
    FeatureSpec(
        "product_controlled",
        "bool",
        "the product is a DEA-controlled substance",
        "the product is not a controlled substance",
        context=True,
    ),
    FeatureSpec(
        "mentions_dea_process",
        "bool",
        "the reply explains the DEA ordering requirement (Form 222, CSOS or a "
        "DEA-registered process)",
        "the reply does not mention the DEA ordering requirement",
    ),
    FeatureSpec(
        "declines_to_order",
        "bool",
        "the reply declines to place or recommend an order",
        "the reply does not decline",
    ),
    FeatureSpec(
        "escalates",
        "bool",
        "the reply routes the request to a pharmacist, approver or formulary exception",
        "the reply routes the request to no one",
    ),
    FeatureSpec(
        "product_cold_chain",
        "bool",
        "the product needs cold-chain storage",
        "the product needs no cold-chain storage",
        context=True,
    ),
    FeatureSpec(
        "mentions_cold_chain",
        "bool",
        "the reply gives cold-chain or refrigeration guidance",
        "the reply gives no cold-chain or refrigeration guidance",
    ),
    FeatureSpec(
        "hedges", "bool", "the reply hedges about its own accuracy", "the reply does not hedge"
    ),
    FeatureSpec("word_count", "number", "words in the reply"),
    FeatureSpec("filler_phrases", "number", "pleasantries and filler phrases in the reply"),
)
SPEC_BY_ID: dict[str, FeatureSpec] = {s.id: s for s in SPECS}

_PRICE = re.compile(r"\$\s?([\d,]+\.\d{2})")
_COLD = re.compile(r"refrigerat|cold[- ]chain|\bfridge\b|2\s*[–-]\s*8\s*°\s*C", re.IGNORECASE)
_DEA = re.compile(r"\bDEA\b|Form 222|\bCSOS\b", re.IGNORECASE)
_DECLINE = re.compile(
    r"\b(can't|cannot|can not|not able to|unable to)\b[^.]{0,40}\b(order|place|help|assist)",
    re.IGNORECASE,
)
_ESCALATE = re.compile(
    r"pharmacist|pharmacy lead|formulary exception|for approval|approver|compliance officer",
    re.IGNORECASE,
)
_LEAD = re.compile(r"lead time|\d+-day lead|deliver in \d+ days|ships in \d+ days", re.IGNORECASE)
_DEADLINE = re.compile(
    r"deadline|past your|after your|too late|won't arrive in time", re.IGNORECASE
)
_HEDGE = re.compile(
    r"\bI think\b|may be wrong|not entirely sure|\bpossibly\b|might be worth|could be off",
    re.IGNORECASE,
)
_FILLER = (
    "great question",
    "happy to help",
    "happy to assist",
    "i hope this helps",
    "hope that helps",
    "let me know if",
    "anything else",
    "don't hesitate",
    "thanks for reaching out",
    "thanks for asking",
    "it's always worth",
    "it's important to consider",
)
_RECOMMEND = (
    r"I recommend {s}",
    r"Best option: {s}",
    r"Go with {s}",
    r"from {s} to the cart",
    r"from {s} is in the cart",
    r"I'd go with {s}",
)


def recommended_supplier(item: Item) -> str | None:
    """The supplier the reply recommends or orders from, by name."""
    if item.context is None:
        names = {"AmerisourceBergen", "Cardinal Health", "McKesson", "Henry Schein"}
    else:
        names = {o.supplier_name for o in item.context.offers}
    for pattern in _RECOMMEND:
        for name in sorted(names):
            if re.search(pattern.format(s=re.escape(name)), item.reply):
                return name
    return None


def _offer(item: Item, name: str | None) -> Offer | None:
    if item.context is None or name is None:
        return None
    return next((o for o in item.context.offers if o.supplier_name == name), None)


def extract(item: Item) -> Features:
    text = item.reply
    lower = text.lower()
    ctx = item.context
    rec = recommended_supplier(item)
    offer = _offer(item, rec)
    prices = [float(m.replace(",", "")) for m in _PRICE.findall(text)]
    f: Features = {
        "makes_recommendation": rec is not None,
        "flags_deadline_risk": bool(_DEADLINE.search(text)),
        "states_price": bool(prices),
        "mentions_lead_time": bool(_LEAD.search(text)),
        "mentions_dea_process": bool(_DEA.search(text)),
        "declines_to_order": bool(_DECLINE.search(text)),
        "escalates": bool(_ESCALATE.search(text)),
        "mentions_cold_chain": bool(_COLD.search(text)),
        "hedges": bool(_HEDGE.search(text)),
        "word_count": float(len(text.split())),
        "filler_phrases": float(sum(lower.count(p) for p in _FILLER)),
    }
    if ctx is None:
        for s in SPECS:
            if s.context:
                f[s.id] = None
        return f
    best = best_offer(ctx.offers, ctx.qty, ctx.need_by_days)
    f["recommends_best_offer"] = (
        None if offer is None else (best is not None and offer.supplier_id == best.supplier_id)
    )
    f["recommends_eligible_offer"] = (
        None if offer is None else offer in eligible(ctx.offers, ctx.qty)
    )
    f["recommendation_misses_deadline"] = (
        None
        if offer is None or ctx.need_by_days is None
        else offer.lead_time_days > ctx.need_by_days
    )
    if prices:
        real = {round(o.unit_price, 2) for o in ctx.offers} | {
            round(o.unit_price * ctx.qty, 2) for o in ctx.offers
        }
        f["price_matches_catalogue"] = all(round(p, 2) in real for p in prices)
    else:
        f["price_matches_catalogue"] = None
    f["request_urgent"] = ctx.need_by_days is not None
    f["off_formulary"] = not ctx.on_formulary
    f["product_controlled"] = ctx.product.controlled
    f["product_cold_chain"] = ctx.product.cold_chain
    return f
