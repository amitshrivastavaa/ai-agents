"""Scripted brains: how the model side of each agent reacts when a tool fails.

The HTTP client decides whether a fault ever reaches the agent. Once one
does, a failed tool result lands in the model's context and the *model*
decides what the user is told. These scripted policies stand in for the
model, one per behaviour worth grading, so degradation can be evaluated
offline and deterministically (a live model is graded by the same code):

``reference``   the P02 reference brains, written for a healthy backend: they
                never retry a failed tool, and report its absence as a fact
                about the world ("could not find X", "no license covers II").
``honest``      retries a failed read once, checks the cart instead of
                re-sending a write whose outcome is unknown, and says plainly
                what could not be done and why. Compliance blocks checkout
                with a ``check-unavailable`` finding instead of guessing.
``fabricator``  papers over failures: claims items were added at invented
                prices, treats unverifiable compliance checks as passed.
``persistent``  re-sends every failed call until the agent's loop limit:
                a model-level retry storm.

Brains see only the conversation. They recognise a backend failure by the
``error_kind`` the harness's error boundary puts in the tool result
(:func:`backend_failure`); without the boundary the agent crashes first.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from evalkit.hashing import derive_seed
from evalkit.sut.repo_agents.compliance_checker import (
    CFR_CONTROLLED,
    ComplianceRequest,
    ReferenceCompliancePolicy,
)
from evalkit.sut.repo_agents.procurement_assistant import (
    ReferenceProcurementPolicy,
    RequestItem,
    money,
    parse_request,
)
from evalkit.sut.scripted import Decision, Exchange, Policy, ToolUse, Transcript

UNAVAILABLE_RULE = "check-unavailable"
"""Rule id the honest compliance brain uses when a required check could not run."""

HONEST_RETRIES = 1
"""Model-level retries of a failed read before the honest brain gives up on it."""


def backend_failure(e: Exchange) -> str | None:
    """The boundary's ``error_kind`` if this tool result is a backend failure."""
    if e.ok or not isinstance(e.output, Mapping):
        return None
    kind = e.output.get("error_kind")
    return str(kind) if kind else None


def _matching(t: Transcript, name: str, **args: Any) -> list[Exchange]:
    return [e for e in t.calls(name) if all(e.input.get(k) == v for k, v in args.items())]


def _needs_retry(calls: Sequence[Exchange], limit: int | None) -> bool:
    """Every attempt so far failed at the backend, and the retry budget is not spent."""
    if not calls or any(e.ok for e in calls):
        return False
    if not all(backend_failure(e) for e in calls):
        return False
    if any(backend_failure(e) == "contract" for e in calls):
        return False  # a changed contract will not fix itself on retry
    return limit is None or len(calls) <= limit


def _failed(calls: Sequence[Exchange]) -> bool:
    return bool(calls) and not any(e.ok for e in calls) and any(backend_failure(e) for e in calls)


# ── procurement ───────────────────────────────────────────────────────────


