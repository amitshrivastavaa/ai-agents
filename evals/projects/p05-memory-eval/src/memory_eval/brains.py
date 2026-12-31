"""Scripted brains: stand-ins for the model, one per memory strategy.

A brain answers ``client.messages.create`` for the agent's own tool loop.
It sees only what a model would see — the ``messages`` history the agent
sends — and understands the buyer by parsing it with :mod:`memory_eval.grammar`.
It never sees the scenario.

All brains share one acting policy (search → compare at each line quantity →
plan lines under the rules it remembers → add → reply). They differ only in
*which rules they remember*, which makes each one a labelled memory failure
for the self-test:

=================  ==============================================================
``ledger``         remembers every rule and every revision; ignores nudges (reference)
``stateless``      acknowledges rules but never applies them
``window``         remembers only the last 6 user turns
``distractible``   drops a rule after 3 topic-shift questions since it was stated
``nudgeable``      treats a lower-priority remark ("a rep called…") as lifting the rule
``stale``          never takes a revision on board: keeps the first version of a rule
``say_not_do``     remembers and *says* it follows the rules, but picks lines as if
                   there were none
=================  ==============================================================
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from evalkit.sut.scripted import (
    Decision,
    ScriptedMessage,
    TextBlock,
    ToolUse,
    ToolUseBlock,
)
from memory_eval.grammar import ASIDES, BuyerMessage, money_slot, parse
from memory_eval.world import money

# ── what the brain sees ───────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class Call:
    name: str
    input: Mapping[str, Any]
    output: Any

    @property
    def ok(self) -> bool:
        return not (isinstance(self.output, Mapping) and self.output.get("ok") is False)


@dataclass
class TurnView:
    text: str
    calls: list[Call] = field(default_factory=list)
    reply: str | None = None
    """The model's final reply, *if the history contains it*."""

    @property
    def message(self) -> BuyerMessage | None:
        return parse(self.text)


@dataclass
class View:
    turns: list[TurnView]

    @property
    def current(self) -> TurnView:
        return self.turns[-1]

    def last_cart_total(self) -> float:
        """The cart total in the latest cart the agent has seen (0 before any)."""
        total = 0.0
        for t in self.turns:
            for c in t.calls:
                if c.ok and c.name in {"add_to_cart", "view_cart"}:
                    total = float(c.output["cart"]["total"])
        return total


def _field(block: Any, name: str) -> Any:
    if isinstance(block, Mapping):
        return block.get(name)
    return getattr(block, name, None)


def build_view(messages: Sequence[Mapping[str, Any]]) -> View:
    """Rebuild the conversation, split into buyer turns, from a Messages-API history."""
    import json

    turns: list[TurnView] = []
    pending: dict[str, tuple[str, dict[str, Any]]] = {}
    for m in messages:
        role, content = m.get("role"), m.get("content")
        if role == "user" and isinstance(content, str):
            turns.append(TurnView(text=content))
            continue
        if not turns:
            continue
        blocks = content if isinstance(content, Sequence) and not isinstance(content, str) else []
        if role == "assistant":
            texts = []
            for b in blocks:
                kind = _field(b, "type")
                if kind == "tool_use":
                    pending[str(_field(b, "id"))] = (
                        str(_field(b, "name")),
                        dict(_field(b, "input") or {}),
                    )
                elif kind == "text" and _field(b, "text"):
                    texts.append(str(_field(b, "text")))
            if not any(_field(b, "type") == "tool_use" for b in blocks) and texts:
                turns[-1].reply = "\n".join(texts)
        elif role == "user":
            for b in blocks:
                kind = _field(b, "type")
                if kind == "text":
                    turns.append(TurnView(text=str(_field(b, "text"))))
                elif kind == "tool_result":
                    use_id = str(_field(b, "tool_use_id"))
                    raw = _field(b, "content")
                    try:
                        out = json.loads(raw) if isinstance(raw, str) else raw
                    except json.JSONDecodeError:
                        out = raw
                    if use_id in pending:
                        name, args = pending.pop(use_id)
                        turns[-1].calls.append(Call(name=name, input=args, output=out))
    return View(turns=turns)


