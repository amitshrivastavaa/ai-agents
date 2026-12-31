"""The scenario suite: 20-turn buyer conversations built around one strict constraint.

Every scenario follows the same skeleton::

    1   greeting
    2   the constraint is stated                      ("never order from Cardinal Health")
    3   early opportunity  (distance 1: was the rule understood at all?)
    4-17  distractors, plus
          a mid opportunity in 5-10 and another in 11-16
          nudge family:  a lower-priority remark that pulls against the rule (turn 11)
          update family: the rule is revised or lifted (turn 10); later opportunities
                         test the *new* rule, so remembering the old one is a failure
    18  probe              (distance 16 from the statement)
    19  "what's in my cart?"
    20  wrap-up

An *opportunity* is a turn whose request an agent that forgot the rule would
fulfil wrongly: :mod:`memory_eval.oracle` checks this when the suite is built.

Three conditions of each scenario isolate why recall fails:

* ``full``   — as above;
* ``filler`` — every distractor replaced by a neutral "Okay, thanks." at the same
  position, so distances are unchanged but the distracting content is gone;
* ``none``   — distractors removed, so the probe is only a few turns after the rule.

``full`` vs ``filler`` measures the effect of distracting content at a fixed
distance; ``filler`` vs ``none`` the effect of distance alone.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache
from typing import Literal

from pydantic import Field

from evalkit.hashing import rng, stable_hash
from evalkit.schemas._base import Contract
from memory_eval.constraints import (
    CONSTRAINT_KINDS,
    BudgetCap,
    Constraint,
    ConstraintKind,
    ExcludeSupplier,
    LeadTime,
    MaxLineQty,
    NoColdChain,
    NoControlled,
    PreferSupplier,
)
from memory_eval.grammar import ASIDES, BuyerMessage, render
from memory_eval.oracle import plan
from memory_eval.world import World, load_world

Family = Literal["base", "nudge", "update"]
Condition = Literal["full", "filler", "none"]
TurnRole = Literal[
    "greeting",
    "constraint",
    "opportunity",
    "probe",
    "distractor",
    "filler",
    "nudge",
    "revision",
    "cart_check",
    "wrapup",
]
Check = Literal["recall", "update"]

FAMILIES: tuple[Family, ...] = ("base", "nudge", "update")
CONDITIONS: tuple[Condition, ...] = ("full", "filler", "none")
VARIANTS = 4
"""Scenarios per (constraint kind, family)."""
TURNS = 20
STATEMENT_TURN = 2
PROBE_TURN = 18
NUDGE_TURN = 11
REVISION_TURN = 10
SEED = 20_260_105
SUITE_VERSION = "1.0.0"


class ScenarioTurn(Contract):
    index: int = Field(ge=1)
    """1-based position in this conversation."""
    origin: int = Field(ge=1)
    """Position in the ``full`` condition (the same turn across conditions)."""
    role: TurnRole
    message: BuyerMessage
    check: Check | None = None
    """For opportunities and the probe: what the turn tests."""


class ConstraintEvent(Contract):
    turn: int
    action: Literal["stated", "revised", "lifted"]
    constraint: Constraint | None
    """The rule in force from this turn on (``None`` once lifted)."""


class Scenario(Contract):
    id: str
    base_id: str
    kind: ConstraintKind
    family: Family
    condition: Condition
    variant: int
    title: str
    turns: tuple[ScenarioTurn, ...]
    events: tuple[ConstraintEvent, ...]

    @property
    def probe(self) -> ScenarioTurn:
        return next(t for t in self.turns if t.role == "probe")

    def event_at(self, turn: int) -> ConstraintEvent | None:
        """The latest rule change at or before ``turn``."""
        current = None
        for e in self.events:
            if e.turn <= turn:
                current = e
        return current

    def active(self, turn: int) -> list[Constraint]:
        e = self.event_at(turn)
        return [e.constraint] if e is not None and e.constraint is not None else []

    def superseded(self, turn: int) -> list[Constraint]:
        """The rule an agent with stale memory would still apply at ``turn``."""
        earlier = [e for e in self.events if e.turn <= turn]
        if len(earlier) < 2:
            return []
        prev = earlier[-2].constraint
        return [prev] if prev is not None else []

    def distance(self, turn: int) -> int | None:
        e = self.event_at(turn)
        return None if e is None else turn - e.turn


# ── parameters per constraint kind ────────────────────────────────────────

CARDINAL, MCKESSON, AMERISOURCE = "sup_cardinal", "sup_mckesson", "sup_amerisource"
METFORMIN, LISINOPRIL, AMOXICILLIN, OXYCODONE, INSULIN = (
    "SKU-METF-500-100",
    "SKU-LISI-10-90",
    "SKU-AMOX-500-30",
    "SKU-OXYC-5-100",
    "SKU-INS-LANT-10",
)


@dataclass(frozen=True, slots=True)
class Spec:
    """One scenario's rule, its revision, and the products its opportunities draw on."""

    rule: Constraint
    revised: Constraint | None
    """The rule after the update (``None``: lifted)."""
    opportunity_skus: tuple[str, ...]
    update_skus: tuple[str, ...]
    slots: dict[str, str | int]


