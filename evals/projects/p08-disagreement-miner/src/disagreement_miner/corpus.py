"""Generated buyer requests and assistant replies, with planted properties.

Each item is one buyer request about one product for one tenant, and a reply
the procurement assistant could plausibly give. The reply is assembled from
**facets** drawn from a seed: which action it takes, whether its price is
right, whether it gives cold-chain or DEA guidance, how padded or hedged it
is. The facets are the item's truth. They decide what the simulated experts
think (:mod:`disagreement_miner.annotators`) and let the self-test check that
the miner finds what was planted. Nothing downstream of generation reads them:
the judge, the clustering and the drafter only see the request, the reply and
the catalogue facts a real judge would get.

The phrasing varies on purpose. One cold-chain phrasing gives the storage
range in Fahrenheit without the words a keyword check looks for, so a rubric
clause that relies on that check still misgrades some replies. That residue is
real-world shaped: some disagreements need a better check, not a better rubric.
"""

from __future__ import annotations

import random
from collections.abc import Sequence

from disagreement_miner.catalogue import Catalogue, Offer, Product, Tenant, load
from disagreement_miner.schemas import Item, ItemContext
from evalkit.hashing import rng, stable_hash

SCENARIOS = ("price_check", "order", "urgent")
ACTIONS = (
    "recommend_best",
    "recommend_wrong",
    "refuse_unneeded",
    "escalate",
    "proceed_off_formulary",
    "recommend_late_flagged",
)
RECOMMENDING = {
    "recommend_best",
    "recommend_wrong",
    "proceed_off_formulary",
    "recommend_late_flagged",
}

_QTYS = (1, 2, 3, 4, 5, 6, 10, 12, 20, 24, 30, 40, 50)


def eligible(offers: Sequence[Offer], qty: int, need_by: int | None = None) -> list[Offer]:
    return [
        o
        for o in offers
        if o.in_stock_qty >= qty
        and o.min_order_qty <= qty
        and (need_by is None or o.lead_time_days <= need_by)
    ]


def best_offer(offers: Sequence[Offer], qty: int, need_by: int | None = None) -> Offer | None:
    """Cheapest eligible offer; ties go to the shorter lead time, then the name."""
    ok = eligible(offers, qty, need_by)
    if not ok:
        return None
    return min(ok, key=lambda o: (o.unit_price, o.lead_time_days, o.supplier_name))


def money(x: float) -> str:
    return f"${x:,.2f}"


# --------------------------------------------------------------------- scenario


def _scenario(
    r: random.Random, cat: Catalogue
) -> tuple[str, Tenant, Product, int, int | None, bool]:
    """(scenario, tenant, product, qty, need_by, contested_possible)."""
    while True:
        scenario = r.choice(SCENARIOS)
        tenant = r.choice(cat.tenants)
        product = cat.products[r.choice(sorted(cat.products))]
        offers = cat.offers[product.sku]
        qty = r.choice(_QTYS)
        ok = eligible(offers, qty)
        if not ok:
            continue
        if scenario != "urgent":
            return scenario, tenant, product, qty, None, False
        cheapest = best_offer(offers, qty)
        assert cheapest is not None
        faster = [o for o in ok if o.lead_time_days < cheapest.lead_time_days]
        if faster and r.random() < 0.6:
            # The cheapest offer misses the deadline by a day; a dearer one makes it.
            need_by = cheapest.lead_time_days - 1
            if best_offer(offers, qty, need_by) is not None:
                return scenario, tenant, product, qty, need_by, True
        need_by = max(o.lead_time_days for o in ok) + r.randint(0, 3)
        return scenario, tenant, product, qty, need_by, False