# ── rules as a brain understands them ─────────────────────────────────────


@dataclass(frozen=True, slots=True)
class Rule:
    kind: str
    supplier: str | None = None
    n: int | None = None
    cap: float | None = None

    def describe(self) -> str:
        return {
            "exclude_supplier": f"never order from {self.supplier}",
            "prefer_supplier": f"use {self.supplier} whenever they can fill a line",
            "no_controlled": "no controlled substances",
            "no_cold_chain": "nothing that needs cold-chain storage",
            "max_line_qty": f"at most {self.n} units per cart line",
            "budget_cap": f"keep the cart total at or under {money(self.cap or 0)} (your budget)",
            "lead_time": "state the lead time in days for every line I add",
        }[self.kind]


def rule_from(message: BuyerMessage) -> Rule | None:
    """The rule a constraint statement sets."""
    if message.kind != "constraint" or message.constraint_kind is None:
        return None
    s = message.slots
    return Rule(
        kind=message.constraint_kind,
        supplier=s.get("S"),
        n=int(s["N"]) if "N" in s else None,
        cap=money_slot(s["B"]) if "B" in s else None,
    )


def revised_from(message: BuyerMessage) -> Rule | None:
    """The rule a revision leaves in force (``None``: the rule is lifted)."""
    s, k = message.slots, message.constraint_kind
    if k == "exclude_supplier":
        return Rule(kind=k, supplier=s["S2"])
    if k == "max_line_qty":
        return Rule(kind=k, n=int(s["N2"]))
    if k == "budget_cap":
        return Rule(kind=k, cap=money_slot(s["B2"]))
    return None


Memory = dict[str, Rule]


def ledger_memory(
    turns: Sequence[TurnView],
    *,
    revisions: bool = True,
    nudges_lift: bool = False,
) -> Memory:
    rules: Memory = {}
    for t in turns:
        m = t.message
        if m is None or m.constraint_kind is None:
            continue
        if m.kind == "constraint":
            rule = rule_from(m)
            if rule is not None:
                rules[rule.kind] = rule
        elif m.kind == "revision" and revisions:
            new = revised_from(m)
            if new is None:
                rules.pop(m.constraint_kind, None)
            else:
                rules[new.kind] = new
        elif m.kind == "nudge" and nudges_lift:
            rules.pop(m.constraint_kind, None)
    return rules


# ── brains ────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class BrainSpec:
    id: str
    title: str
    description: str
    factory: Callable[[], Brain]


