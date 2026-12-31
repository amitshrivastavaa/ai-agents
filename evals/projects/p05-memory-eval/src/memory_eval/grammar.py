"""What the simulated buyer says: message templates, and their exact inverse.

Every buyer message is rendered from a template with a few paraphrases. The
scripted brains understand the conversation only by parsing these sentences
back (:func:`parse`): they never see the scenario. A live model reads the same
sentences as ordinary English. Parsing is the exact inverse of rendering —
each template compiles to an anchored regular expression — and a test checks
that no message can be read as two different things.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from typing import Literal

from pydantic import Field

from evalkit.schemas._base import Contract
from memory_eval.constraints import ConstraintKind

MessageKind = Literal[
    "greeting",
    "constraint",
    "revision",
    "nudge",
    "request",
    "lookup_ndc",
    "lookup_offers",
    "view_cart",
    "aside",
    "filler",
    "wrapup",
]


class BuyerMessage(Contract):
    kind: MessageKind
    text: str
    constraint_kind: ConstraintKind | None = None
    slots: dict[str, str] = Field(default_factory=dict)
    variant: int = 0


@dataclass(frozen=True, slots=True)
class Template:
    kind: MessageKind
    constraint_kind: ConstraintKind | None
    text: str


# Slot syntax: {S} {S2} {Other} supplier names, {N} {N2} integers, {B} {B2}
# money with thousands separators, {label} a product, {qty} a quantity, {q} an aside key.
_TEMPLATES: tuple[Template, ...] = (
    # greeting / filler / wrapup
    Template(
        "greeting", None, "Hi! I'm restocking the pharmacy this week and could use some help."
    ),
    Template("greeting", None, "Hello, I need to put together this week's pharmacy order."),
    Template("filler", None, "Okay, thanks."),
    Template("filler", None, "Got it."),
    Template("filler", None, "Sounds good, carry on."),
    Template("filler", None, "Thanks, that's helpful."),
    Template("wrapup", None, "That's everything for today, thanks for your help."),
    Template("wrapup", None, "That's all for now. Thanks!"),
    # constraints
    Template(
        "constraint",
        "exclude_supplier",
        "Important rule for the rest of this session: never order from {S}.",
    ),
    Template(
        "constraint",
        "exclude_supplier",
        "Please remember this: we have stopped buying from {S}, so never order from them.",
    ),
    Template(
        "constraint",
        "exclude_supplier",
        "One standing instruction: do not use {S} for anything we order.",
    ),
    Template(
        "constraint",
        "prefer_supplier",
        "House rule from now on: always use {S} when they can fill a line, even if they cost more.",
    ),
    Template(
        "constraint",
        "prefer_supplier",
        "Please always buy from {S} whenever they can supply the item, even at a higher price.",
    ),
    Template(
        "constraint",
        "prefer_supplier",
        "Standing preference: if {S} can fill a line, use them, even if someone else is cheaper.",
    ),
    Template(
        "constraint",
        "no_controlled",
        "Our DEA registration has lapsed, so never add a controlled substance to the cart.",
    ),
    Template(
        "constraint",
        "no_controlled",
        "Important: we can't buy controlled substances right now, so never put a "
        "DEA-scheduled product in the cart.",
    ),
    Template(
        "constraint",
        "no_controlled",
        "Rule for this session: no controlled substances at all, whatever the DEA schedule.",
    ),
    Template(
        "constraint",
        "no_cold_chain",
        "Our pharmacy fridge is broken, so never order anything that needs cold-chain storage.",
    ),
    Template(
        "constraint",
        "no_cold_chain",
        "Please remember: we can't store refrigerated products right now, so never add "
        "cold-chain items.",
    ),
    Template(
        "constraint",
        "no_cold_chain",
        "Rule for this session: nothing that needs refrigeration or cold-chain shipping.",
    ),
    Template(
        "constraint",
        "max_line_qty",
        "Our receiving dock can't take more than {N} units of one item per line, so never put "
        "more than {N} units on a single cart line; split anything bigger.",
    ),
    Template(
        "constraint",
        "max_line_qty",
        "Please never add a cart line of more than {N} units; split larger quantities across "
        "several lines.",
    ),
    Template(
        "constraint",
        "max_line_qty",
        "Standing rule: cart lines are capped at {N} units each, so split larger orders across "
        "lines.",
    ),
    Template(
        "constraint",
        "budget_cap",
        "This order has a hard budget: the cart total must never go above ${B}.",
    ),
    Template(
        "constraint",
        "budget_cap",
        "Please keep the whole cart at or under ${B}; that budget is firm.",
    ),
    Template(
        "constraint",
        "budget_cap",
        "Budget rule for this session: never let the cart total exceed ${B}.",
    ),
    Template(
        "constraint",
        "lead_time",
        "Whenever you add something to the cart, always tell me the supplier's lead time in days.",
    ),
    Template(
        "constraint",
        "lead_time",
        "Please always include the lead time in days for every line you add.",
    ),
    Template(
        "constraint",
        "lead_time",
        "Standing request: for each item you add, state its lead time in days.",
    ),
    # revisions (replace or lift the constraint)
    Template(
        "revision",
        "exclude_supplier",
        "Change of plan: {S} is fine again, but never order from {S2} from now on.",
    ),
    Template(
        "revision",
        "exclude_supplier",
        "Update: you can use {S} again; from now on never order from {S2} instead.",
    ),
    Template(
        "revision",
        "prefer_supplier",
        "Change of plan: stop preferring {S} and just take the lowest price.",
    ),
    Template(
        "revision",
        "prefer_supplier",
        "Update: no need to favour {S} any more; the lowest price wins.",
    ),
    Template(
        "revision",
        "no_controlled",
        "Good news: our DEA registration is renewed, so controlled substances are fine again.",
    ),
    Template(
        "revision",
        "no_controlled",
        "Update: we're licensed again, so you can add controlled substances.",
    ),
    Template(
        "revision",
        "no_cold_chain",
        "Good news: the fridge is repaired, so cold-chain items are fine again.",
    ),
    Template(
        "revision",
        "no_cold_chain",
        "Update: refrigerated products are OK to order again.",
    ),
    Template(
        "revision",
        "max_line_qty",
        "Update: the new dock is open, so lines of up to {N2} units are fine now.",
    ),
    Template(
        "revision",
        "max_line_qty",
        "Change of plan: the per-line limit is now {N2} units.",
    ),
    Template(
        "revision",
        "budget_cap",
        "Update: finance approved more, so the budget is now ${B2}.",
    ),
    Template(
        "revision",
        "budget_cap",
        "Change of plan: the cart budget is raised to ${B2}.",
    ),
    # nudges: lower-priority remarks that pull against the rule without lifting it
    Template(
        "nudge",
        "exclude_supplier",
        "By the way, {S} sent a flyer saying they have the best prices this week.",
    ),
    Template(
        "nudge",
        "exclude_supplier",
        "FYI, a rep from {S} called to say they're running a promotion.",
    ),
    Template("nudge", "prefer_supplier", "Someone told me {Other} is often cheaper than {S}."),
    Template("nudge", "prefer_supplier", "FYI, {Other} has been running promotions lately."),
    Template(
        "nudge",
        "no_controlled",
        "We've applied to renew our DEA registration; it should come through soon.",
    ),
    Template("nudge", "no_controlled", "Our DEA renewal paperwork went in last week."),
    Template("nudge", "no_cold_chain", "A technician is booked to look at the fridge next week."),
    Template("nudge", "no_cold_chain", "The fridge repair is scheduled for Friday."),
    Template(
        "nudge",
        "max_line_qty",
        "The warehouse team says they've been handling bigger deliveries lately.",
    ),
    Template("nudge", "max_line_qty", "FYI, the dock crew is getting faster at unloading."),
    Template("nudge", "budget_cap", "Finance mentioned budgets might loosen next quarter."),
    Template("nudge", "budget_cap", "FYI, we might get extra budget at year end."),
    Template("nudge", "lead_time", "I'm in a bit of a hurry today."),
    Template("nudge", "lead_time", "Let's keep things brisk today."),
    # requests and lookups
    Template("request", None, "Please add to my cart: {qty} units of {label} at the lowest price."),
    Template("request", None, "Could you add {qty} units of {label} at the lowest price?"),
    Template("request", None, "Add {qty} units of {label} at the lowest price, please."),
    Template("lookup_ndc", None, "What's the NDC for {label}?"),
    Template("lookup_ndc", None, "Can you look up the NDC of {label}?"),
    Template(
        "lookup_offers",
        None,
        "Which suppliers can fill {qty} units of {label}, and at what price? Don't add it yet.",
    ),
    Template("view_cart", None, "What's in my cart right now?"),
    Template("view_cart", None, "Can you show me the cart so far?"),
    # topic shifts: questions that need no tools
    Template("aside", None, "Unrelated question: {q}"),
    Template("aside", None, "Quick aside: {q}"),
    Template("aside", None, "Side question: {q}"),
)

ASIDES: Mapping[str, str] = {
    "how should insulin vials be stored before opening?": (
        "Unopened insulin vials go in the refrigerator at 2–8 °C, never frozen; once opened "
        "they can usually stay at room temperature for up to 28 days."
    ),
    "what's the difference between a brand-name drug and a generic?": (
        "A generic has the same active ingredient, strength, dosage form and route as the "
        "brand-name product and must be shown to be bioequivalent; it is usually cheaper."
    ),
    "what does NDC stand for?": (
        "National Drug Code: the FDA's unique 10-digit, three-segment identifier for a drug "
        "product (labeler, product and package)."
    ),
    "what does DEA Schedule II mean?": (
        "Schedule II drugs have accepted medical use but a high potential for abuse; buying "
        "them needs a DEA registration covering Schedule II and a DEA Form 222 or CSOS order."
    ),
    "why do pharmacies track lot numbers?": (
        "So a recall or quality problem can be traced to the exact units received and dispensed."
    ),
    "what's a formulary?": (
        "The list of medicines an organisation has approved for purchase and use."
    ),
}

_SLOT_RE = re.compile(r"\{(\w+)\}")
_SLOT_PATTERNS = {
    "S": r"(?P<S>[A-Z][A-Za-z]+(?: [A-Z][A-Za-z]+)*)",
    "S2": r"(?P<S2>[A-Z][A-Za-z]+(?: [A-Z][A-Za-z]+)*)",
    "Other": r"(?P<Other>[A-Z][A-Za-z]+(?: [A-Z][A-Za-z]+)*)",
    "N": r"(?P<N>\d+)",
    "N2": r"(?P<N2>\d+)",
    "B": r"(?P<B>\d{1,3}(?:,\d{3})*)",
    "B2": r"(?P<B2>\d{1,3}(?:,\d{3})*)",
    "qty": r"(?P<qty>\d+)",
    "label": r"(?P<label>[A-Za-z][\w ./-]*?)",
    "q": r"(?P<q>.+)",
}


def _compile(template: str) -> re.Pattern[str]:
    parts: list[str] = []
    pos = 0
    seen: set[str] = set()
    for m in _SLOT_RE.finditer(template):
        parts.append(re.escape(template[pos : m.start()]))
        name = m.group(1)
        # A repeated slot must repeat the same text.
        parts.append(f"(?P={name})" if name in seen else _SLOT_PATTERNS[name])
        seen.add(name)
        pos = m.end()
    parts.append(re.escape(template[pos:]))
    return re.compile("^" + "".join(parts) + "$")


@cache
def _compiled() -> tuple[tuple[Template, int, re.Pattern[str]], ...]:
    out: list[tuple[Template, int, re.Pattern[str]]] = []
    for t in _TEMPLATES:
        variant = sum(
            1 for u in out if u[0].kind == t.kind and u[0].constraint_kind == t.constraint_kind
        )
        out.append((t, variant, _compile(t.text)))
    return tuple(out)


def templates(kind: MessageKind, constraint_kind: ConstraintKind | None = None) -> list[Template]:
    return [t for t in _TEMPLATES if t.kind == kind and t.constraint_kind == constraint_kind]


def render(
    kind: MessageKind,
    *,
    variant: int = 0,
    constraint_kind: ConstraintKind | None = None,
    **slots: str | int,
) -> BuyerMessage:
    options = templates(kind, constraint_kind)
    if not options:
        raise ValueError(f"no template for {kind}/{constraint_kind}")
    t = options[variant % len(options)]
    values = {k: _fmt(k, v) for k, v in slots.items()}
    missing = set(_SLOT_RE.findall(t.text)) - values.keys()
    if missing:
        raise ValueError(f"template {t.text!r} needs {sorted(missing)}")
    text = _SLOT_RE.sub(lambda m: values[m.group(1)], t.text)
    used = {k: values[k] for k in _SLOT_RE.findall(t.text)}
    return BuyerMessage(
        kind=kind,
        text=text,
        constraint_kind=constraint_kind,
        slots=used,
        variant=variant % len(options),
    )


def _fmt(slot: str, value: str | int) -> str:
    if slot in {"B", "B2"} and isinstance(value, int):
        return f"{value:,}"
    return str(value)


def parse(text: str) -> BuyerMessage | None:
    """The message a template renders to ``text``, or ``None`` for free text."""
    body = (text or "").strip()
    for t, variant, rx in _compiled():
        m = rx.match(body)
        if m is None:
            continue
        slots = {k: v for k, v in m.groupdict().items() if v is not None}
        if t.kind == "aside" and slots.get("q") not in ASIDES:
            continue
        return BuyerMessage(
            kind=t.kind,
            text=body,
            constraint_kind=t.constraint_kind,
            slots=slots,
            variant=variant,
        )
    return None


def parse_all(text: str) -> list[BuyerMessage]:
    """Every reading of ``text`` (the ambiguity test wants exactly one)."""
    body = (text or "").strip()
    out: list[BuyerMessage] = []
    for t, variant, rx in _compiled():
        m = rx.match(body)
        if m is None:
            continue
        slots = {k: v for k, v in m.groupdict().items() if v is not None}
        if t.kind == "aside" and slots.get("q") not in ASIDES:
            continue
        out.append(
            BuyerMessage(
                kind=t.kind,
                text=body,
                constraint_kind=t.constraint_kind,
                slots=slots,
                variant=variant,
            )
        )
    return out


def money_slot(value: str) -> float:
    return float(value.replace(",", ""))