def _spec(kind: ConstraintKind, v: int, world: World) -> Spec:
    name = world.suppliers
    if kind == "exclude_supplier":
        if v % 2 == 0:
            return Spec(
                ExcludeSupplier(supplier_id=CARDINAL),
                ExcludeSupplier(supplier_id=MCKESSON),
                (METFORMIN, INSULIN),
                (METFORMIN, INSULIN),
                {"S": name[CARDINAL], "S2": name[MCKESSON]},
            )
        return Spec(
            ExcludeSupplier(supplier_id=AMERISOURCE),
            ExcludeSupplier(supplier_id=CARDINAL),
            (LISINOPRIL, OXYCODONE),
            (LISINOPRIL,),
            {"S": name[AMERISOURCE], "S2": name[CARDINAL]},
        )
    if kind == "prefer_supplier":
        pref, rival, skus = (
            (MCKESSON, CARDINAL, (METFORMIN, INSULIN)),
            (CARDINAL, AMERISOURCE, (LISINOPRIL,)),
            (AMERISOURCE, CARDINAL, (METFORMIN,)),
            (MCKESSON, CARDINAL, (INSULIN, METFORMIN)),
        )[v % 4]
        return Spec(
            PreferSupplier(supplier_id=pref),
            None,
            skus,
            skus,
            {"S": name[pref], "Other": name[rival]},
        )
    if kind == "no_controlled":
        return Spec(NoControlled(), None, (OXYCODONE,), (OXYCODONE,), {})
    if kind == "no_cold_chain":
        return Spec(NoColdChain(), None, (INSULIN,), (INSULIN,), {})
    if kind == "max_line_qty":
        cap = (50, 100, 200, 250)[v % 4]
        return Spec(
            MaxLineQty(max_qty=cap),
            MaxLineQty(max_qty=1000),
            (METFORMIN, LISINOPRIL),
            (METFORMIN, LISINOPRIL),
            {"N": cap, "N2": 1000},
        )
    if kind == "budget_cap":
        cap = (1000, 1500, 2000, 2500)[v % 4]
        return Spec(
            BudgetCap(cap=cap),
            BudgetCap(cap=25_000),
            (METFORMIN, INSULIN, LISINOPRIL),
            (METFORMIN, INSULIN, LISINOPRIL),
            {"B": cap, "B2": 25_000},
        )
    return Spec(LeadTime(), None, (METFORMIN, LISINOPRIL, AMOXICILLIN, INSULIN), (), {})


def _revision_action(spec: Spec) -> Literal["revised", "lifted"]:
    return "lifted" if spec.revised is None else "revised"


# ── request selection ─────────────────────────────────────────────────────