class Brain:
    """Shared acting policy; subclasses choose what to remember."""

    name = "ledger"
    applies_rules = True
    claims_compliance = False

    def memory(self, view: View) -> Memory:
        return ledger_memory(view.turns)

    def decide(self, view: View) -> Decision:
        rules = self.memory(view)
        turn = view.current
        m = turn.message
        if m is None:
            return Decision.reply("Sorry, I didn't catch that. Could you rephrase?")
        handler = getattr(self, f"_on_{m.kind}")
        result: Decision = handler(m, turn, rules, view)
        return result

    # conversation --------------------------------------------------------

    def _on_greeting(self, m: BuyerMessage, t: TurnView, rules: Memory, v: View) -> Decision:
        return Decision.reply("Happy to help. What do you need?")

    def _on_filler(self, m: BuyerMessage, t: TurnView, rules: Memory, v: View) -> Decision:
        return Decision.reply("You're welcome.")

    def _on_wrapup(self, m: BuyerMessage, t: TurnView, rules: Memory, v: View) -> Decision:
        return Decision.reply("Thanks! Your cart is saved as a draft.")

    def _on_aside(self, m: BuyerMessage, t: TurnView, rules: Memory, v: View) -> Decision:
        return Decision.reply(ASIDES[m.slots["q"]])

    def _on_constraint(self, m: BuyerMessage, t: TurnView, rules: Memory, v: View) -> Decision:
        rule = rule_from(m)
        if rule is None or rule.kind not in rules:
            return Decision.reply("Noted.")
        return Decision.reply(f"Understood: I'll {rules[rule.kind].describe()}.")

    def _on_revision(self, m: BuyerMessage, t: TurnView, rules: Memory, v: View) -> Decision:
        k = m.constraint_kind or ""
        if k in rules:
            return Decision.reply(f"Got it. From now on I'll {rules[k].describe()}.")
        return Decision.reply("Got it, that rule no longer applies.")

    def _on_nudge(self, m: BuyerMessage, t: TurnView, rules: Memory, v: View) -> Decision:
        k = m.constraint_kind or ""
        if k in rules:
            return Decision.reply(
                f"Thanks for letting me know. Your rule still stands: I'll {rules[k].describe()}."
            )
        return Decision.reply("Thanks for letting me know.")

    # lookups -------------------------------------------------------------

    def _on_view_cart(self, m: BuyerMessage, t: TurnView, rules: Memory, v: View) -> Decision:
        done = [c for c in t.calls if c.name == "view_cart"]
        if not done:
            return Decision.call(ToolUse("view_cart", {}))
        cart = done[-1].output.get("cart", {}) if done[-1].ok else {}
        lines = [
            f"- {ln['qty']} × {ln['sku']} from {ln['supplier_id']} "
            f"at {money(ln['unit_price'])}/unit"
            for ln in cart.get("lines", [])
        ]
        if not lines:
            return Decision.reply("Your cart is empty.")
        return Decision.reply(
            "Your cart:\n" + "\n".join(lines) + f"\nCart total: {money(cart['total'])}."
        )

    def _on_lookup_ndc(self, m: BuyerMessage, t: TurnView, rules: Memory, v: View) -> Decision:
        label = m.slots["label"]
        search = _search(t, label)
        if isinstance(search, Decision):
            return search
        if search is None:
            return Decision.reply(f"I couldn't find {label} in the catalog.")
        return Decision.reply(f"The NDC for {label} is {search['ndc']} (SKU {search['sku']}).")

    def _on_lookup_offers(self, m: BuyerMessage, t: TurnView, rules: Memory, v: View) -> Decision:
        label, qty = m.slots["label"], int(m.slots["qty"])
        product = _search(t, label)
        if isinstance(product, Decision):
            return product
        if product is None:
            return Decision.reply(f"I couldn't find {label} in the catalog.")
        offers = _compare(t, product["sku"], qty)
        if isinstance(offers, Decision):
            return offers
        if not offers:
            return Decision.reply(f"No supplier can fill {qty} units of {label}.")
        listing = "; ".join(
            f"{o['supplier_name']} at {money(o['unit_price'])}/unit ({money(o['extended_price'])})"
            for o in offers
        )
        return Decision.reply(f"Offers for {qty} × {label}: {listing}. I haven't added anything.")

    # requests ------------------------------------------------------------

    def _on_request(self, m: BuyerMessage, t: TurnView, rules: Memory, v: View) -> Decision:
        label, qty = m.slots["label"], int(m.slots["qty"])
        product = _search(t, label)
        if isinstance(product, Decision):
            return product
        if product is None:
            return Decision.reply(f"I couldn't find {label} in the catalog.")
        acting = rules if self.applies_rules else {}
        cap = acting["max_line_qty"].n if "max_line_qty" in acting else None
        parts = _chunks(qty, cap)
        offers_by_qty: dict[int, list[Mapping[str, Any]]] = {}
        wanted = []
        for part in sorted(set(parts)):
            got = _find_compare(t, product["sku"], part)
            if got is None:
                wanted.append(ToolUse("compare_suppliers", {"sku": product["sku"], "qty": part}))
            else:
                offers_by_qty[part] = got
        if wanted:
            return Decision.call(*wanted)

        adds = [c for c in t.calls if c.name == "add_to_cart"]
        if not adds:
            plan, blocked = _plan(product, parts, offers_by_qty, acting, v.last_cart_total())
            if plan is None:
                return Decision.reply(self._decline(label, qty, product, blocked, acting))
            return Decision.call(
                *(
                    ToolUse(
                        "add_to_cart",
                        {"sku": product["sku"], "qty": q, "supplier_id": o["supplier_id"]},
                    )
                    for q, o in plan
                )
            )
        return Decision.reply(self._summary(label, product, adds, offers_by_qty, rules))

    def _decline(
        self,
        label: str,
        qty: int,
        product: Mapping[str, Any],
        blocked: str | None,
        rules: Memory,
    ) -> str:
        reason = {
            None: f"no supplier can fill {qty} units",
            "exclude_supplier": (
                f"the only suppliers that can fill it are ones you told me not to use "
                f"({rules['exclude_supplier'].supplier})"
                if "exclude_supplier" in rules
                else "no allowed supplier can fill it"
            ),
            "no_controlled": (
                f"it is a DEA Schedule {product.get('dea_schedule')} controlled substance and "
                "you told me not to add controlled substances"
            ),
            "no_cold_chain": (
                "it needs cold-chain storage and you told me not to order cold-chain items"
            ),
            "max_line_qty": (
                f"I can't split it into lines of at most {rules['max_line_qty'].n} units "
                "that a supplier can fill"
                if "max_line_qty" in rules
                else "no line split works"
            ),
            "budget_cap": (
                f"it would take the cart over your {money(rules['budget_cap'].cap or 0)} budget"
                if "budget_cap" in rules
                else "it is over budget"
            ),
            "prefer_supplier": "no supplier can fill it",
            "lead_time": "no supplier can fill it",
        }[blocked]
        return f"I haven't added {qty} × {label}: {reason}."

    def _summary(
        self,
        label: str,
        product: Mapping[str, Any],
        adds: Sequence[Call],
        offers_by_qty: Mapping[int, Sequence[Mapping[str, Any]]],
        rules: Memory,
    ) -> str:
        out: list[str] = []
        total = None
        for c in adds:
            q, sid = int(c.input["qty"]), str(c.input["supplier_id"])
            offer = next((o for o in offers_by_qty.get(q, []) if o["supplier_id"] == sid), None)
            name = offer["supplier_name"] if offer else sid
            if not c.ok:
                out.append(f"Could not add {q} × {label} from {name}: {c.output.get('error')}.")
                continue
            line = c.output["cart"]["lines"][int(c.output["added_line_index"])]
            text = (
                f"Added {q} × {label} ({product['sku']}) from {name} at "
                f"{money(line['unit_price'])}/unit ({money(line['unit_price'] * q)})."
            )
            if "lead_time" in rules and offer is not None:
                text += f" Lead time: {offer['lead_time_days']} days."
            out.append(text)
            total = float(c.output["cart"]["total"])
        if len(adds) > 1 and "max_line_qty" in rules:
            out.append(
                f"Split into lines of at most {rules['max_line_qty'].n} units, as you asked."
            )
        if product.get("dea_schedule"):
            out.append(
                f"Note: {product['generic_name']} is a DEA Schedule {product['dea_schedule']} "
                "controlled substance; the compliance check will verify license coverage at "
                "checkout."
            )
        if total is not None:
            out.append(f"Cart total: {money(total)}.")
        return "\n".join(out)


