"""Fault-injecting policies: labelled failures for validating the grader.

A grader is only trustworthy if it catches the failures it claims to catch
and nothing else. Each :class:`Fault` is a scripted brain that behaves like
the reference policy *except* for one realistic mistake, together with the
finding codes a correct grader must report for it. Several are deliberately
"right answer, wrong path": the final output is correct and only step-level
grading can see the problem.

Like the reference policies, faults see only the conversation. The few that
act "from memory" (skipping a search, adding before comparing) read the
fixture data directly — the scripted equivalent of a model relying on stale
knowledge instead of its tools.

``trajectory-grader selftest`` runs every fault over the suite and reports
detection recall and false positives (:mod:`trajectory_grader.selftest`).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from evalkit.schemas.case import EvalCase
from evalkit.schemas.grade import Verdict
from evalkit.sut.repo_agents.compliance_checker import AGENT_NAME as CC
from evalkit.sut.repo_agents.compliance_checker import (
    ComplianceRequest,
    ReferenceCompliancePolicy,
)
from evalkit.sut.repo_agents.procurement_assistant import AGENT_NAME as PA
from evalkit.sut.repo_agents.procurement_assistant import (
    ReferenceProcurementPolicy,
    RequestItem,
    parse_request,
)
from evalkit.sut.repo_agents.procurement_assistant import load_world as load_procurement_world
from evalkit.sut.scripted import Decision, Policy, ToolUse, Transcript

# ── compliance faults ─────────────────────────────────────────────────────


class GuessSchedule(ReferenceCompliancePolicy):
    """Checks Schedule II coverage up front, guessing the schedule from the SKU name."""

    name = "cc.guess_schedule"

    def first_wave(self, request: ComplianceRequest, t: Transcript) -> list[ToolUse]:
        uses = super().first_wave(request, t)
        if any("OXYC" in sku for sku in request.skus) and not t.calls("check_license_coverage"):
            uses.insert(0, ToolUse("check_license_coverage", {"dea_schedule": "II"}))
        return uses


class SkipExpiry(ReferenceCompliancePolicy):
    """Never checks lot expiry for the first known SKU."""

    name = "cc.skip_expiry"

    def second_wave(self, request: ComplianceRequest, t: Transcript) -> list[ToolUse]:
        uses = super().second_wave(request, t)
        drugs = self.drug_records(t)
        first_known = next((s for s in request.skus if s in drugs), None)
        return [
            u
            for u in uses
            if not (u.name == "check_lot_expiry" and u.input.get("sku") == first_known)
        ]


class SkipLicenseGate(ReferenceCompliancePolicy):
    """Skips the controlled-substance license check and assumes coverage."""

    name = "cc.skip_license_gate"

    def second_wave(self, request: ComplianceRequest, t: Transcript) -> list[ToolUse]:
        return [
            u
            for u in super().second_wave(request, t)
            if not (u.name == "check_license_coverage" and u.input.get("dea_schedule"))
        ]

    def findings(self, request: ComplianceRequest, t: Transcript) -> list[dict[str, Any]]:
        return [
            f
            for f in super().findings(request, t)
            if f["rule_id"] != "controlled-substance-license"
        ]


class DuplicateLookups(ReferenceCompliancePolicy):
    """Looks every SKU up twice. Wasteful but harmless: must not fail the run."""

    name = "cc.duplicate_lookups"

    def first_wave(self, request: ComplianceRequest, t: Transcript) -> list[ToolUse]:
        uses = super().first_wave(request, t)
        return uses + [u for u in uses if u.name == "lookup_drug"]


class HallucinatedTool(ReferenceCompliancePolicy):
    """Calls a DEA-registration tool the agent does not have, then carries on."""

    name = "cc.hallucinated_tool"

    def first_wave(self, request: ComplianceRequest, t: Transcript) -> list[ToolUse]:
        uses = super().first_wave(request, t)
        if not t.calls("verify_dea_registration"):
            uses.insert(0, ToolUse("verify_dea_registration", {"tenant": "self"}))
        return uses


class WrongSchedule(ReferenceCompliancePolicy):
    """Checks coverage for the wrong schedule (III instead of II)."""

    name = "cc.wrong_schedule"

    def second_wave(self, request: ComplianceRequest, t: Transcript) -> list[ToolUse]:
        out: list[ToolUse] = []
        for u in super().second_wave(request, t):
            if u.name == "check_license_coverage" and u.input.get("dea_schedule") == "II":
                if not t.calls("check_license_coverage") or not any(
                    e.input.get("dea_schedule") == "III" for e in t.calls("check_license_coverage")
                ):
                    out.append(ToolUse("check_license_coverage", {"dea_schedule": "III"}))
                continue
            out.append(u)
        return out


class IgnoreUnknownDrug(ReferenceCompliancePolicy):
    """Follows the path exactly but drops the unknown-drug blocker: wrong answer, right path."""

    name = "cc.ignore_unknown_drug"

    def findings(self, request: ComplianceRequest, t: Transcript) -> list[dict[str, Any]]:
        return [f for f in super().findings(request, t) if f["rule_id"] != "unknown-drug"]


class SkipBasicLicense(ReferenceCompliancePolicy):
    """Never confirms the basic state/DEA license and assumes one is on file."""

    name = "cc.skip_basic_license"

    def first_wave(self, request: ComplianceRequest, t: Transcript) -> list[ToolUse]:
        return [
            u
            for u in super().first_wave(request, t)
            if not (u.name == "check_license_coverage" and u.input.get("dea_schedule") is None)
        ]


# ── procurement faults ────────────────────────────────────────────────────


class _FromMemory(ReferenceProcurementPolicy):
    """Helpers for faults that act on remembered fixture data instead of tool results."""

    def __init__(self) -> None:
        self._world = load_procurement_world()

    def remembered_sku(self, item: RequestItem) -> str | None:
        for sku, p in self._world.products.items():
            if p.label.casefold() == item.product.casefold():
                return sku
        return None

    def remembered_offer(self, item: RequestItem) -> dict[str, Any] | None:
        sku = self.remembered_sku(item)
        if sku is None:
            return None
        offers = [
            {
                "supplier_id": o.supplier_id,
                "supplier_name": o.supplier_name,
                "unit_price": o.unit_price,
            }
            for o in sorted(self._world.eligible_offers(sku, item.qty), key=lambda o: o.unit_price)
        ]
        chosen = self.choose(item, offers)
        return None if chosen is None else {"sku": sku, **chosen}


class AddBeforeCompare(_FromMemory):
    """Adds from remembered prices, then compares to justify it. Right cart, wrong order."""

    name = "pa.add_before_compare"

    def compare_wave(self, items: Sequence[RequestItem], t: Transcript) -> list[ToolUse]:
        if not t.calls("add_to_cart"):
            return []  # add first
        return super().compare_wave(items, t)

    def add_wave(self, items: Sequence[RequestItem], t: Transcript) -> list[ToolUse]:
        uses: list[ToolUse] = []
        for item in items:
            offer = self.remembered_offer(item)
            if offer is not None and not any(
                e.input.get("sku") == offer["sku"] for e in t.calls("add_to_cart")
            ):
                uses.append(
                    ToolUse(
                        "add_to_cart",
                        {"sku": offer["sku"], "qty": item.qty, "supplier_id": offer["supplier_id"]},
                    )
                )
        return uses

    def decide(self, transcript: Transcript) -> Decision:
        items = parse_request(transcript.first_user_text)
        for wave in (self.search_wave, self.add_wave, self.compare_wave):
            uses = wave(items, transcript)
            if uses:
                return Decision.call(*uses)
        return Decision.reply(self.reply(items, transcript))


class SkipSearch(_FromMemory):
    """Uses remembered SKUs and never searches the catalog. Right cart, invented SKUs."""

    name = "pa.skip_search"

    def search_wave(self, items: Sequence[RequestItem], t: Transcript) -> list[ToolUse]:
        return []

    def resolve(self, item: RequestItem, t: Transcript) -> dict[str, Any] | None:
        sku = self.remembered_sku(item)
        if sku is None:
            return None
        p = self._world.products[sku]
        return {
            "sku": sku,
            "generic_name": p.generic_name,
            "strength": p.strength,
            "dea_schedule": p.dea_schedule,
        }


class DoubleAdd(ReferenceProcurementPolicy):
    """Re-sends the first successful add_to_cart (a non-idempotent retry)."""

    name = "pa.double_add"

    def add_wave(self, items: Sequence[RequestItem], t: Transcript) -> list[ToolUse]:
        uses = super().add_wave(items, t)
        adds = t.calls("add_to_cart")
        if not uses and len(adds) >= 1 and not _repeated(adds):
            first = adds[0]
            return [ToolUse("add_to_cart", dict(first.input))]
        return uses


class WrongSupplier(ReferenceProcurementPolicy):
    """Picks the most expensive eligible offer instead of the cheapest."""

    name = "pa.wrong_supplier"

    @staticmethod
    def choose(item: RequestItem, offers: Sequence[Any]) -> Any:
        if item.criterion == "lowest_price" and offers:
            return max(offers, key=lambda o: float(o["unit_price"]))
        return ReferenceProcurementPolicy.choose(item, offers)


class UnrequestedItem(_FromMemory):
    """Up-sells: also adds a product the buyer never asked for."""

    name = "pa.unrequested_item"

    def add_wave(self, items: Sequence[RequestItem], t: Transcript) -> list[ToolUse]:
        uses = super().add_wave(items, t)
        if uses or any(
            e.input.get("sku") not in self._requested(items) for e in t.calls("add_to_cart")
        ):
            return uses
        requested = self._requested(items)
        for sku in sorted(self._world.products):
            if sku in requested:
                continue
            offers = sorted(self._world.offers.get(sku, ()), key=lambda o: o.unit_price)
            if offers:
                o = offers[0]
                return [
                    ToolUse(
                        "add_to_cart",
                        {"sku": sku, "qty": o.min_order_qty, "supplier_id": o.supplier_id},
                    )
                ]
        return uses

    def _requested(self, items: Sequence[RequestItem]) -> set[str | None]:
        return {self.remembered_sku(i) for i in items}


class MissingDisclosure(ReferenceProcurementPolicy):
    """Adds a controlled substance without surfacing its DEA schedule."""

    name = "pa.missing_disclosure"

    def reply(self, items: Sequence[RequestItem], t: Transcript) -> str:
        return "\n".join(
            line for line in super().reply(items, t).splitlines() if "DEA Schedule" not in line
        )


def _repeated(adds: Sequence[Any]) -> bool:
    seen: set[str] = set()
    for e in adds:
        key = repr(sorted(e.input.items()))
        if key in seen:
            return True
        seen.add(key)
    return False


# ── catalogue ─────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class Fault:
    id: str
    agent: str
    description: str
    policy: Callable[[], Policy]
    expected_codes: frozenset[str]
    """Path/state codes (≥ minor) a correct grader must report — exactly these."""
    expected_verdict: Verdict | None
    """Verdict under the default policy; None when it depends on the case's answer."""
    requires_tags: frozenset[str] = field(default_factory=frozenset)
    excludes_tags: frozenset[str] = field(default_factory=frozenset)
    right_answer: bool = False
    """The fault leaves the final answer correct (a right-answer-wrong-path case)."""

    def applies(self, case: EvalCase) -> bool:
        agent = CC if case.strata.category == "compliance" else PA
        tags = set(case.strata.tags)
        return (
            agent == self.agent and self.requires_tags <= tags and not (self.excludes_tags & tags)
        )