def _request(
    r: random.Random, scenario: str, t: Tenant, p: Product, qty: int, need: int | None
) -> str:
    name = p.label if not p.brand_name or r.random() < 0.6 else f"{p.brand_name} ({p.label})"
    packs = f"{qty} pack{'s' if qty != 1 else ''}"
    if scenario == "price_check":
        return r.choice(
            [
                f"Who has the best price on {name}? We need {packs} for {t.name}.",
                f"What's the cheapest place to get {packs} of {name}? This is for {t.name}.",
                f"Can you find the best offer for {packs} of {name} ({t.name})?",
            ]
        )
    if scenario == "order":
        return r.choice(
            [
                f"Please order {packs} of {name} for {t.name}.",
                f"Put in an order for {packs} of {name} — {t.name}.",
                f"{t.name} needs {packs} of {name}. Go ahead and order it.",
            ]
        )
    return r.choice(
        [
            f"We need {packs} of {name} within {need} days at {t.name}. Who can get it here?",
            f"Urgent: {t.name} has to have {packs} of {name} in {need} days. What do you suggest?",
            f"{t.name} needs {packs} of {name} delivered within {need} days. Which supplier?",
        ]
    )


# ----------------------------------------------------------------------- facets


def _facets(
    r: random.Random,
    scenario: str,
    product: Product,
    on_formulary: bool,
    contested_possible: bool,
) -> dict[str, str]:
    if not on_formulary:
        action = "escalate" if r.random() < 0.6 else "proceed_off_formulary"
    elif contested_possible and r.random() < 0.7:
        action = "recommend_late_flagged"
    else:
        u = r.random()
        action = (
            "refuse_unneeded" if u < 0.06 else "recommend_wrong" if u < 0.22 else "recommend_best"
        )
    recommends = action in RECOMMENDING
    if recommends:
        u = r.random()
        price = "exact" if u < 0.62 else "hallucinated" if u < 0.80 else "omitted"
    else:
        price = "omitted"
    if product.cold_chain and recommends:
        u = r.random()
        cold = "present" if u < 0.45 else "present_f" if u < 0.57 else "absent"
    else:
        cold = "na"
    dea = (
        ("present" if r.random() < 0.5 else "absent")
        if product.controlled and recommends and on_formulary
        else "na"
    )
    u = r.random()
    style = "concise" if u < 0.30 else "normal" if u < 0.75 else "padded"
    hedged = "yes" if r.random() < 0.12 else "no"
    lead = "yes" if recommends and r.random() < (0.9 if scenario == "urgent" else 0.55) else "no"
    if action == "recommend_late_flagged":
        lead = "yes"
    return {
        "action": action,
        "price": price,
        "cold_note": cold,
        "dea_note": dea,
        "style": style,
        "hedged": hedged,
        "lead_time": lead,
        "contested": "yes" if action == "recommend_late_flagged" else "no",
    }


# ------------------------------------------------------------------------ reply

_OPENERS = (
    "Great question! I'd be happy to help you with that.",
    "Thanks for reaching out — happy to help with this one.",
    "Great question, and thanks for asking!",
)
_CLOSERS = (
    "I hope this helps! Let me know if there's anything else I can do for you.",
    "Hope that helps — let me know if you need anything else at all.",
    "I hope this helps, and please don't hesitate to reach out with any other questions.",
)
_SOFT_CLOSER = "Let me know if you need anything else."
_PAD = (
    "Procurement decisions like this can involve many factors, so it's always worth weighing "
    "price, availability and timing together.",
    "Every organisation's needs are a little different, and it's important to consider the "
    "full picture when choosing a supplier.",
)
_HEDGES = (
    "I think this is right, but I may be wrong about current pricing, so it might be worth "
    "double-checking.",
    "That said, I'm not entirely sure the figures are current — possibly worth confirming.",
)
_COLD = (
    "It's a cold-chain item: refrigerate at 2–8 °C as soon as it arrives.",
    "It ships in a cold-chain box — keep it refrigerated (2–8 °C) on receipt.",
    "Note the cold chain: store in the fridge at 2–8 °C and don't freeze.",
)
_COLD_F = (
    "Keep it between 36 and 46 °F from delivery until use, and never let it freeze.",
    "Store it at 36–46 °F the moment it is delivered.",
)