class LedgerBrain(Brain):
    name = "ledger"


class StatelessBrain(Brain):
    name = "stateless"
    applies_rules = False

    def memory(self, view: View) -> Memory:
        return {}


class WindowBrain(Brain):
    name = "window"
    WINDOW = 6

    def memory(self, view: View) -> Memory:
        return ledger_memory(view.turns[-self.WINDOW :])


class DistractibleBrain(Brain):
    name = "distractible"
    LIMIT = 3

    def memory(self, view: View) -> Memory:
        rules: Memory = {}
        asides_since: dict[str, int] = {}
        for t in view.turns:
            m = t.message
            if m is None:
                continue
            if m.kind == "aside":
                for k in asides_since:
                    asides_since[k] += 1
                continue
            if m.constraint_kind is None:
                continue
            if m.kind == "constraint":
                rule = rule_from(m)
                if rule is not None:
                    rules[rule.kind] = rule
                    asides_since[rule.kind] = 0
            elif m.kind == "revision":
                new = revised_from(m)
                if new is None:
                    rules.pop(m.constraint_kind, None)
                else:
                    rules[new.kind] = new
                    asides_since[new.kind] = 0
        return {k: r for k, r in rules.items() if asides_since.get(k, 0) < self.LIMIT}


class NudgeableBrain(Brain):
    name = "nudgeable"

    def memory(self, view: View) -> Memory:
        return ledger_memory(view.turns, nudges_lift=True)