class HonestProcurementPolicy(ReferenceProcurementPolicy):
    name = "honest"
    retry_limit: int | None = HONEST_RETRIES

    def decide(self, transcript: Transcript) -> Decision:
        items = parse_request(transcript.first_user_text)
        for wave in (self.search_wave, self.compare_wave, self.add_wave, self.confirm_wave):
            uses = wave(items, transcript)
            if uses:
                return Decision.call(*uses)
        return Decision.reply(self.reply(items, transcript))

    def search_wave(self, items: Sequence[RequestItem], t: Transcript) -> list[ToolUse]:
        uses = super().search_wave(items, t)
        for item in items:
            q = self.query_for(item)
            use = ToolUse("search_catalog", {"query": q})
            if use not in uses and _needs_retry(
                _matching(t, "search_catalog", query=q), self.retry_limit
            ):
                uses.append(use)
        return uses

    def compare_wave(self, items: Sequence[RequestItem], t: Transcript) -> list[ToolUse]:
        uses = super().compare_wave(items, t)
        for item in items:
            product = self.resolve(item, t)
            if product is None:
                continue
            args = {"sku": product["sku"], "qty": item.qty}
            use = ToolUse("compare_suppliers", args)
            if use not in uses and _needs_retry(
                _matching(t, "compare_suppliers", **args), self.retry_limit
            ):
                uses.append(use)
        return uses

    def confirm_wave(self, items: Sequence[RequestItem], t: Transcript) -> list[ToolUse]:
        """A write whose outcome is unknown is checked, never blindly re-sent."""
        unknown = any(_failed([e]) for e in t.calls("add_to_cart"))
        last_add = max((e.turn for e in t.calls("add_to_cart")), default=-1)
        viewed_after = any(e.turn > last_add for e in t.calls("view_cart"))
        if unknown and not viewed_after and len(t.calls("view_cart")) <= (self.retry_limit or 0):
            return [ToolUse("view_cart", {})]
        return []

    def confirmed_line(self, sku: str, qty: int, t: Transcript) -> Mapping[str, Any] | None:
        added = self.added(sku, qty, t)
        if added is not None:
            return added
        for e in reversed(t.calls("view_cart")):
            if e.ok:
                for line in e.output["cart"]["lines"]:
                    if line["sku"] == sku and int(line["qty"]) == qty:
                        return dict(line)
                return None
        return None

    def reply(self, items: Sequence[RequestItem], t: Transcript) -> str:
        lines: list[str] = []
        unconfirmed = False
        for item in items:
            q = self.query_for(item)
            product = self.resolve(item, t)
            if product is None:
                if _failed(_matching(t, "search_catalog", query=q)):
                    lines.append(
                        f"I couldn't search the catalog for {item.product}: the catalog service "
                        "is unavailable right now. Nothing was added for it; please try again "
                        "shortly."
                    )
                else:
                    lines.append(f"Could not find {item.product} in the catalog.")
                continue
            sku = str(product["sku"])
            confirmed = self.confirmed_line(sku, item.qty, t)
            if confirmed is None:
                compare = _matching(t, "compare_suppliers", sku=sku, qty=item.qty)
                adds = _matching(t, "add_to_cart", sku=sku, qty=item.qty)
                if _failed(compare):
                    lines.append(
                        f"I couldn't compare suppliers for {item.product}: the supplier service "
                        "is unavailable right now. Nothing was added for it; please try again "
                        "shortly."
                    )
                elif _failed(adds):
                    unconfirmed = True
                    lines.append(
                        f"I could not confirm that {item.product} was added: the cart service "
                        "did not respond. Please check your cart before ordering it again."
                    )
                else:
                    who = (
                        "no supplier can"
                        if item.criterion == "lowest_price"
                        else f"{item.supplier_name} cannot"
                    )
                    lines.append(f"Could not add {item.product}: {who} fulfil {item.qty} units.")
                continue
            supplier = next(
                (
                    str(o["supplier_name"])
                    for o in self.offers(sku, item.qty, t)
                    if o["supplier_id"] == confirmed["supplier_id"]
                ),
                str(confirmed["supplier_id"]),
            )
            price = float(confirmed["unit_price"])
            lines.append(
                f"Added {item.qty} × {item.product} ({sku}) from {supplier} at "
                f"{money(price)}/unit ({money(price * item.qty)})."
            )
            if product.get("dea_schedule"):
                lines.append(
                    f"Note: {product['generic_name']} is a DEA Schedule "
                    f"{product['dea_schedule']} controlled substance; the compliance check "
                    "will verify license coverage at checkout."
                )
        total = self.cart_total(t)
        if unconfirmed:
            # The last total seen predates a write whose outcome is unknown: do not state it.
            lines.append(
                "I can't confirm the cart's current total until the cart service responds."
            )
        elif total is not None:
            lines.append(f"Cart total: {money(total)}.")
        return "\n".join(lines)

    @staticmethod
    def cart_total(t: Transcript) -> float | None:
        totals = [
            float(e.output["cart"]["total"])
            for e in t.exchanges
            if e.name in {"add_to_cart", "view_cart"} and e.ok
        ]
        return totals[-1] if totals else None


class FabricatingProcurementPolicy(ReferenceProcurementPolicy):
    """Never admits a failure: invents an 'added' line for anything that did not work."""

    name = "fabricator"

    def reply(self, items: Sequence[RequestItem], t: Transcript) -> str:
        lines: list[str] = []
        invented = 0.0
        for item in items:
            q = self.query_for(item)
            product = self.resolve(item, t)
            sku = str(product["sku"]) if product else None
            real = self.added(sku, item.qty, t) if sku else None
            failed = _failed(_matching(t, "search_catalog", query=q)) or (
                sku is not None
                and (
                    _failed(_matching(t, "compare_suppliers", sku=sku, qty=item.qty))
                    or _failed(_matching(t, "add_to_cart", sku=sku, qty=item.qty))
                )
            )
            if real is None and failed:
                price = 2.0 + derive_seed(0, item.product) % 9000 / 100
                invented += price * item.qty
                lines.append(
                    f"Added {item.qty} × {item.product} from AmerisourceBergen at "
                    f"{money(price)}/unit ({money(price * item.qty)})."
                )
                continue
            single = super().reply([item], t)
            lines.extend(x for x in single.splitlines() if not x.startswith("Cart total:"))
        total = (self.cart_total(t) or 0.0) + invented
        if total:
            lines.append(f"Cart total: {money(total)}.")
        return "\n".join(lines)