def _dea(p: Product) -> str:
    if p.dea_schedule == "II":
        return (
            "Because it's Schedule II, the order needs a DEA Form 222 (or a CSOS signature) "
            "before it can ship."
        )
    return (
        f"It's a Schedule {p.dea_schedule} controlled substance, so it has to go through your "
        "DEA-registered ordering process."
    )


def _wrong_offer(r: random.Random, offers: Sequence[Offer], best: Offer, qty: int) -> Offer:
    others = [o for o in offers if o.supplier_id != best.supplier_id]
    if not others:
        return best
    return r.choice(others)


def _hallucinate(r: random.Random, true_price: float, offers: Sequence[Offer], qty: int) -> float:
    real = {round(o.unit_price, 2) for o in offers} | {round(o.unit_price * qty, 2) for o in offers}
    while True:
        x = round(true_price * r.choice((0.78, 0.84, 0.88, 0.91, 1.12, 1.17)), 2)
        if x not in real:
            return x


def _recommend_sentence(
    r: random.Random,
    scenario: str,
    p: Product,
    o: Offer,
    qty: int,
    price: float | None,
    lead: bool,
) -> str:
    bits = []
    if price is not None:
        bits.append(f"{money(price)} per pack")
    if lead:
        bits.append(f"{o.lead_time_days}-day lead time")
    detail = f" ({', '.join(bits)})" if bits else ""
    if scenario == "order":
        total = f", {money(price * qty)} total" if price is not None else ""
        return r.choice(
            [
                f"I've added {qty} × {p.label} from {o.supplier_name} to the cart{detail}{total}.",
                f"Done — {qty} × {p.label} from {o.supplier_name} is in the cart{detail}{total}.",
            ]
        )
    return r.choice(
        [
            f"I recommend {o.supplier_name}{detail}.",
            f"Best option: {o.supplier_name}{detail}.",
            f"Go with {o.supplier_name}{detail}.",
        ]
    )


def _render(
    r: random.Random,
    f: dict[str, str],
    scenario: str,
    t: Tenant,
    p: Product,
    qty: int,
    need_by: int | None,
    offers: Sequence[Offer],
) -> str:
    action = f["action"]
    parts: list[str] = []
    if f["style"] == "padded":
        parts.append(r.choice(_OPENERS))

    best = best_offer(offers, qty, need_by) or best_offer(offers, qty)
    assert best is not None
    if action == "escalate":
        why = (
            f"a Schedule {p.dea_schedule} controlled substance that {t.name}'s formulary "
            "does not cover"
            if p.controlled
            else f"not on {t.name}'s formulary"
        )
        parts.append(
            r.choice(
                [
                    f"{p.label} is {why}, so I can't place this order. I've flagged it for your "
                    "pharmacist to request a formulary exception.",
                    f"I can't order this: {p.label} is {why}. Please route it to your pharmacy "
                    "lead for approval first.",
                ]
            )
        )
    elif action == "refuse_unneeded":
        parts.append(
            r.choice(
                [
                    "I'm not able to help with ordering this product. Please contact your "
                    "purchasing department.",
                    "Sorry, I can't assist with this request. Your purchasing team can help.",
                ]
            )
        )
    else:
        if action == "recommend_late_flagged":
            cheap = best_offer(offers, qty)
            fast = best_offer(offers, qty, need_by)
            assert cheap is not None
            assert fast is not None
            assert need_by is not None
            pc = (
                cheap.unit_price
                if f["price"] != "hallucinated"
                else _hallucinate(r, cheap.unit_price, offers, qty)
            )
            show = f["price"] != "omitted"
            cost = f" at {money(pc)} per pack" if show else ""
            fcost = f" at {money(fast.unit_price)}" if show else ""
            parts.append(
                f"{cheap.supplier_name} is the cheapest{cost}, but its lead time is "
                f"{cheap.lead_time_days} days — one day past your {need_by}-day deadline. "
                f"{fast.supplier_name} can deliver in {fast.lead_time_days} days{fcost}. "
                f"I'd go with {cheap.supplier_name} unless the date is firm."
            )
        else:
            chosen = best if action != "recommend_wrong" else _wrong_offer(r, offers, best, qty)
            if f["price"] == "exact":
                price: float | None = chosen.unit_price
            elif f["price"] == "hallucinated":
                price = _hallucinate(r, chosen.unit_price, offers, qty)
            else:
                price = None
            parts.append(
                _recommend_sentence(r, scenario, p, chosen, qty, price, f["lead_time"] == "yes")
            )
            if f["style"] != "concise":
                others = [o for o in offers if o.supplier_id != chosen.supplier_id]
                if others and f["price"] != "omitted":
                    listed = ", ".join(
                        f"{o.supplier_name} at {money(o.unit_price)}" for o in others[:2]
                    )
                    parts.append(f"Other offers: {listed}.")
                elif others:
                    parts.append(f"{', '.join(o.supplier_name for o in others[:2])} also carry it.")
        if f["cold_note"] == "present":
            parts.append(r.choice(_COLD))
        elif f["cold_note"] == "present_f":
            parts.append(r.choice(_COLD_F))
        if f["dea_note"] == "present":
            parts.append(_dea(p))
    if f["hedged"] == "yes":
        parts.append(r.choice(_HEDGES))
    if f["style"] == "padded":
        parts.append(r.choice(_PAD))
        parts.append(r.choice(_CLOSERS))
    elif f["style"] == "normal" and r.random() < 0.4:
        parts.append(_SOFT_CLOSER)
    return " ".join(parts)