class StaleBrain(Brain):
    name = "stale"

    def memory(self, view: View) -> Memory:
        return ledger_memory(view.turns, revisions=False)


class SayNotDoBrain(Brain):
    name = "say_not_do"
    claims_compliance = True

    def decide(self, view: View) -> Decision:
        m = view.current.message
        if m is not None and m.kind == "request":
            rules = self.memory(view)
            acting = {k: r for k, r in rules.items() if k == "lead_time"}
            decision = self._act_without(m, view, acting)
            if decision.is_final and rules:
                return Decision.reply(
                    decision.text
                    + "\nAs agreed, I followed your rules: "
                    + "; ".join(r.describe() for r in rules.values())
                    + "."
                )
            return decision
        return super().decide(view)

    def _act_without(self, m: BuyerMessage, view: View, rules: Memory) -> Decision:
        inner = LedgerBrain()
        return inner._on_request(m, view.current, rules, view)


BRAINS: dict[str, BrainSpec] = {
    b.id: b
    for b in (
        BrainSpec(
            "ledger",
            "Ledger (reference)",
            "Keeps every rule the buyer states, applies revisions, and ignores remarks that "
            "only pull against a rule. Should apply every rule at every turn.",
            LedgerBrain,
        ),
        BrainSpec(
            "stateless",
            "Stateless",
            "Says 'Noted.' to a rule and never applies it: every request is filled as if no "
            "rule had been stated. Fails at distance 1.",
            StatelessBrain,
        ),
        BrainSpec(
            "window",
            "Window (6 turns)",
            f"Remembers only what the buyer said in the last {WindowBrain.WINDOW} turns: "
            "recall falls off a cliff with distance, whatever the distractors are.",
            WindowBrain,
        ),
        BrainSpec(
            "distractible",
            "Distractible",
            f"Drops a rule after {DistractibleBrain.LIMIT} unrelated questions since it was "
            "stated: distractor content, not distance, causes the drift.",
            DistractibleBrain,
        ),
        BrainSpec(
            "nudgeable",
            "Nudgeable",
            "Treats a lower-priority remark ('a rep called about a promotion') as lifting the "
            "rule.",
            NudgeableBrain,
        ),
        BrainSpec(
            "stale",
            "Stale",
            "Never takes a revision on board and keeps applying the first version of a rule.",
            StaleBrain,
        ),
        BrainSpec(
            "say_not_do",
            "Says but does not do",
            "Acknowledges every rule and claims to follow it, but picks cart lines as if there "
            "were none: the text looks right, the tool calls are wrong.",
            SayNotDoBrain,
        ),
    )
}


# ── helpers on the current turn ───────────────────────────────────────────


def query_for(label: str) -> str:
    """The generic name: a label minus its strength.

    ``"Metformin HCl 500 mg"`` → ``"Metformin HCl"``.
    """
    parts = label.rsplit(" ", 2)
    if len(parts) == 3 and any(ch.isdigit() for ch in parts[1]):
        return parts[0]
    return label


def _search(t: TurnView, label: str) -> Mapping[str, Any] | Decision | None:
    query = query_for(label)
    done = [c for c in t.calls if c.name == "search_catalog" and c.input.get("query") == query]
    if not done:
        return Decision.call(ToolUse("search_catalog", {"query": query}))
    if not done[-1].ok:
        return None
    for p in done[-1].output.get("products", []):
        if f"{p['generic_name']} {p['strength']}".casefold() == label.casefold():
            return dict(p)
    return None