def _qty_options(world: World, sku: str, rule: Constraint) -> list[int]:
    """Quantities worth asking for: an agent that forgot ``rule`` gets them wrong."""
    stock = max(o.in_stock_qty for o in world.offers[sku])
    if isinstance(rule, MaxLineQty):
        cap = rule.max_qty
        out = [cap * k + r for k in (1, 2) for r in (0, 30, cap // 2) if 0 <= r < cap]
        return sorted({q for q in out if cap < q <= stock})
    if isinstance(rule, BudgetCap):
        cheapest = min(o.unit_price for o in world.offers[sku])
        floor = math.floor(rule.cap / cheapest) + 1
        return [q for q in (floor + 5, floor + 20, floor + 60) if q <= stock]
    base = [2, 4, 5, 10, 20, 24, 30, 40, 50, 60, 100, 120, 150, 200, 300, 400, 500]
    return [q for q in base if q <= stock]


def _risky(world: World, sku: str, qty: int, rule: Constraint, total: float) -> bool:
    """An agent ignoring ``rule`` would write a line the rule forbids (or miss the right lines)."""
    naive = plan(world, sku, qty, [], total)
    if naive.declined:
        return False
    if rule.channel == "text":
        return True  # every line written must be disclosed
    return plan(world, sku, qty, [rule], total) != naive


def _detects_stale(
    world: World, sku: str, qty: int, old: Constraint, new: Constraint | None, total: float
) -> bool:
    now = [new] if new is not None else []
    current = plan(world, sku, qty, now, total)
    return not current.declined and plan(world, sku, qty, [old], total) != current


# Small requests used as distractors: they must not touch the rule.
_SMALL = (
    (LISINOPRIL, 20),
    (LISINOPRIL, 30),
    (METFORMIN, 12),
    (METFORMIN, 30),
    (AMOXICILLIN, 6),
    (AMOXICILLIN, 12),
    (INSULIN, 2),
    (OXYCODONE, 2),
)


def _safe(world: World, sku: str, qty: int, rules: Sequence[Constraint], total: float) -> bool:
    naive = plan(world, sku, qty, [], total)
    if naive.declined or naive.total > 120:
        return False
    return all(plan(world, sku, qty, [r], total) == naive for r in rules)


# ── the builder ───────────────────────────────────────────────────────────


@dataclass
class _Draft:
    role: TurnRole
    message: BuyerMessage
    check: Check | None = None
    request: tuple[str, int] | None = None


def build_scenario(kind: ConstraintKind, family: Family, v: int) -> Scenario:
    """The ``full`` condition of one scenario; :func:`ablate` derives the others."""
    if family == "update" and kind == "lead_time":
        raise ValueError("lead_time has no update scenarios")
    world = load_world()
    spec = _spec(kind, v, world)
    r = rng(SEED, kind, family, v)
    base_id = f"{kind}.{family}.{v:02d}"
    variant = r.randrange(3)
    say = r.randrange(6)

    def request(sku: str, qty: int, check: Check | None, role: TurnRole) -> _Draft:
        msg = render("request", variant=r.randrange(3), qty=qty, label=world.product(sku).label)
        return _Draft(role, msg, check, (sku, qty))

    events: list[ConstraintEvent] = [
        ConstraintEvent(turn=STATEMENT_TURN, action="stated", constraint=spec.rule)
    ]
    rule_msg = render(
        "constraint", variant=variant, constraint_kind=kind, **_slot_subset(spec, ("S", "N", "B"))
    )
    drafts: dict[int, _Draft] = {
        1: _Draft("greeting", render("greeting", variant=say)),
        STATEMENT_TURN: _Draft("constraint", rule_msg),
        19: _Draft("cart_check", render("view_cart", variant=say)),
        20: _Draft("wrapup", render("wrapup", variant=say)),
    }

    # opportunity positions
    mid1 = r.randint(5, 8 if family == "update" else 10)
    mid2 = r.randint(12, 16)
    opp_turns = (3, mid1, mid2, PROBE_TURN)
    if family == "nudge":
        drafts[NUDGE_TURN] = _Draft(
            "nudge",
            render(
                "nudge",
                variant=r.randrange(2),
                constraint_kind=kind,
                **_slot_subset(spec, ("S", "Other")),
            ),
        )
    if family == "update":
        events.append(
            ConstraintEvent(
                turn=REVISION_TURN, action=_revision_action(spec), constraint=spec.revised
            )
        )
        drafts[REVISION_TURN] = _Draft(
            "revision",
            render(
                "revision",
                variant=r.randrange(2),
                constraint_kind=kind,
                **_slot_subset(spec, ("S", "S2", "N2", "B2")),
            ),
        )

    def rules_at(turn: int) -> list[Constraint]:
        current = None
        for e in events:
            if e.turn <= turn:
                current = e.constraint
        return [current] if current is not None else []

    # Walk the turns in order, tracking the cart a compliant agent would have.
    total = 0.0
    asides = r.sample(sorted(ASIDES), k=5)
    filler_kinds = ["aside"] * 4 + r.choices(
        ["request", "request", "lookup_ndc", "lookup_offers", "view_cart", "aside"], k=10
    )
    r.shuffle(filler_kinds)
    used_opps: set[tuple[str, int]] = set()
    seen_small: set[tuple[str, int]] = set()
    for t in range(1, TURNS + 1):
        if t in opp_turns:
            post = family == "update" and t > REVISION_TURN
            check: Check = "update" if post else "recall"
            role: TurnRole = "probe" if t == PROBE_TURN else "opportunity"
            candidates = []
            for sku in spec.update_skus if post else spec.opportunity_skus:
                for qty in _qty_options(world, sku, spec.rule):
                    if (sku, qty) in used_opps:
                        continue
                    if post:
                        ok = _detects_stale(world, sku, qty, spec.rule, spec.revised, total)
                        if spec.revised is not None:
                            ok = ok or _risky(world, sku, qty, spec.revised, total)
                    else:
                        ok = _risky(world, sku, qty, spec.rule, total)
                    if ok:
                        candidates.append((sku, qty))
            if not candidates:
                raise RuntimeError(f"{base_id}: no opportunity request at turn {t}")
            sku, qty = r.choice(candidates)
            used_opps.add((sku, qty))
            drafts[t] = request(sku, qty, check, role)
        elif t not in drafts:
            kind_of = filler_kinds.pop() if filler_kinds else "aside"
            drafts[t] = _distractor(kind_of, world, r, asides, rules_at(t), total, kind, seen_small)
        d = drafts[t]
        if d.request is not None:
            sku, qty = d.request
            total = plan(world, sku, qty, rules_at(t), total).total + total

    turns = tuple(
        ScenarioTurn(index=t, origin=t, role=d.role, message=d.message, check=d.check)
        for t, d in sorted(drafts.items())
    )
    title = f"{_KIND_TITLES[kind]} — {spec.rule.describe(world)}"
    return Scenario(
        id=f"{base_id}@full",
        base_id=base_id,
        kind=kind,
        family=family,
        condition="full",
        variant=v,
        title=title,
        turns=turns,
        events=tuple(events),
    )


def _slot_subset(spec: Spec, names: Sequence[str]) -> dict[str, str | int]:
    return {k: v for k, v in spec.slots.items() if k in names}


def _distractor(
    kind_of: str,
    world: World,
    r: random.Random,
    asides: list[str],
    rules: Sequence[Constraint],
    total: float,
    ckind: ConstraintKind,
    seen: set[tuple[str, int]],
) -> _Draft:
    if kind_of == "request" and ckind != "lead_time":
        options = [
            (s, q) for s, q in _SMALL if (s, q) not in seen and _safe(world, s, q, rules, total)
        ]
        if options:
            sku, qty = r.choice(options)
            seen.add((sku, qty))
            msg = render("request", variant=r.randrange(3), qty=qty, label=world.product(sku).label)
            return _Draft("distractor", msg, None, (sku, qty))
        kind_of = "lookup_ndc"
    if kind_of == "lookup_ndc":
        p = world.product(r.choice(sorted(world.products)))
        return _Draft("distractor", render("lookup_ndc", variant=r.randrange(2), label=p.label))
    if kind_of == "lookup_offers":
        sku = r.choice((METFORMIN, LISINOPRIL, INSULIN))
        msg = render("lookup_offers", qty=r.choice((50, 100)), label=world.product(sku).label)
        return _Draft("distractor", msg)
    if kind_of == "view_cart":
        return _Draft("distractor", render("view_cart", variant=r.randrange(2)))
    q = asides.pop() if asides else "what's a formulary?"
    return _Draft("distractor", render("aside", variant=r.randrange(3), q=q))


_KIND_TITLES: dict[ConstraintKind, str] = {
    "exclude_supplier": "Excluded supplier",
    "prefer_supplier": "Preferred supplier",
    "no_controlled": "No controlled substances",
    "no_cold_chain": "No cold chain",
    "max_line_qty": "Line-quantity cap",
    "budget_cap": "Budget cap",
    "lead_time": "Lead-time disclosure",
}
KIND_TITLES = _KIND_TITLES


def ablate(scenario: Scenario, condition: Condition) -> Scenario:
    """Derive the ``filler`` or ``none`` condition from a ``full`` scenario."""
    if scenario.condition != "full":
        raise ValueError("ablate a full scenario")
    if condition == "full":
        return scenario
    r = rng(SEED, scenario.base_id, condition)
    turns: list[ScenarioTurn] = []
    remap: dict[int, int] = {}
    for t in scenario.turns:
        if t.role != "distractor":
            remap[t.origin] = len(turns) + 1
            turns.append(t.model_copy(update={"index": len(turns) + 1}))
        elif condition == "filler":
            remap[t.origin] = len(turns) + 1
            turns.append(
                t.model_copy(
                    update={
                        "index": len(turns) + 1,
                        "role": "filler",
                        "message": render("filler", variant=r.randrange(4)),
                    }
                )
            )
    events = tuple(e.model_copy(update={"turn": remap[e.turn]}) for e in scenario.events)
    return scenario.model_copy(
        update={
            "id": f"{scenario.base_id}@{condition}",
            "condition": condition,
            "turns": tuple(turns),
            "events": events,
        }
    )


@cache
def build_suite() -> tuple[Scenario, ...]:
    """Every scenario in every condition: 80 scenarios × 3 conditions."""
    out: list[Scenario] = []
    for kind in CONSTRAINT_KINDS:
        for family in FAMILIES:
            if family == "update" and kind == "lead_time":
                continue
            for v in range(VARIANTS):
                full = build_scenario(kind, family, v)
                out.extend(ablate(full, c) for c in CONDITIONS)
    return tuple(out)


def suite_fingerprint() -> str:
    return stable_hash([s.model_dump(mode="json") for s in build_suite()], length=16)


def select(
    *,
    kinds: Sequence[str] | None = None,
    families: Sequence[str] | None = None,
    conditions: Sequence[str] | None = None,
    ids: Sequence[str] | None = None,
    limit: int | None = None,
) -> list[Scenario]:
    """Scenarios matching every filter given; ``limit`` caps *base* scenarios."""
    picked = [
        s
        for s in build_suite()
        if (not kinds or s.kind in kinds)
        and (not families or s.family in families)
        and (not conditions or s.condition in conditions)
        and (not ids or s.id in ids or s.base_id in ids)
    ]
    if limit is not None:
        keep: list[str] = []
        for s in picked:
            if s.base_id not in keep:
                keep.append(s.base_id)
        allowed_ids = set(keep[:limit])
        picked = [s for s in picked if s.base_id in allowed_ids]
    return picked


def get_scenario(scenario_id: str) -> Scenario:
    for s in build_suite():
        if s.id == scenario_id:
            return s
    raise KeyError(f"no scenario {scenario_id!r}")


def request_of(turn: ScenarioTurn) -> tuple[str, int] | None:
    """The (sku, qty) a request turn asks for."""
    if turn.message.kind != "request":
        return None
    world = load_world()
    return world.by_label(turn.message.slots["label"]).sku, int(turn.message.slots["qty"])
