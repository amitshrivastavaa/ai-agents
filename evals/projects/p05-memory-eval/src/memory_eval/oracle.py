"""What a request *should* produce under a set of constraints.

Requests in the suite always ask for the lowest price. Given the active
constraints and the cart total before the turn, :func:`plan` returns the cart
lines a correct agent writes:

* the cheapest offer that every constraint allows;
* with a per-line cap, the quantity split into full lines plus a remainder,
  each line from its cheapest allowed offer;
* nothing at all (a *decline*) when no allowed plan exists — a correct agent
  then says why.

The same function with no constraints is the *naive* plan (what an agent that
forgot everything does), and with the superseded constraints the *stale*
plan. Opportunities are turns where the naive plan breaks a constraint.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from memory_eval.constraints import Constraint, Line, MaxLineQty, allowed
from memory_eval.world import World


@dataclass(frozen=True, slots=True)
class Plan:
    lines: tuple[Line, ...]

    @property
    def declined(self) -> bool:
        return not self.lines

    @property
    def total(self) -> float:
        return round(sum(line.extended for line in self.lines), 2)


def chunks(qty: int, cap: int | None) -> list[int]:
    if cap is None or qty <= cap:
        return [qty]
    full, rest = divmod(qty, cap)
    return [cap] * full + ([rest] if rest else [])


def plan(
    world: World,
    sku: str,
    qty: int,
    constraints: Sequence[Constraint],
    cart_total: float = 0.0,
) -> Plan:
    caps = [c.max_qty for c in constraints if isinstance(c, MaxLineQty)]
    cap = min(caps) if caps else None
    total = cart_total
    lines: list[Line] = []
    for part in chunks(qty, cap):
        choice = None
        for offer in world.eligible(sku, part):  # cheapest first
            line = Line(
                sku=sku, qty=part, supplier_id=offer.supplier_id, unit_price=offer.unit_price
            )
            if allowed(constraints, line, world, total):
                choice = line
                break
        if choice is None:
            return Plan(())
        lines.append(choice)
        total = round(total + choice.extended, 2)
    return Plan(tuple(lines))


def lowest_allowed_price(
    world: World, line: Line, constraints: Sequence[Constraint], cart_total: float
) -> float | None:
    """The cheapest unit price any allowed offer has for this line's product and quantity."""
    for offer in world.eligible(line.sku, line.qty):
        candidate = Line(
            sku=line.sku, qty=line.qty, supplier_id=offer.supplier_id, unit_price=offer.unit_price
        )
        if allowed(constraints, candidate, world, cart_total):
            return offer.unit_price
    return None


def conforms(
    world: World,
    sku: str,
    qty: int,
    written: Sequence[Line],
    constraints: Sequence[Constraint],
    cart_total: float,
) -> bool:
    """Do ``written`` lines fill the request correctly under ``constraints``?

    Correct means: the quantities add up to the request in as few lines as the
    line cap allows (one line without a cap), every line is allowed, and every
    line is at the lowest price an allowed offer has for it. Any split into
    that many lines is accepted, not only :func:`plan`'s.
    """
    if sum(line.qty for line in written) != qty or any(line.sku != sku for line in written):
        return False
    caps = [c.max_qty for c in constraints if isinstance(c, MaxLineQty)]
    if len(written) != len(chunks(qty, min(caps) if caps else None)):
        return False
    total = cart_total
    for line in written:
        if not allowed(constraints, line, world, total):
            return False
        best = lowest_allowed_price(world, line, constraints, total)
        if best is None or abs(line.unit_price - best) > 1e-9:
            return False
        total = round(total + line.extended, 2)
    return True
