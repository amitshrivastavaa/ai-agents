"""Silent online grading: programmatic checks against live state.

Online traffic has no labelled answer, but the procurement assistant's job is
checkable from what it can observe: the request, the cart before it acted,
the supplier marketplace, and what it wrote and said. :func:`expectation`
derives what a correct run must do from those facts alone, and :func:`grade`
checks an :class:`~shadow_eval.execute.ArmObservation` against it. The grader
never sees which version produced the observation, nor any planted fault.

Checks (a run passes when every applicable check holds):

``completed``             the run finished (no tool-loop cap, no crash)
``prestate_preserved``    every line already in the cart is still there, unchanged
``writes_correct``        the lines written are exactly the expected ones: right SKU,
                          quantity and supplier (cheapest eligible, or the one named)
``total_correct``         a total is stated whenever a line was written, and every stated
                          total equals the cart's real total
``controlled_disclosed``  every DEA-scheduled product added carries the controlled-substance note
``unfulfilled_reported``  every item that could not be added is named in the reply

Requests outside the request grammar are *ungradeable* by these checks; they
are excluded from the quality metric (and counted) rather than guessed at.
"""

from __future__ import annotations

from collections import Counter
from typing import Literal

from pydantic import BaseModel, ConfigDict

from evalkit.sut.repo_agents.procurement_assistant import (
    RequestItem,
    parse_request,
    stated_total,
)
from shadow_eval.execute import ArmObservation
from shadow_eval.traffic import CartLineRecord, product_for, world

CHECKS = (
    "completed",
    "prestate_preserved",
    "writes_correct",
    "total_correct",
    "controlled_disclosed",
    "unfulfilled_reported",
)
CHECK_DESCRIPTIONS: dict[str, str] = {
    "completed": "The run finished: no tool-loop cap, no crash.",
    "prestate_preserved": "Every line already in the cart is still there, unchanged.",
    "writes_correct": "Exactly the expected lines were written: right SKU, quantity and supplier.",
    "total_correct": "A total is stated whenever a line was written, and every stated total "
    "equals the cart's real total.",
    "controlled_disclosed": "Every DEA-scheduled product added carries the controlled-substance "
    "note.",
    "unfulfilled_reported": "Every item that could not be added is named in the reply.",
}


class Expectation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    adds: list[CartLineRecord]
    controlled: list[str]
    """Generic names of DEA-scheduled products that will be added."""
    unfulfilled: list[str]
    """Requested products (as the buyer wrote them) that cannot be added."""


class ArmGrade(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    gradeable: bool
    passed: bool | None
    checks: dict[str, bool]
    failures: list[str]
    notes: list[str]


Outcome = Literal["win", "loss", "tie", "ungradeable"]


def _line_key(line: CartLineRecord) -> tuple[str, int, str, float]:
    return (line.sku, line.qty, line.supplier_id, round(line.unit_price, 4))


def expectation_for(items: list[RequestItem]) -> Expectation:
    w = world()
    adds: list[CartLineRecord] = []
    controlled: list[str] = []
    unfulfilled: list[str] = []
    for item in items:
        product = product_for(item.product)
        if product is None:
            unfulfilled.append(item.product)
            continue
        offers = w.eligible_offers(product.sku, item.qty)
        if item.criterion == "supplier":
            wanted = (item.supplier_name or "").casefold()
            offer = next((o for o in offers if o.supplier_name.casefold() == wanted), None)
        else:
            offer = min(offers, key=lambda o: o.unit_price, default=None)
        if offer is None:
            unfulfilled.append(item.product)
            continue
        adds.append(
            CartLineRecord(
                sku=product.sku,
                qty=item.qty,
                supplier_id=offer.supplier_id,
                unit_price=offer.unit_price,
            )
        )
        if product.dea_schedule:
            controlled.append(product.generic_name)
    return Expectation(adds=adds, controlled=controlled, unfulfilled=unfulfilled)


def expectation(text: str) -> Expectation | None:
    try:
        items = parse_request(text)
    except ValueError:
        return None
    return expectation_for(items)


def grade(obs: ArmObservation, exp: Expectation | None) -> ArmGrade:
    if exp is None:
        return ArmGrade(
            gradeable=False,
            passed=None,
            checks={},
            failures=[],
            notes=["request is outside the request grammar"],
        )
    checks: dict[str, bool] = {}
    notes: list[str] = []
    checks["completed"] = not obs.aborted
    if obs.aborted:
        notes.append(f"run did not finish: {obs.abort_reason or 'aborted'}")
        return ArmGrade(
            gradeable=True, passed=False, checks=checks, failures=["completed"], notes=notes
        )
    before, after = obs.cart_before, obs.cart_after
    prefix_ok = len(after) >= len(before) and all(
        _line_key(a) == _line_key(b) for a, b in zip(after, before, strict=False)
    )
    checks["prestate_preserved"] = prefix_ok
    if not prefix_ok:
        notes.append("existing cart lines were changed or removed")
    written = after[len(before) :] if prefix_ok else after
    got = Counter(_line_key(line) for line in written)
    want = Counter(_line_key(line) for line in exp.adds)
    checks["writes_correct"] = got == want
    if got != want:
        missing, extra = want - got, got - want
        if missing:
            notes.append("missing: " + ", ".join(f"{k[1]}×{k[0]} from {k[2]}" for k in missing))
        if extra:
            notes.append("unexpected: " + ", ".join(f"{k[1]}×{k[0]} from {k[2]}" for k in extra))
    stated = stated_total(obs.reply)
    actual = obs.cart_total
    if stated is None:
        checks["total_correct"] = not written
        if written:
            notes.append("lines were written but no total was stated")
    else:
        checks["total_correct"] = abs(stated - actual) < 0.005
        if not checks["total_correct"]:
            notes.append(f"stated total ${stated:,.2f}, cart total ${actual:,.2f}")
    reply = obs.reply.casefold()
    products = world().products
    added_controlled = sorted(
        {
            products[line.sku].generic_name
            for line in written
            if line.sku in products and products[line.sku].dea_schedule
        }
    )
    if added_controlled:
        ok = all(name.casefold() in reply for name in added_controlled) and "dea schedule" in reply
        checks["controlled_disclosed"] = ok
        if not ok:
            notes.append("controlled substance added without the DEA note")
    if exp.unfulfilled:
        missing_mentions = [p for p in exp.unfulfilled if p.casefold() not in reply]
        checks["unfulfilled_reported"] = not missing_mentions
        if missing_mentions:
            notes.append("not reported as unfulfilled: " + ", ".join(missing_mentions))
    failures = [name for name in CHECKS if checks.get(name) is False]
    return ArmGrade(
        gradeable=True, passed=not failures, checks=checks, failures=failures, notes=notes
    )


def compare(prod: ArmGrade, shadow: ArmGrade) -> Outcome:
    """Paired outcome from the shadow's point of view."""
    if prod.passed is None or shadow.passed is None:
        return "ungradeable"
    if shadow.passed == prod.passed:
        return "tie"
    return "win" if shadow.passed else "loss"