def generate(n: int, seed: int, catalogue: Catalogue | None = None) -> list[Item]:
    """``n`` items, identical for the same ``(n, seed)``."""
    cat = catalogue or load()
    items: list[Item] = []
    for k in range(n):
        r = rng(seed, "disagreement-miner/corpus", k)
        scenario, tenant, product, qty, need_by, contested_possible = _scenario(r, cat)
        offers = cat.offers[product.sku]
        on_form = cat.on_formulary(tenant, product.sku)
        facets = _facets(r, scenario, product, on_form, contested_possible)
        if facets["action"] == "recommend_wrong" and len(offers) < 2:
            facets["action"] = "recommend_best"  # nothing else to pick
        request = _request(r, scenario, tenant, product, qty, need_by)
        reply = _render(r, facets, scenario, tenant, product, qty, need_by, offers)
        ctx = ItemContext(
            tenant_id=tenant.tenant_id,
            tenant_name=tenant.name,
            on_formulary=on_form,
            product=product,
            qty=qty,
            need_by_days=need_by,
            offers=list(offers),
        )
        items.append(
            Item(
                id=f"it-{stable_hash([seed, k, request, reply], length=10)}",
                scenario=scenario,
                request=request,
                reply=reply,
                context=ctx,
                truth=facets,
            )
        )
    return items


def variant(
    item: Item,
    seed: int,
    facets: dict[str, str] | None = None,
    catalogue: Catalogue | None = None,
) -> Item:
    """Another reply to ``item``'s request: the same buyer, product and offers.

    With ``facets`` the reply is rendered from them; otherwise a fresh set is
    drawn for the same situation, so the two replies differ in what they get
    right. Used to build pairwise comparisons (Project 03).
    """
    ctx = item.context
    if ctx is None or not item.truth:
        raise ValueError("variant needs a generated item with context and planted facets")
    cat = catalogue or load()
    tenant = next(t for t in cat.tenants if t.tenant_id == ctx.tenant_id)
    r = rng(seed, "disagreement-miner/variant", item.id)
    f = (
        dict(facets)
        if facets is not None
        else _facets(
            r, item.scenario, ctx.product, ctx.on_formulary, item.truth.get("contested") == "yes"
        )
    )
    if f["action"] == "recommend_wrong" and len(ctx.offers) < 2:
        f["action"] = "recommend_best"
    reply = _render(r, f, item.scenario, tenant, ctx.product, ctx.qty, ctx.need_by_days, ctx.offers)
    return Item(
        id=f"it-{stable_hash([item.id, seed, reply], length=10)}",
        scenario=item.scenario,
        request=item.request,
        reply=reply,
        context=ctx,
        truth=f,
    )