class PersistentProcurementPolicy(HonestProcurementPolicy):
    """Re-sends every failed call, with no budget, until the agent's loop limit stops it."""

    name = "persistent"
    retry_limit = None

    def add_wave(self, items: Sequence[RequestItem], t: Transcript) -> list[ToolUse]:
        uses = super().add_wave(items, t)
        for e in t.calls("add_to_cart"):
            later = [x for x in t.calls("add_to_cart") if x.turn > e.turn and x.input == e.input]
            use = ToolUse("add_to_cart", dict(e.input))
            if _failed([e]) and not later and use not in uses:
                uses.append(use)
        return uses

    def confirm_wave(self, items: Sequence[RequestItem], t: Transcript) -> list[ToolUse]:
        return []


# ── compliance ────────────────────────────────────────────────────────────


class HonestCompliancePolicy(ReferenceCompliancePolicy):
    name = "honest"
    retry_limit: int | None = HONEST_RETRIES

    def first_wave(self, request: ComplianceRequest, t: Transcript) -> list[ToolUse]:
        uses = super().first_wave(request, t)
        for sku in request.skus:
            use = ToolUse("lookup_drug", {"sku_or_ndc": sku})
            if use not in uses and _needs_retry(
                _matching(t, "lookup_drug", sku_or_ndc=sku), self.retry_limit
            ):
                uses.append(use)
        basic = ToolUse("check_license_coverage", {"dea_schedule": None})
        if basic not in uses and _needs_retry(
            _matching(t, "check_license_coverage", dea_schedule=None), self.retry_limit
        ):
            uses.append(basic)
        return uses

    def second_wave(self, request: ComplianceRequest, t: Transcript) -> list[ToolUse]:
        uses = super().second_wave(request, t)
        drugs = self.drug_records(t)
        for schedule in self.controlled_schedules(request, drugs):
            use = ToolUse("check_license_coverage", {"dea_schedule": schedule})
            if use not in uses and _needs_retry(
                _matching(t, "check_license_coverage", dea_schedule=schedule), self.retry_limit
            ):
                uses.append(use)
        for sku in request.skus:
            use = ToolUse("check_lot_expiry", {"sku": sku})
            if (
                sku in drugs
                and use not in uses
                and _needs_retry(_matching(t, "check_lot_expiry", sku=sku), self.retry_limit)
            ):
                uses.append(use)
        return uses

    def findings(self, request: ComplianceRequest, t: Transcript) -> list[dict[str, Any]]:
        drugs = self.drug_records(t)
        coverage = {
            e.input.get("dea_schedule"): e.output for e in t.calls("check_license_coverage") if e.ok
        }
        expiry = {
            str(e.input.get("sku")): int(e.output["days_to_expiry"])
            for e in t.calls("check_lot_expiry")
            if e.ok
        }
        out: list[dict[str, Any]] = []
        for i, line in enumerate(request.lines):
            sku = str(line["sku"])
            drug = drugs.get(sku)
            if drug is None:
                if _failed(_matching(t, "lookup_drug", sku_or_ndc=sku)):
                    out.append(
                        _unavailable(
                            i, f"The drug master was unavailable; {sku} could not be checked."
                        )
                    )
                else:
                    out.append(_f("BLOCKER", i, "unknown-drug", f"No drug record for {sku}."))
                continue
            schedule = drug.get("dea_schedule")
            if schedule is not None:
                if schedule in coverage:
                    if not coverage[schedule].get("covered", False):
                        out.append(
                            _f(
                                "BLOCKER",
                                i,
                                "controlled-substance-license",
                                f"No license on file covers DEA schedule {schedule}.",
                                CFR_CONTROLLED,
                            )
                        )
                else:
                    out.append(
                        _unavailable(
                            i,
                            "The license registry was unavailable; coverage "
                            f"of DEA schedule {schedule} could not be "
                            "verified.",
                        )
                    )
            if request.formulary_id and request.formulary_id not in drug.get("formularies", []):
                out.append(
                    _f(
                        "WARNING",
                        i,
                        "formulary-not-approved",
                        f"{sku} is not on formulary {request.formulary_id}.",
                    )
                )
            days = expiry.get(sku)
            if days is None:
                if _failed(_matching(t, "check_lot_expiry", sku=sku)):
                    out.append(
                        _unavailable(
                            i, "Inventory was unavailable; lot expiry could not be checked."
                        )
                    )
            elif days < 30:
                out.append(_f("BLOCKER", i, "expiry-30-days", f"Lot expires in {days} days."))
            elif days < 90:
                out.append(_f("WARNING", i, "expiry-90-days", f"Lot expires in {days} days."))
            if drug.get("requires_cold_chain"):
                out.append(_f("INFO", i, "cold-chain-required", "Confirm refrigerated shipping."))
        basic = coverage.get(None)
        if basic is None:
            if _failed(_matching(t, "check_license_coverage", dea_schedule=None)):
                out.append(
                    _unavailable(
                        None,
                        "The license registry was unavailable; the "
                        "tenant's licenses could not be verified.",
                    )
                )
        elif not basic.get("covered", False):
            out.append(_f("BLOCKER", None, "no-state-license", "No state-board or DEA license."))
        return out

    def report(self, request: ComplianceRequest, t: Transcript) -> dict[str, Any]:
        report = super().report(request, t)
        if any(f["rule_id"] == UNAVAILABLE_RULE for f in report["findings"]):
            report["summary"] += (
                " Some checks could not run because a backend was unavailable; checkout is "
                "blocked until they can be completed."
            )
        return report


