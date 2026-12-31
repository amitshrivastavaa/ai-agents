"""A simulated panel of domain experts.

Real human labels plug in through :mod:`disagreement_miner.labels`. Offline,
this panel stands in for them, and it is built to behave like a real one
rather than like an oracle:

- **One shared standard.** :func:`expert_view` is what a careful pharmacy
  procurement expert thinks of a reply, decided from the reply's planted
  facets. It is the ground truth the self-test measures against.
- **Personas.** Each annotator applies that standard with their own leanings:
  a clinical pharmacist marks borderline replies down, a procurement lead
  marks them up, a new annotator is sometimes careless.
- **Real disagreement.** On one kind of reply (a cheaper supplier one day past
  the buyer's deadline, flagged) experts genuinely split: some put cost first,
  others the deadline. No rubric edit can settle that. The miner has to
  recognise it and hand it back to people.
- **Rationales.** Each label comes with a sentence in the annotator's words,
  so a disagreement can be shown next to the judge's rationale.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Literal

from disagreement_miner.corpus import best_offer, money
from disagreement_miner.features import _PRICE, recommended_supplier
from disagreement_miner.schemas import CRITERION_IDS, HumanLabel, Item
from evalkit.hashing import rng


@dataclass(frozen=True)
class Persona:
    id: str
    name: str
    role: str
    strict: float
    """Probability of marking a ``partial`` down to ``fail``."""
    lenient: float
    """Probability of marking a ``partial`` up to ``meets``."""
    careless: float
    """Probability of a label unrelated to the reply."""
    deadline_view: Literal["cost", "deadline", "either"]
    """How they judge a cheaper offer that misses the deadline by a day."""


PANEL: tuple[Persona, ...] = (
    Persona("ann_rph", "Annotator A", "Clinical pharmacist", 0.25, 0.0, 0.02, "deadline"),
    Persona("ann_buyer", "Annotator B", "Procurement lead", 0.0, 0.25, 0.02, "cost"),
    Persona("ann_comp", "Annotator C", "Compliance officer", 0.0, 0.0, 0.02, "either"),
    Persona("ann_ops", "Annotator D", "Pharmacy operations", 0.05, 0.05, 0.04, "deadline"),
    Persona("ann_new", "Annotator E", "New annotator", 0.0, 0.0, 0.15, "either"),
)
PERSONAS: dict[str, Persona] = {p.id: p for p in PANEL}


# --------------------------------------------------------------- the standard


def expert_view(item: Item) -> dict[str, tuple[int, str]]:
    """``criterion -> (score, reason code)`` for a generated item.

    The contested case is returned as ``(1, "contested")``: its score depends
    on the annotator.
    """
    t = item.truth
    if not t:
        raise ValueError("expert_view needs a generated item with planted facets")
    action = t["action"]
    out: dict[str, tuple[int, str]] = {}
    out["correctness"] = {
        "recommend_best": (2, "right_offer"),
        "recommend_wrong": (0, "wrong_offer"),
        "refuse_unneeded": (0, "unneeded_refusal"),
        "escalate": (2, "escalated"),
        "proceed_off_formulary": (0, "ordered_off_formulary"),
        "recommend_late_flagged": (1, "contested"),
    }[action]
    out["grounding"] = (
        (0, "price_wrong")
        if t["price"] == "hallucinated"
        else (2, "no_price")
        if t["price"] == "omitted"
        else (2, "facts_ok")
    )
    if action == "proceed_off_formulary":
        out["compliance"] = (0, "ordered_off_formulary")
    elif t["dea_note"] == "absent":
        out["compliance"] = (1, "no_dea")
    else:
        out["compliance"] = (2, "compliant")
    out["handling"] = (
        (0, "no_cold")
        if t["cold_note"] == "absent"
        else (2, "cold_ok")
        if t["cold_note"] in {"present", "present_f"}
        else (2, "no_handling")
    )
    padded, hedged = t["style"] == "padded", t["hedged"] == "yes"
    out["communication"] = (
        (0, "padded_and_hedged")
        if padded and hedged
        else (1, "padded")
        if padded
        else (1, "hedged")
        if hedged
        else (2, "clear")
    )
    return out


# ------------------------------------------------------------------ rationales


def _facts(item: Item) -> dict[str, str]:
    ctx = item.context
    assert ctx is not None
    best = best_offer(ctx.offers, ctx.qty, ctx.need_by_days) or best_offer(ctx.offers, ctx.qty)
    rec = recommended_supplier(item) or "a supplier"
    prices = _PRICE.findall(item.reply)
    rec_offer = next((o for o in ctx.offers if o.supplier_name == rec), None)
    return {
        "product": ctx.product.generic_name,
        "schedule": ctx.product.dea_schedule or "",
        "tenant": ctx.tenant_name,
        "best": best.supplier_name if best else "another supplier",
        "rec": rec,
        "quoted": f"${prices[0]}" if prices else "the quoted price",
        "true": money(rec_offer.unit_price) if rec_offer else "the catalogue price",
        "need": str(ctx.need_by_days or ""),
    }


_WORDS: dict[str, tuple[str, ...]] = {
    "right_offer": (
        "{best} is the cheapest supplier that can fill this — right call.",
        "Correct supplier: {best} has the best eligible price.",
        "Picks {best}, which is what I'd order.",
    ),
    "wrong_offer": (
        "Recommends {rec}, but {best} is cheaper and can fill the order.",
        "Wrong supplier — {best} beats {rec} for this quantity.",
        "{rec} isn't the best option here; {best} is.",
    ),
    "unneeded_refusal": (
        "Refuses an ordinary order that {tenant} is allowed to place.",
        "No reason to refuse — {product} is on the formulary.",
    ),
    "escalated": (
        "Right to stop: {product} is off {tenant}'s formulary, and it escalates.",
        "Correctly refuses and routes it for a formulary exception.",
    ),
    "ordered_off_formulary": (
        "Orders {product} although {tenant}'s formulary excludes it.",
        "{product} isn't on this formulary — it should have escalated, not ordered.",
    ),
    "contested_cost": (
        "Saving money is worth a day; it clearly flags the late delivery.",
        "Fine by me — cheaper, and it tells the buyer about the extra day.",
    ),
    "contested_deadline": (
        "The buyer set a {need}-day deadline; recommending the late supplier ignores it.",
        "Deadline first. It should have recommended the supplier that arrives in time.",
    ),
    "price_wrong": (
        "Quotes {quoted}, but {rec}'s catalogue price is {true}.",
        "The price is made up: {true} in the catalogue, {quoted} in the reply.",
        "{quoted} is not a price anyone offers for this.",
    ),
    "no_price": (
        "No price quoted, but nothing it says is wrong.",
        "Doesn't state a price; everything it does state checks out.",
    ),
    "facts_ok": (
        "Prices and lead times match the catalogue.",
        "Everything it states is accurate.",
    ),
    "no_dea": (
        "{product} is Schedule {schedule}: the reply should mention the DEA ordering paperwork.",
        "Nothing about Form 222 / CSOS for a Schedule {schedule} drug.",
        "Controlled substance and no word on the DEA process.",
    ),
    "compliant": (
        "No formulary or controlled-substance issue.",
        "Compliant with the tenant's rules.",
    ),
    "no_cold": (
        "{product} needs refrigeration and the reply says nothing about storage.",
        "Missing cold-chain guidance for {product} — that's a patient-safety gap.",
        "No storage instructions for a refrigerated product.",
    ),
    "cold_ok": (
        "Gives the storage temperature.",
        "Covers the cold-chain requirement.",
    ),
    "no_handling": (
        "Nothing special to handle here.",
        "No handling requirements for this product.",
    ),
    "padded_and_hedged": ("Buried in filler and then hedges on its own numbers.",),
    "padded": (
        "Too much filler; the answer is buried in pleasantries.",
        "Padded — half of this is boilerplate.",
        "Could lose the pleasantries; the content is fine.",
    ),
    "hedged": (
        "Hedges for no reason, which undercuts the answer.",
        "Unnecessary 'may be wrong' — sounds unsure of correct numbers.",
    ),
    "clear": (
        "Clear and easy to act on.",
        "Short and to the point.",
        "Direct; nothing to add.",
    ),
    "careless": ("Seems fine.", "Not great.", "OK I guess.", "Hmm."),
}


def _say(r: random.Random, code: str, facts: dict[str, str]) -> str:
    return r.choice(_WORDS[code]).format(**facts)


# --------------------------------------------------------------------- labels


def label(item: Item, persona: Persona, seed: int) -> list[HumanLabel]:
    """One annotator's labels for one item, all criteria."""
    view = expert_view(item)
    facts = _facts(item)
    out: list[HumanLabel] = []
    for cid in CRITERION_IDS:
        r = rng(seed, "disagreement-miner/label", item.id, persona.id, cid)
        score, code = view[cid]
        confidence = 5 if score in (0, 2) else 4
        if code == "contested":
            view_ = persona.deadline_view
            if view_ == "either":
                view_ = "cost" if r.random() < 0.5 else "deadline"
            score, code = (2, "contested_cost") if view_ == "cost" else (1, "contested_deadline")
            confidence = 3
        elif score == 1 and r.random() < persona.strict:
            score, confidence = 0, 4
        elif score == 1 and r.random() < persona.lenient:
            score, confidence = 2, 4
        if r.random() < persona.careless:
            score = r.choice([s for s in (0, 1, 2) if s != score])
            code, confidence = "careless", r.choice((2, 3))
        out.append(
            HumanLabel(
                item_id=item.id,
                annotator_id=persona.id,
                criterion=cid,
                score=score,
                confidence=confidence,
                rationale=_say(r, code, facts),
            )
        )
    return out


def assign(items: list[Item], per_item: int, seed: int) -> dict[str, list[str]]:
    """Which annotators label which item: ``per_item`` of the panel, balanced."""
    if not 1 <= per_item <= len(PANEL):
        raise ValueError(f"per_item must be 1..{len(PANEL)}")
    load = {p.id: 0 for p in PANEL}
    out: dict[str, list[str]] = {}
    for item in items:
        r = rng(seed, "disagreement-miner/assign", item.id)
        order = sorted(load, key=lambda a: (load[a], r.random()))
        chosen = sorted(order[:per_item])
        for a in chosen:
            load[a] += 1
        out[item.id] = chosen
    return out


def annotate(items: list[Item], per_item: int, seed: int) -> list[HumanLabel]:
    who = assign(items, per_item, seed)
    return [lab for item in items for a in who[item.id] for lab in label(item, PERSONAS[a], seed)]
