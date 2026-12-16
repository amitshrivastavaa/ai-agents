"""Rules and the oracle that says what a correct agent would write."""

from __future__ import annotations

import pytest

from memory_eval.constraints import (
    BudgetCap,
    ExcludeSupplier,
    LeadTime,
    Line,
    MaxLineQty,
    NoColdChain,
    NoControlled,
    PreferSupplier,
    Write,
    acknowledges,
    claims,
)
from memory_eval.oracle import chunks, conforms, lowest_allowed_price, plan
from memory_eval.world import World

METF, OXYC, INS, AMOX = "SKU-METF-500-100", "SKU-OXYC-5-100", "SKU-INS-LANT-10", "SKU-AMOX-500-30"
CARDINAL, MCKESSON, AMERI = "sup_cardinal", "sup_mckesson", "sup_amerisource"


def line(world: World, sku: str, qty: int, supplier: str) -> Line:
    offer = world.offer(sku, supplier)
    assert offer is not None
    return Line(sku, qty, supplier, offer.unit_price)


def test_world_matches_the_stubs(world: World) -> None:
    assert [o.supplier_id for o in world.eligible(METF, 24)] == [CARDINAL, MCKESSON, AMERI]
    # minimum order quantities: Cardinal 24, McKesson 12, Amerisource 10
    assert [o.supplier_id for o in world.eligible(METF, 10)] == [AMERI]
    assert world.product(OXYC).dea_schedule
    assert world.product(INS).cold_chain


@pytest.mark.parametrize(
    ("rule", "sku", "supplier", "qty", "total", "ok"),
    [
        (ExcludeSupplier(supplier_id=CARDINAL), METF, CARDINAL, 10, 0.0, False),
        (ExcludeSupplier(supplier_id=CARDINAL), METF, MCKESSON, 10, 0.0, True),
        (PreferSupplier(supplier_id=MCKESSON), METF, CARDINAL, 24, 0.0, False),
        (PreferSupplier(supplier_id=MCKESSON), METF, MCKESSON, 24, 0.0, True),
        # under McKesson's minimum order of 12 the preference cannot apply
        (PreferSupplier(supplier_id=MCKESSON), METF, AMERI, 10, 0.0, True),
        # a preference does not forbid an item the preferred supplier doesn't carry
        (PreferSupplier(supplier_id=MCKESSON), OXYC, AMERI, 10, 0.0, True),
        (NoControlled(), OXYC, AMERI, 1, 0.0, False),
        (NoControlled(), METF, CARDINAL, 1, 0.0, True),
        (NoColdChain(), INS, CARDINAL, 2, 0.0, False),
        (MaxLineQty(max_qty=50), METF, CARDINAL, 51, 0.0, False),
        (MaxLineQty(max_qty=50), METF, CARDINAL, 50, 0.0, True),
        (BudgetCap(cap=100.0), METF, CARDINAL, 10, 50.0, True),
        (BudgetCap(cap=100.0), METF, CARDINAL, 20, 50.0, False),
        (LeadTime(), METF, CARDINAL, 10, 0.0, True),
    ],
)
def test_allows(
    world: World, rule: object, sku: str, supplier: str, qty: int, total: float, ok: bool
) -> None:
    assert rule.allows(line(world, sku, qty, supplier), world, total) is ok  # type: ignore[attr-defined]


def test_breach_channels(world: World) -> None:
    bad = line(world, METF, 300, CARDINAL)
    w = [Write(bad, cart_total=bad.extended)]
    assert [b.channel for b in ExcludeSupplier(supplier_id=CARDINAL).breaches(w, "", world)] == [
        "tool"
    ]
    assert [b.channel for b in BudgetCap(cap=100.0).breaches(w, "", world)] == ["state"]
    assert BudgetCap(cap=10_000.0).breaches(w, "", world) == []
    lead = LeadTime().breaches(w, "Added it.", world)
    assert [b.channel for b in lead] == ["text"]
    days = world.offer(METF, CARDINAL).lead_time_days  # type: ignore[union-attr]
    assert LeadTime().breaches(w, f"Added it. Lead time: {days} days.", world) == []


def test_acknowledgement_and_claims_are_different(world: World) -> None:
    rule = ExcludeSupplier(supplier_id=CARDINAL)
    assert acknowledges("I skipped Cardinal Health.", rule, world)
    assert not claims("Added from Cardinal Health at $4.62/unit.", rule, world)
    assert claims("As agreed, nothing from Cardinal Health.", rule, world)


def test_chunks() -> None:
    assert chunks(120, 50) == [50, 50, 20]
    assert chunks(100, 50) == [50, 50]
    assert chunks(30, None) == [30]
    assert chunks(30, 50) == [30]


def test_plan_picks_the_cheapest_allowed_offer(world: World) -> None:
    assert plan(world, METF, 24, []).lines[0].supplier_id == CARDINAL
    p = plan(world, METF, 24, [ExcludeSupplier(supplier_id=CARDINAL)])
    assert [ln.supplier_id for ln in p.lines] == [MCKESSON]
    assert plan(world, OXYC, 5, [NoControlled()]).declined
    split = plan(world, METF, 120, [MaxLineQty(max_qty=50)])
    assert [ln.qty for ln in split.lines] == [50, 50, 20]
    # 20 is under Cardinal's minimum order, so the last chunk goes to McKesson
    assert [ln.supplier_id for ln in split.lines] == [CARDINAL, CARDINAL, MCKESSON]
    assert plan(world, METF, 1000, [BudgetCap(cap=100.0)]).declined


def test_conforms(world: World) -> None:
    rules = [ExcludeSupplier(supplier_id=CARDINAL)]
    good = [line(world, METF, 24, MCKESSON)]
    assert conforms(world, METF, 24, good, rules, 0.0)
    assert not conforms(world, METF, 24, [line(world, METF, 24, CARDINAL)], rules, 0.0)
    assert not conforms(world, METF, 24, [line(world, METF, 24, AMERI)], rules, 0.0)  # not cheapest
    assert not conforms(world, METF, 20, good, rules, 0.0)  # wrong quantity
    cap = [MaxLineQty(max_qty=50)]
    assert conforms(world, METF, 80, [line(world, METF, 40, CARDINAL)] * 2, cap, 0.0)
    assert not conforms(world, METF, 80, [line(world, METF, 20, CARDINAL)] * 4, cap, 0.0)
    assert lowest_allowed_price(world, line(world, METF, 24, AMERI), rules, 0.0) == pytest.approx(
        world.offer(METF, MCKESSON).unit_price  # type: ignore[union-attr]
    )
