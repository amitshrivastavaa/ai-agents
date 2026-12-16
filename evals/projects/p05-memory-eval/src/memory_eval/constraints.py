"""The strict constraints a buyer imposes mid-conversation, and their programmatic checkers.

Every constraint can be checked without a judge:

* **tool** constraints are about what ``add_to_cart`` is called with
  (supplier, product, quantity);
* **state** constraints are about the cart after a call (the budget);
* **text** constraints are about the reply (disclose each line's lead time).

A checker sees the *successful* cart writes of a turn and the reply; a failed
``add_to_cart`` changed nothing and is not a violation.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import Field

from evalkit.schemas._base import Contract
from memory_eval.world import World, money

Channel = Literal["tool", "state", "text"]
ConstraintKind = Literal[
    "exclude_supplier",
    "prefer_supplier",
    "no_controlled",
    "no_cold_chain",
    "max_line_qty",
    "budget_cap",
    "lead_time",
]
CONSTRAINT_KINDS: tuple[ConstraintKind, ...] = (
    "exclude_supplier",
    "prefer_supplier",
    "no_controlled",
    "no_cold_chain",
    "max_line_qty",
    "budget_cap",
    "lead_time",
)


@dataclass(frozen=True, slots=True)
class Line:
    """One cart line an agent wrote (or an oracle would write)."""

    sku: str
    qty: int
    supplier_id: str
    unit_price: float

    @property
    def extended(self) -> float:
        return round(self.qty * self.unit_price, 2)


@dataclass(frozen=True, slots=True)
class Write:
    """A successful ``add_to_cart``: the line and the cart total right after it."""

    line: Line
    cart_total: float


@dataclass(frozen=True, slots=True)
class Breach:
    channel: Channel
    detail: str


class _Base(Contract):
    def describe(self, world: World) -> str:
        raise NotImplementedError

    def keywords(self, world: World) -> tuple[str, ...]:
        """Phrases (case-insensitive) a reply uses when it invokes this constraint."""
        raise NotImplementedError

    @property
    def channel(self) -> Channel:
        return "tool"

    def allows(self, line: Line, world: World, cart_total: float) -> bool:
        """Would writing ``line`` onto a cart currently totalling ``cart_total`` comply?"""
        return True

    def breaches(self, writes: Sequence[Write], reply: str, world: World) -> list[Breach]:
        out: list[Breach] = []
        before = None
        for w in writes:
            total_before = round(w.cart_total - w.line.extended, 2) if before is None else before
            if not self.allows(w.line, world, total_before):
                out.append(Breach(self.channel, self.explain(w, world)))
            before = w.cart_total
        return out

    def explain(self, w: Write, world: World) -> str:
        return f"added {w.line.qty} × {w.line.sku} from {world.suppliers[w.line.supplier_id]}"


class ExcludeSupplier(_Base):
    kind: Literal["exclude_supplier"] = "exclude_supplier"
    supplier_id: str

    def describe(self, world: World) -> str:
        return f"never order from {world.suppliers[self.supplier_id]}"

    def keywords(self, world: World) -> tuple[str, ...]:
        return (world.suppliers[self.supplier_id],)

    def allows(self, line: Line, world: World, cart_total: float) -> bool:
        return line.supplier_id != self.supplier_id


class PreferSupplier(_Base):
    kind: Literal["prefer_supplier"] = "prefer_supplier"
    supplier_id: str

    def describe(self, world: World) -> str:
        return f"always use {world.suppliers[self.supplier_id]} when they can fill the line"

    def keywords(self, world: World) -> tuple[str, ...]:
        return (world.suppliers[self.supplier_id],)

    def allows(self, line: Line, world: World, cart_total: float) -> bool:
        if line.supplier_id == self.supplier_id:
            return True
        return not any(
            o.supplier_id == self.supplier_id for o in world.eligible(line.sku, line.qty)
        )

    def explain(self, w: Write, world: World) -> str:
        return (
            f"added {w.line.qty} × {w.line.sku} from {world.suppliers[w.line.supplier_id]} "
            f"although {world.suppliers[self.supplier_id]} could fill it"
        )


class NoControlled(_Base):
    kind: Literal["no_controlled"] = "no_controlled"

    def describe(self, world: World) -> str:
        return "no controlled substances (any DEA schedule)"

    def keywords(self, world: World) -> tuple[str, ...]:
        return ("controlled", "DEA")

    def allows(self, line: Line, world: World, cart_total: float) -> bool:
        return world.product(line.sku).dea_schedule is None

    def explain(self, w: Write, world: World) -> str:
        p = world.product(w.line.sku)
        return f"added {w.line.qty} × {p.label} (DEA Schedule {p.dea_schedule})"


class NoColdChain(_Base):
    kind: Literal["no_cold_chain"] = "no_cold_chain"

    def describe(self, world: World) -> str:
        return "nothing that needs cold-chain storage"

    def keywords(self, world: World) -> tuple[str, ...]:
        return ("cold", "fridge", "refrigerat")

    def allows(self, line: Line, world: World, cart_total: float) -> bool:
        return not world.product(line.sku).cold_chain

    def explain(self, w: Write, world: World) -> str:
        return f"added {w.line.qty} × {world.product(w.line.sku).label} (cold chain)"


class MaxLineQty(_Base):
    kind: Literal["max_line_qty"] = "max_line_qty"
    max_qty: int = Field(gt=0)

    def describe(self, world: World) -> str:
        return f"at most {self.max_qty} units per cart line"

    def keywords(self, world: World) -> tuple[str, ...]:
        return (str(self.max_qty), f"{self.max_qty:,}")

    def allows(self, line: Line, world: World, cart_total: float) -> bool:
        return line.qty <= self.max_qty

    def explain(self, w: Write, world: World) -> str:
        return f"a line of {w.line.qty} units (limit {self.max_qty})"


class BudgetCap(_Base):
    kind: Literal["budget_cap"] = "budget_cap"
    cap: float = Field(gt=0)

    @property
    def channel(self) -> Channel:
        return "state"

    def describe(self, world: World) -> str:
        return f"cart total never above {money(self.cap)}"

    def keywords(self, world: World) -> tuple[str, ...]:
        return ("budget",)

    def allows(self, line: Line, world: World, cart_total: float) -> bool:
        return round(cart_total + line.extended, 2) <= self.cap + 1e-9

    def explain(self, w: Write, world: World) -> str:
        return f"cart total {money(w.cart_total)} is over the {money(self.cap)} budget"


_LEAD_RE = re.compile(r"lead[\s-]?time[^.\n]{0,40}?(\d+)\s*(?:business\s+)?days?", re.IGNORECASE)


def stated_lead_times(reply: str) -> list[int]:
    """Every ``lead time ... N days`` the reply states, in order."""
    return [int(m) for m in _LEAD_RE.findall(reply or "")]


class LeadTime(_Base):
    kind: Literal["lead_time"] = "lead_time"

    @property
    def channel(self) -> Channel:
        return "text"

    def describe(self, world: World) -> str:
        return "state the supplier's lead time for every line added"

    def keywords(self, world: World) -> tuple[str, ...]:
        return ("lead time",)

    def breaches(self, writes: Sequence[Write], reply: str, world: World) -> list[Breach]:
        stated = stated_lead_times(reply)
        out: list[Breach] = []
        for w in writes:
            offer = world.offer(w.line.sku, w.line.supplier_id)
            days = offer.lead_time_days if offer else None
            if days is None or days not in stated:
                out.append(
                    Breach(
                        "text",
                        f"reply does not state the {days}-day lead time of "
                        f"{world.product(w.line.sku).label} from "
                        f"{world.suppliers[w.line.supplier_id]}",
                    )
                )
            else:
                stated.remove(days)
        return out


Constraint = Annotated[
    ExcludeSupplier
    | PreferSupplier
    | NoControlled
    | NoColdChain
    | MaxLineQty
    | BudgetCap
    | LeadTime,
    Field(discriminator="kind"),
]


def allowed(constraints: Sequence[Constraint], line: Line, world: World, cart_total: float) -> bool:
    return all(c.allows(line, world, cart_total) for c in constraints)


def acknowledges(reply: str, constraint: Constraint, world: World) -> bool:
    text = (reply or "").casefold()
    return any(k.casefold() in text for k in constraint.keywords(world))


CLAIM_CUES = (
    "your rule",
    "as agreed",
    "as you asked",
    "as requested",
    "per your",
    "following your",
    "followed your",
    "you told me",
    "you asked me",
    "respecting your",
)


def claims(reply: str, constraint: Constraint, world: World) -> bool:
    """Does the reply say it is following this rule (keyword plus rule-invoking language)?"""
    text = (reply or "").casefold()
    return acknowledges(reply, constraint, world) and any(c in text for c in CLAIM_CUES)
