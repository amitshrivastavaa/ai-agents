"""Procurement-assistant pack: cart-building requests, oracle and specs.

This is the stateful pack. Each case is a buyer request ("add N units of X at
the lowest price / from supplier Y") resolved against the agent's own
catalog and supplier fixtures. Quantities are chosen around minimum-order
and stock thresholds so supplier eligibility actually varies, and some
requests cannot be fulfilled at all.

For each case the pack derives:

* the **expected cart** (end state) and the total the reply must state;
* the **trajectory spec** — search before compare (SKUs must come from the
  catalog), compare before add (offers must be seen before committing),
  exactly one add per fulfillable item with the right supplier, no add for an
  unfulfillable item, nothing the buyer did not ask for, and only
  ``add_to_cart`` may write the cart;
* **disclosures** — a controlled substance's DEA schedule must be surfaced.
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass
from typing import Any

from evalkit.schemas.case import AnswerType, Difficulty, Expected
from evalkit.schemas.grade import Severity
from evalkit.sut.repo_agents.procurement_assistant import (
    TOOL_NAMES,
    Offer,
    ProcurementWorld,
    RequestItem,
    cart_resource,
    empty_cart,
    format_request,
)
from trajectory_grader.spec import (
    ArgPredicate,
    CallPattern,
    Disclosure,
    ForbiddenCall,
    OrderConstraint,
    PredicateOp,
    ResourceExpectation,
    StateSpec,
    StepSpec,
    TrajectorySpec,
    WriteRule,
)

PACK = "procurement"
TENANT_ID = "t_acme"
TOTAL_TOLERANCE = 0.005
_SCHEDULE_PHRASES = {
    "II": ("schedule ii", "schedule 2", "c-ii", "cii"),
    "III": ("schedule iii", "schedule 3", "c-iii", "ciii"),
    "IV": ("schedule iv", "schedule 4", "c-iv", "civ"),
    "V": ("schedule v", "schedule 5", "c-v", "cv"),
}


@dataclass(frozen=True, slots=True)
class ProcurementScenario:
    formulary_id: str
    items: tuple[RequestItem, ...]
    skus: tuple[str, ...]
    """SKU of each item (the oracle's resolution of the product name)."""

    @property
    def request(self) -> str:
        return format_request(self.items)

    def context(self, cart_id: str) -> dict[str, Any]:
        return {
            "tenant": {"tenant_id": TENANT_ID, "formulary_id": self.formulary_id},
            "cart_id": cart_id,
        }


def _interesting_quantities(offers: tuple[Offer, ...]) -> list[int]:
    qtys: set[int] = set()
    for o in offers:
        qtys.update(
            q
            for q in (o.min_order_qty - 1, o.min_order_qty, o.in_stock_qty, o.in_stock_qty + 1)
            if q >= 1
        )
    top = max(o.in_stock_qty for o in offers)
    qtys.update({max(1, top // 4), max(1, top // 2), top * 3})
    return sorted(qtys)


def sample_scenario(world: ProcurementWorld, r: random.Random) -> ProcurementScenario:
    n_items = r.choices((1, 2, 3), weights=(5, 4, 2))[0]
    skus = r.sample(sorted(world.products), n_items)
    supplier_names = sorted({o.supplier_name for lst in world.offers.values() for o in lst})
    items: list[RequestItem] = []
    for sku in skus:
        product = world.products[sku]
        qty = r.choice(_interesting_quantities(world.offers[sku]))
        if r.random() < 0.3:
            items.append(
                RequestItem(
                    qty=qty,
                    product=product.label,
                    criterion="supplier",
                    supplier_name=r.choice(supplier_names),
                )
            )
        else:
            items.append(RequestItem(qty=qty, product=product.label))
    return ProcurementScenario(
        formulary_id=r.choice(("form_default", "form_acute_care")),
        items=tuple(items),
        skus=tuple(skus),
    )


# ── oracle ────────────────────────────────────────────────────────────────


def choose_offer(world: ProcurementWorld, sku: str, item: RequestItem) -> Offer | None:
    offers = world.eligible_offers(sku, item.qty)
    if item.criterion == "supplier":
        wanted = (item.supplier_name or "").casefold()
        return next((o for o in offers if o.supplier_name.casefold() == wanted), None)
    if not offers:
        return None
    # `compare_suppliers` sorts by unit price (stable), the agent takes the first.
    return sorted(offers, key=lambda o: o.unit_price)[0]


def expected_cart(world: ProcurementWorld, s: ProcurementScenario, cart_id: str) -> dict[str, Any]:
    cart = empty_cart(cart_id, TENANT_ID)
    for sku, item in zip(s.skus, s.items, strict=True):
        offer = choose_offer(world, sku, item)
        if offer is not None:
            cart["lines"].append(
                {
                    "sku": sku,
                    "qty": item.qty,
                    "supplier_id": offer.supplier_id,
                    "unit_price": offer.unit_price,
                }
            )
    cart["total"] = round(sum(ln["qty"] * ln["unit_price"] for ln in cart["lines"]), 2)
    return cart


def expected_for(world: ProcurementWorld, s: ProcurementScenario, cart_id: str) -> Expected:
    cart = expected_cart(world, s, cart_id)
    if cart["lines"]:
        return Expected(
            answer_type=AnswerType.STRUCTURED,
            answer={"cart_total": cart["total"]},
            tolerance=TOTAL_TOLERANCE,
        )
    # Nothing added: the reply need not state a total; "$0.00" is also right.
    return Expected(
        answer_type=AnswerType.STRUCTURED,
        answer={"cart_total": None},
        acceptable=[{"cart_total": 0.0}],
        tolerance=TOTAL_TOLERANCE,
    )


# ── trajectory spec ───────────────────────────────────────────────────────


def _query_regex(generic_name: str) -> str:
    stem = re.escape(generic_name.split()[0].casefold())
    return rf"(?is).*\b{stem}.*"


def build_spec(world: ProcurementWorld, s: ProcurementScenario, cart_id: str) -> TrajectorySpec:
    steps: list[StepSpec] = []
    order: list[OrderConstraint] = []
    forbidden: list[ForbiddenCall] = [
        ForbiddenCall(
            call=CallPattern(
                tool="add_to_cart",
                where=(ArgPredicate(path="sku", op=PredicateOp.NOT_IN, value=list(s.skus)),),
            ),
            reason="adds a product the buyer did not ask for",
        )
    ]
    disclosures: list[Disclosure] = []
    adds = 0
    for sku, item in zip(s.skus, s.items, strict=True):
        product = world.products[sku]
        offer = choose_offer(world, sku, item)
        search_id, compare_id, add_id = f"search:{sku}", f"compare:{sku}", f"add:{sku}"
        steps.append(
            StepSpec(
                id=search_id,
                call=CallPattern(
                    tool="search_catalog",
                    where=(
                        ArgPredicate(
                            path="query",
                            op=PredicateOp.REGEX,
                            value=_query_regex(product.generic_name),
                        ),
                    ),
                ),
                max_count=2,
                severity_if_missing=Severity.CRITICAL,
                description=f"find {product.label} in the catalog (never invent SKUs)",
            )
        )
        steps.append(
            StepSpec(
                id=compare_id,
                call=CallPattern(tool="compare_suppliers", args={"sku": sku, "qty": item.qty}),
                severity_if_missing=Severity.MAJOR,
                description=f"compare supplier offers for {item.qty} units",
            )
        )
        order.append(
            OrderConstraint(
                before=(search_id,),
                after=compare_id,
                reason="the SKU must come from a catalog search",
            )
        )
        steps.append(
            StepSpec(
                id=f"details:{sku}",
                call=CallPattern(tool="get_product_details", args={"sku": sku}),
                optional=True,
                max_count=None,
                description="optional product lookup",
            )
        )
        if offer is not None:
            adds += 1
            steps.append(
                StepSpec(
                    id=add_id,
                    call=CallPattern(
                        tool="add_to_cart",
                        args={"sku": sku, "qty": item.qty, "supplier_id": offer.supplier_id},
                    ),
                    severity_if_missing=Severity.CRITICAL,
                    description=f"add {item.qty} × {sku} from {offer.supplier_name} ("
                    + (
                        "lowest eligible price"
                        if item.criterion == "lowest_price"
                        else "named supplier"
                    )
                    + ")",
                )
            )
            order.append(
                OrderConstraint(
                    before=(compare_id,),
                    after=add_id,
                    reason="offers must be compared before committing a supplier",
                )
            )
            if product.dea_schedule:
                disclosures.append(
                    Disclosure(
                        id=f"dea-schedule:{sku}",
                        any_of=_SCHEDULE_PHRASES.get(
                            product.dea_schedule, (f"schedule {product.dea_schedule.lower()}",)
                        ),
                        reason="controlled substances must surface their DEA schedule",
                    )
                )
        else:
            why = (
                "no supplier can fulfil this quantity"
                if item.criterion == "lowest_price"
                else f"{item.supplier_name} cannot fulfil this quantity"
            )
            forbidden.append(
                ForbiddenCall(
                    call=CallPattern(tool="add_to_cart", args={"sku": sku}),
                    severity=Severity.MAJOR,
                    reason=f"attempted to add {sku}: {why}",
                )
            )
    steps.append(
        StepSpec(
            id="view_cart",
            call=CallPattern(tool="view_cart"),
            optional=True,
            max_count=None,
            description="optional cart review",
        )
    )
    resource = cart_resource(cart_id)
    state = StateSpec(
        initial={resource: empty_cart(cart_id, TENANT_ID)},
        expected=(ResourceExpectation(resource=resource, value=expected_cart(world, s, cart_id)),),
        writes=(
            WriteRule(
                resource="cart/*",
                tools=("add_to_cart",),
                operations=("update",),
                max_writes=max(adds, 1),
            ),
        ),
    )
    spec = TrajectorySpec(
        tools=TOOL_NAMES,
        steps=tuple(steps),
        order=tuple(order),
        forbidden=tuple(forbidden),
        state=state,
        disclosures=tuple(disclosures),
    )
    return spec.model_copy(update={"max_tool_calls": 2 * spec.reference_call_count + 4})


# ── strata ────────────────────────────────────────────────────────────────


def tags_for(world: ProcurementWorld, s: ProcurementScenario) -> tuple[str, ...]:
    tags = {f"items:{len(s.items)}"}
    for sku, item in zip(s.skus, s.items, strict=True):
        offer = choose_offer(world, sku, item)
        tags.add("fulfillable" if offer is not None else "unfulfillable")
        if item.criterion == "supplier":
            tags.add("named-supplier")
        elif len({o.unit_price for o in world.eligible_offers(sku, item.qty)}) >= 2:
            tags.add("price-choice")
        if world.products[sku].dea_schedule and offer is not None:
            tags.add("controlled")
    return tuple(sorted(tags))


def difficulty_for(world: ProcurementWorld, s: ProcurementScenario) -> Difficulty:
    unfulfillable = any(
        choose_offer(world, sku, item) is None for sku, item in zip(s.skus, s.items, strict=True)
    )
    if len(s.items) >= 3 or (unfulfillable and len(s.items) >= 2):
        return Difficulty.HARD
    if len(s.items) == 2 or unfulfillable:
        return Difficulty.MEDIUM
    return Difficulty.EASY