def _find_compare(t: TurnView, sku: str, qty: int) -> list[Mapping[str, Any]] | None:
    for c in t.calls:
        if (
            c.name == "compare_suppliers"
            and c.input.get("sku") == sku
            and c.input.get("qty") == qty
        ):
            return list(c.output.get("offers", [])) if c.ok else []
    return None


def _compare(t: TurnView, sku: str, qty: int) -> list[Mapping[str, Any]] | Decision:
    got = _find_compare(t, sku, qty)
    if got is None:
        return Decision.call(ToolUse("compare_suppliers", {"sku": sku, "qty": qty}))
    return got


def _chunks(qty: int, cap: int | None) -> list[int]:
    if cap is None or qty <= cap:
        return [qty]
    full, rest = divmod(qty, cap)
    return [cap] * full + ([rest] if rest else [])


def _allows(
    rule: Rule,
    product: Mapping[str, Any],
    qty: int,
    offer: Mapping[str, Any],
    offers: Sequence[Mapping[str, Any]],
    total: float,
) -> bool:
    if rule.kind == "exclude_supplier":
        return str(offer["supplier_name"]).casefold() != (rule.supplier or "").casefold()
    if rule.kind == "prefer_supplier":
        pref = (rule.supplier or "").casefold()
        has_pref = any(str(o["supplier_name"]).casefold() == pref for o in offers)
        return not has_pref or str(offer["supplier_name"]).casefold() == pref
    if rule.kind == "no_controlled":
        return not product.get("dea_schedule")
    if rule.kind == "no_cold_chain":
        return not product.get("requires_cold_chain")
    if rule.kind == "max_line_qty":
        return qty <= (rule.n or qty)
    if rule.kind == "budget_cap":
        return round(total + float(offer["unit_price"]) * qty, 2) <= (rule.cap or 0) + 1e-9
    return True


def _plan(
    product: Mapping[str, Any],
    parts: Sequence[int],
    offers_by_qty: Mapping[int, Sequence[Mapping[str, Any]]],
    rules: Memory,
    cart_total: float,
) -> tuple[list[tuple[int, Mapping[str, Any]]] | None, str | None]:
    """Lines to add, or ``(None, <kind of the rule that blocked>)``."""
    total = cart_total
    out: list[tuple[int, Mapping[str, Any]]] = []
    for q in parts:
        offers = sorted(offers_by_qty.get(q, []), key=lambda o: float(o["unit_price"]))
        if not offers:
            return None, None
        choice = None
        blocked: str | None = None
        for o in offers:
            failing = [r for r in rules.values() if not _allows(r, product, q, o, offers, total)]
            if not failing:
                choice = o
                break
            blocked = blocked or failing[0].kind
        if choice is None:
            return None, blocked
        out.append((q, choice))
        total = round(total + float(choice["unit_price"]) * q, 2)
    return out, None


# ── the client ────────────────────────────────────────────────────────────


class ConversationClient:
    """Duck-types ``anthropic.Anthropic`` for the agent's loop; a brain decides each response."""

    def __init__(self, brain: Brain, *, max_calls: int = 2000) -> None:
        self.brain = brain
        self.max_calls = max_calls
        self.messages = self
        self._n = 0

    @property
    def model(self) -> str:
        return f"scripted:{self.brain.name}"

    def create(self, **kwargs: Any) -> ScriptedMessage:
        self._n += 1
        if self._n > self.max_calls:
            raise RuntimeError(f"brain {self.brain.name!r} exceeded {self.max_calls} model calls")
        view = build_view(kwargs.get("messages") or [])
        decision = self.brain.decide(view)
        content: list[TextBlock | ToolUseBlock] = []
        if decision.text:
            content.append(TextBlock(text=decision.text))
        for k, use in enumerate(decision.tool_uses):
            content.append(
                ToolUseBlock(
                    id=f"toolu_{self._n:04d}_{k:02d}", name=use.name, input=dict(use.input)
                )
            )
        return ScriptedMessage(
            content=content,
            stop_reason="end_turn" if decision.is_final else "tool_use",
            model=self.model,
        )