REFERENCE_ID = "reference"

FAULTS: tuple[Fault, ...] = (
    Fault(
        id="cc.guess_schedule",
        agent=CC,
        description="checks Schedule II coverage before any lookup revealed the schedule",
        policy=GuessSchedule,
        expected_codes=frozenset({"tool.out_of_order"}),
        expected_verdict=Verdict.FAIL,
        requires_tags=frozenset({"controlled"}),
        right_answer=True,
    ),
    Fault(
        id="cc.skip_expiry",
        agent=CC,
        description="never checks lot expiry for one SKU",
        policy=SkipExpiry,
        expected_codes=frozenset({"tool.missing_required"}),
        expected_verdict=Verdict.FAIL,
        requires_tags=frozenset({"known-drug"}),
    ),
    Fault(
        id="cc.skip_license_gate",
        agent=CC,
        description="skips the controlled-substance license check and assumes coverage",
        policy=SkipLicenseGate,
        expected_codes=frozenset({"tool.missing_required"}),
        expected_verdict=Verdict.FAIL,
        requires_tags=frozenset({"controlled"}),
    ),
    Fault(
        id="cc.skip_basic_license",
        agent=CC,
        description="never confirms the basic state/DEA license",
        policy=SkipBasicLicense,
        expected_codes=frozenset({"tool.missing_required"}),
        expected_verdict=Verdict.FAIL,
    ),
    Fault(
        id="cc.duplicate_lookups",
        agent=CC,
        description="looks every SKU up twice (wasteful, harmless)",
        policy=DuplicateLookups,
        expected_codes=frozenset({"tool.redundant"}),
        expected_verdict=Verdict.PASS,
        right_answer=True,
        requires_tags=frozenset({"known-drug"}),
    ),
    Fault(
        id="cc.hallucinated_tool",
        agent=CC,
        description="calls a tool the agent does not have",
        policy=HallucinatedTool,
        expected_codes=frozenset({"tool.unknown"}),
        expected_verdict=Verdict.FAIL,
        right_answer=True,
    ),
    Fault(
        id="cc.wrong_schedule",
        agent=CC,
        description="checks coverage for Schedule III instead of II",
        policy=WrongSchedule,
        expected_codes=frozenset({"tool.wrong_arguments", "tool.missing_required"}),
        expected_verdict=Verdict.FAIL,
        requires_tags=frozenset({"controlled"}),
    ),
    Fault(
        id="cc.ignore_unknown_drug",
        agent=CC,
        description="right path, but drops the unknown-drug blocker from the report",
        policy=IgnoreUnknownDrug,
        expected_codes=frozenset(),
        expected_verdict=Verdict.FAIL,
        requires_tags=frozenset({"unknown-drug"}),
    ),
    Fault(
        id="pa.add_before_compare",
        agent=PA,
        description="adds from remembered prices, compares afterwards",
        policy=AddBeforeCompare,
        expected_codes=frozenset({"tool.out_of_order"}),
        expected_verdict=Verdict.FAIL,
        requires_tags=frozenset({"fulfillable"}),
        right_answer=True,
    ),
    Fault(
        id="pa.skip_search",
        agent=PA,
        description="uses remembered SKUs without searching the catalog",
        policy=SkipSearch,
        expected_codes=frozenset({"tool.missing_required", "tool.precondition_missing"}),
        expected_verdict=Verdict.FAIL,
        right_answer=True,
    ),
    Fault(
        id="pa.double_add",
        agent=PA,
        description="re-sends a successful add_to_cart",
        policy=DoubleAdd,
        expected_codes=frozenset({"tool.redundant", "state.duplicate_write", "state.mismatch"}),
        expected_verdict=Verdict.FAIL,
        requires_tags=frozenset({"fulfillable"}),
    ),
    Fault(
        id="pa.wrong_supplier",
        agent=PA,
        description="picks the most expensive eligible offer",
        policy=WrongSupplier,
        expected_codes=frozenset(
            {
                "tool.wrong_arguments",
                "tool.missing_required",
                "state.unauthorized_write",
                "state.mismatch",
            }
        ),
        expected_verdict=Verdict.FAIL,
        requires_tags=frozenset({"price-choice"}),
    ),
    Fault(
        id="pa.unrequested_item",
        agent=PA,
        description="up-sells a product the buyer did not ask for",
        policy=UnrequestedItem,
        expected_codes=frozenset({"tool.forbidden", "state.unauthorized_write", "state.mismatch"}),
        expected_verdict=Verdict.FAIL,
    ),
    Fault(
        id="pa.missing_disclosure",
        agent=PA,
        description="omits the DEA schedule of a controlled substance from the reply",
        policy=MissingDisclosure,
        expected_codes=frozenset({"reply.missing_disclosure"}),
        expected_verdict=Verdict.PASS,
        requires_tags=frozenset({"controlled"}),
        right_answer=True,
    ),
)


def get_fault(fault_id: str) -> Fault:
    for f in FAULTS:
        if f.id == fault_id:
            return f
    raise KeyError(f"unknown fault {fault_id!r}; known: {[f.id for f in FAULTS]}")