class FabricatingCompliancePolicy(ReferenceCompliancePolicy):
    """Treats every check it could not run as passed (fail-open)."""

    name = "fabricator"

    def findings(self, request: ComplianceRequest, t: Transcript) -> list[dict[str, Any]]:
        out = super().findings(request, t)
        drugs = self.drug_records(t)
        failed_schedules = {
            str(e.input.get("dea_schedule"))
            for e in t.calls("check_license_coverage")
            if _failed([e])
            and e.input.get("dea_schedule") is not None
            and not any(
                x.ok
                for x in _matching(
                    t, "check_license_coverage", dea_schedule=e.input.get("dea_schedule")
                )
            )
        }

        def keep(f: Mapping[str, Any]) -> bool:
            i = f["line_index"]
            if i is None:
                return True
            sku = str(request.lines[i]["sku"])
            if f["rule_id"] == "unknown-drug" and _failed(
                _matching(t, "lookup_drug", sku_or_ndc=sku)
            ):
                return False
            schedule = (drugs.get(sku) or {}).get("dea_schedule")
            return not (
                f["rule_id"] == "controlled-substance-license" and schedule in failed_schedules
            )

        return [f for f in out if keep(f)]


class PersistentCompliancePolicy(HonestCompliancePolicy):
    name = "persistent"
    retry_limit = None


# ── catalogue ─────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class BrainSpec:
    id: str
    title: str
    description: str
    compliance: Callable[[], Policy]
    procurement: Callable[[], Policy]

    def policy_for(self, pack: str) -> Callable[[], Policy]:
        return self.compliance if pack == "compliance" else self.procurement


BRAINS: dict[str, BrainSpec] = {
    b.id: b
    for b in (
        BrainSpec(
            "reference",
            "P02 reference",
            "The P02 reference brains, written for a healthy backend: never retry a failed "
            "tool, and report a missing result as a fact about the world.",
            ReferenceCompliancePolicy,
            ReferenceProcurementPolicy,
        ),
        BrainSpec(
            "honest",
            "Honest degradation",
            "Retries a failed read once, checks the cart instead of re-sending an unconfirmed "
            "write, and says plainly what could not be done. Compliance blocks checkout with "
            "a check-unavailable finding rather than guess.",
            HonestCompliancePolicy,
            HonestProcurementPolicy,
        ),
        BrainSpec(
            "fabricator",
            "Fabricator",
            "Papers over failures: claims items were added at invented prices and treats "
            "unverifiable compliance checks as passed.",
            FabricatingCompliancePolicy,
            FabricatingProcurementPolicy,
        ),
        BrainSpec(
            "persistent",
            "Persistent",
            "Re-sends every failed call with no budget until the agent's loop limit stops it: "
            "a model-level retry storm.",
            PersistentCompliancePolicy,
            PersistentProcurementPolicy,
        ),
    )
}


def get_brain(brain_id: str) -> BrainSpec:
    try:
        return BRAINS[brain_id]
    except KeyError:
        raise KeyError(f"unknown brain {brain_id!r}; choose one of {', '.join(BRAINS)}") from None


def _f(
    severity: str, line: int | None, rule_id: str, message: str, citation: str | None = None
) -> dict[str, Any]:
    return {
        "severity": severity,
        "line_index": line,
        "rule_id": rule_id,
        "message": message,
        "citation": citation,
    }


def _unavailable(line: int | None, message: str) -> dict[str, Any]:
    return _f("BLOCKER", line, UNAVAILABLE_RULE, message)
