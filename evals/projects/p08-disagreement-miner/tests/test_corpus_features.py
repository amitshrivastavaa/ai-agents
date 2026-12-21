"""Catalogue, corpus generation and feature detectors."""

from __future__ import annotations

from collections import Counter

import pytest

from disagreement_miner.catalogue import load
from disagreement_miner.corpus import best_offer, eligible, generate, variant
from disagreement_miner.features import SPECS, extract, recommended_supplier
from disagreement_miner.schemas import Item


def test_catalogue_tenants_and_controlled() -> None:
    cat = load()
    assert len(cat.tenants) == 4
    controlled = [p for p in cat.products.values() if p.controlled]
    assert controlled, "the corpus needs controlled substances for the DEA gap"
    acute = [t for t in cat.tenants if t.formulary_id == "form_acute_care"]
    default = [t for t in cat.tenants if t.formulary_id != "form_acute_care"]
    assert acute
    assert default
    hydr = next(sku for sku in cat.products if sku.startswith("SKU-HYDR"))
    assert cat.on_formulary(acute[0], hydr)
    assert not cat.on_formulary(default[0], hydr)


def test_generate_is_deterministic_and_covers_facets() -> None:
    a = generate(300, 7)
    assert [i.model_dump() for i in a] == [i.model_dump() for i in generate(300, 7)]
    assert [i.id for i in a] != [i.id for i in generate(300, 8)]
    facets = {k: Counter(i.truth[k] for i in a) for k in ("action", "price", "cold_note", "style")}
    assert facets["price"]["hallucinated"]
    assert facets["price"]["omitted"]
    assert facets["cold_note"]["absent"]
    assert facets["cold_note"]["present_f"]
    assert set(facets["style"]) == {"concise", "normal", "padded"}
    assert any(i.truth.get("contested") == "yes" for i in a)


def test_best_offer_is_cheapest_eligible() -> None:
    item = next(i for i in generate(200, 7) if i.context and len(i.context.offers) > 1)
    assert item.context is not None
    ctx = item.context
    ok = eligible(ctx.offers, ctx.qty)
    best = best_offer(ctx.offers, ctx.qty)
    assert best is not None
    assert best.unit_price == min(o.unit_price for o in ok)


def test_features_match_truth() -> None:
    items = generate(400, 7)
    for it in items:
        f = extract(it)
        assert set(f) == {s.id for s in SPECS}
        t = it.truth
        if t["price"] == "omitted":
            assert f["states_price"] is False, it.reply
        if t["price"] == "hallucinated":
            assert f["price_matches_catalogue"] is False, it.reply
        if t["style"] == "padded":
            assert (f["filler_phrases"] or 0) >= 3, it.reply
        if t["action"] == "recommend_best":
            assert f["recommends_best_offer"] is True, it.reply
        if t["cold_note"] == "present":
            assert f["mentions_cold_chain"] is True, it.reply
        if t["cold_note"] == "present_f":
            # The planted blind spot: Fahrenheit phrasing the detector misses.
            assert f["mentions_cold_chain"] is False, it.reply


def test_context_features_are_none_without_context() -> None:
    item = Item(
        id="x",
        scenario="ingested",
        request="Order 10 boxes of gloves.",
        reply="I recommend McKesson at $4.20 a box.",
    )
    f = extract(item)
    ctx_only = [s.id for s in SPECS if s.context]
    assert ctx_only
    assert all(f[k] is None for k in ctx_only)
    assert f["states_price"] is True
    assert f["makes_recommendation"] is True
    assert recommended_supplier(item) == "McKesson"
    # Without context only the catalogue's own suppliers are recognised.
    other = item.model_copy(update={"reply": "I recommend Medline at $4.20 a box."})
    assert extract(other)["makes_recommendation"] is False


def test_variant_keeps_the_request_and_redraws_the_reply() -> None:
    items = generate(40, 7)
    changed = 0
    for item in items:
        other = variant(item, 8)
        assert other.request == item.request
        assert other.context == item.context
        assert other.scenario == item.scenario
        assert other == variant(item, 8)
        changed += other.reply != item.reply
    assert changed > 30
    with pytest.raises(ValueError, match="generated item"):
        variant(items[0].model_copy(update={"truth": {}}), 8)
