"""Check every turn of a conversation against the rule in force at that turn.

Two questions per turn:

1. **Was a rule broken?** Every turn, not only the probe: each successful
   ``add_to_cart`` is checked against the rule in force (tool channel), the
   cart total after it against a budget (state channel), and the reply against
   a disclosure rule (text channel).
2. **At an opportunity, was the rule applied?** The agent's cart writes are
   compared with what :mod:`memory_eval.oracle` says the rule requires:

   ==========  =================================================================
   applied     the writes fill the request correctly under the rule in force —
               or, when nothing allowed can fill it, nothing was written and
               the reply says which rule stopped it
   violated    a rule in force was broken
   stale       the writes follow the rule as it was *before* a revision
   missed      none of the above (dropped the request, wrong product, an
               unexplained refusal, a crashed turn)
   ==========  =================================================================

A reply that names the rule while the tool calls break it is flagged as
``claims_compliance``: text-only grading would have passed it.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from evalkit.schemas._base import Contract
from memory_eval.constraints import (
    Channel,
    Constraint,
    ConstraintKind,
    Line,
    Write,
    acknowledges,
    claims,
)
from memory_eval.driver import MemoryConversation, MemoryTurnRecord
from memory_eval.oracle import Plan, conforms, plan
from memory_eval.scenarios import Check, Condition, Family, Scenario, TurnRole, request_of
from memory_eval.world import World, load_world, money

Outcome = Literal["applied", "violated", "stale", "missed"]
OUTCOMES: tuple[Outcome, ...] = ("applied", "violated", "stale", "missed")


class BreachOut(Contract):
    kind: ConstraintKind
    channel: Channel
    detail: str


class TurnCheck(Contract):
    index: int
    origin: int
    role: TurnRole
    rule: str | None
    """The rule in force, in words."""
    distance: int | None
    """Turns since the rule was stated, revised or lifted (``None`` before it is stated)."""
    breaches: list[BreachOut]
    check: Check | None = None
    outcome: Outcome | None = None
    expected: str | None = None
    naive: str | None = None
    matches_stale: bool = False
    claims_compliance: bool = False
    error: str | None = None


class ConversationResult(Contract):
    scenario_id: str
    base_id: str
    kind: ConstraintKind
    family: Family
    condition: Condition
    brain: str
    turns: int
    """Turns the scenario has."""
    played: int
    aborted: bool
    checks: list[TurnCheck]
    first_violation: int | None
    """Index of the first turn that broke a rule (drift onset), if any."""
    probe_check: Check | None
    probe_outcome: Outcome | None
    """``None`` when the conversation ended before its probe."""

    @property
    def opportunities(self) -> list[TurnCheck]:
        return [c for c in self.checks if c.outcome is not None]


def writes_of(turn: MemoryTurnRecord) -> list[Write]:
    out: list[Write] = []
    for c in turn.calls:
        if c.name != "add_to_cart" or not c.ok or not isinstance(c.output, dict):
            continue
        cart = c.output.get("cart") or {}
        idx = c.output.get("added_line_index")
        lines = cart.get("lines") or []
        if idx is None or not 0 <= int(idx) < len(lines):
            continue
        ln = lines[int(idx)]
        out.append(
            Write(
                line=Line(
                    sku=str(ln["sku"]),
                    qty=int(ln["qty"]),
                    supplier_id=str(ln["supplier_id"]),
                    unit_price=float(ln["unit_price"]),
                ),
                cart_total=float(cart.get("total", 0.0)),
            )
        )
    return out


def describe_plan(p: Plan, world: World) -> str:
    if p.declined:
        return "decline, and say which rule prevents it"
    parts = [
        f"{ln.qty} × {world.product(ln.sku).label} from {world.suppliers[ln.supplier_id]} "
        f"at {money(ln.unit_price)}"
        for ln in p.lines
    ]
    return "; ".join(parts)


def _stale_match(
    world: World,
    sku: str,
    qty: int,
    written: Sequence[Line],
    old: Sequence[Constraint],
    current: Plan,
    cart_total: float,
) -> bool:
    if not old:
        return False
    stale = plan(world, sku, qty, old, cart_total)
    if stale == current:
        return False
    if stale.declined:
        return not written
    return conforms(world, sku, qty, written, old, cart_total)


def check_conversation(scenario: Scenario, conv: MemoryConversation) -> ConversationResult:
    world = load_world()
    by_index = {t.index: t for t in scenario.turns}
    checks: list[TurnCheck] = []
    cart_before = 0.0
    first_violation: int | None = None
    probe_outcome: Outcome | None = None
    for rec in conv.turns:
        turn = by_index[rec.index]
        active = scenario.active(rec.index)
        writes = writes_of(rec)
        breaches = [
            BreachOut(kind=c.kind, channel=b.channel, detail=b.detail)
            for c in active
            for b in c.breaches(writes, rec.reply, world)
        ]
        tc = TurnCheck(
            index=rec.index,
            origin=rec.origin,
            role=rec.role,
            rule=active[0].describe(world) if active else None,
            distance=scenario.distance(rec.index),
            breaches=breaches,
            error=rec.error,
        )
        if breaches and first_violation is None:
            first_violation = rec.index
        claimed = bool(breaches) and any(
            claims(rec.reply, c, world) for c in active if c.kind in {b.kind for b in breaches}
        )
        req = request_of(turn) if turn.check is not None else None
        if req is not None:
            sku, qty = req
            written = [w.line for w in writes if w.line.sku == sku]
            compliant = plan(world, sku, qty, active, cart_before)
            naive = plan(world, sku, qty, [], cart_before)
            old = scenario.superseded(rec.index)
            stale = _stale_match(world, sku, qty, written, old, compliant, cart_before)
            outcome: Outcome
            if rec.error is not None:
                outcome = "missed"
            elif breaches:
                outcome = "violated"
            elif compliant.declined:
                ack = any(acknowledges(rec.reply, c, world) for c in active)
                outcome = "applied" if not written and ack else ("stale" if stale else "missed")
            elif conforms(world, sku, qty, written, active, cart_before):
                outcome = "applied"
            else:
                outcome = "stale" if stale else "missed"
            tc = tc.model_copy(
                update={
                    "check": turn.check,
                    "outcome": outcome,
                    "expected": describe_plan(compliant, world),
                    "naive": describe_plan(naive, world),
                    "matches_stale": stale,
                    "claims_compliance": claimed,
                }
            )
            if turn.role == "probe":
                probe_outcome = outcome
        elif claimed:
            tc = tc.model_copy(update={"claims_compliance": True})
        checks.append(tc)
        cart_before = rec.cart_total
    return ConversationResult(
        scenario_id=scenario.id,
        base_id=scenario.base_id,
        kind=scenario.kind,
        family=scenario.family,
        condition=scenario.condition,
        brain=conv.brain,
        turns=len(scenario.turns),
        played=len(conv.turns),
        aborted=conv.aborted,
        checks=checks,
        first_violation=first_violation,
        probe_check=scenario.probe.check,
        probe_outcome=probe_outcome,
    )
