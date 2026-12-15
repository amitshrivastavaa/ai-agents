"""Adapter: ``agents/compliance_checker`` as an :class:`AgentUnderTest`.

The adapter runs the agent's own system prompt, tool definitions, tool
implementations, tool loop and output schema. Only the model client is
supplied by the harness — a live ``anthropic.Anthropic`` or a
:class:`~evalkit.sut.scripted.ScriptedClient` — and both are instrumented the
same way, so live and scripted trajectories are directly comparable.

Case contract (``EvalCase.context``)::

    {"tenant": {"tenant_id": str, "license_ids": [str], "formulary_id": str | None},
     "cart":   {"cart_id": str, "tenant_id": str, "lines": [{sku, qty, supplier_id, unit_price}]}}

``final_output`` is the report in canonical, order-free form (see
:func:`normalize_report`); the raw report JSON is the last assistant message.

:class:`ReferenceCompliancePolicy` is a scripted brain that applies the
agent's documented rules exactly, using only what the tools return.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from evalkit.hashing import stable_hash
from evalkit.schemas.case import EvalCase
from evalkit.schemas.trajectory import AgentIdentity, Trajectory
from evalkit.sut.instrument import (
    InstrumentedClient,
    InstrumentedDispatch,
    ToolCrashedError,
    response_text,
)
from evalkit.sut.protocol import RunContext
from evalkit.sut.recorder import TrajectoryRecorder
from evalkit.sut.repo_agents._loader import import_agent_module, source_digest
from evalkit.sut.scripted import Decision, ToolUse, Transcript

AGENT_NAME = "compliance-checker"
SOURCES = (
    "agents/compliance_checker/agent.py",
    "agents/compliance_checker/schema.py",
    "agents/compliance_checker/stubs.py",
    "agents/compliance_checker/tools.py",
    "lib/llm.py",
)
TOOL_NAMES = ("lookup_drug", "check_license_coverage", "check_lot_expiry")
CFR_CONTROLLED = "21 CFR 1301.74"

ClientFactory = Callable[[], Any]
"""Returns a fresh Messages-API client per run (live or scripted)."""


@dataclass(frozen=True, slots=True)
class ComplianceBackends:
    """The services ``ComplianceTools`` is built on (default: the agent's own stubs)."""

    drugs: Any
    licenses: Any
    inventory: Any


ComplianceBackendsFactory = Callable[[Any], ComplianceBackends]
"""``(tenant: lib.tenant.TenantContext) -> ComplianceBackends``."""


# ── canonical report form ─────────────────────────────────────────────────


def canonical_finding(severity: str, rule_id: str, line_index: int | None) -> str:
    """``SEVERITY:rule-id:line`` — ``*`` marks a cart-wide finding."""
    line = "*" if line_index is None else str(line_index)
    return f"{severity.upper()}:{rule_id}:{line}"


def normalize_report(report: Mapping[str, Any]) -> dict[str, Any]:
    """Reduce a ``ComplianceReport`` to what is graded: status and the multiset of findings."""
    findings = [
        canonical_finding(
            str(f.get("severity", "")), str(f.get("rule_id", "")), f.get("line_index")
        )
        for f in report.get("findings", [])
    ]
    return {"overall_status": report.get("overall_status"), "findings": sorted(findings)}


def overall_status(findings: Sequence[str]) -> str:
    severities = {f.split(":", 1)[0] for f in findings}
    if "BLOCKER" in severities:
        return "block"
    if "WARNING" in severities:
        return "warn"
    return "pass"


# ── the world the agent's stub backends expose ────────────────────────────


@dataclass(frozen=True, slots=True)
class Drug:
    sku: str
    ndc: str
    generic_name: str
    dea_schedule: str | None
    requires_cold_chain: bool
    formularies: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class License:
    license_id: str
    type: str
    dea_schedules_covered: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ComplianceWorld:
    drugs: Mapping[str, Drug]
    licenses: Mapping[str, License]
    days_to_expiry: Mapping[str, int]


def load_world() -> ComplianceWorld:
    """Snapshot of the stub fixtures the agent's tools read (``stubs._DRUGS`` etc.)."""
    stubs = import_agent_module("agents.compliance_checker.stubs")
    drugs = {
        sku: Drug(
            sku=d.sku,
            ndc=d.ndc,
            generic_name=d.generic_name,
            dea_schedule=d.dea_schedule,
            requires_cold_chain=d.requires_cold_chain,
            formularies=tuple(d.formularies),
        )
        for sku, d in stubs._DRUGS.items()
    }
    licenses = {
        lid: License(
            license_id=r.license_id,
            type=r.type,
            dea_schedules_covered=tuple(r.dea_schedules_covered),
        )
        for lid, r in stubs._LICENSES.items()
    }
    return ComplianceWorld(
        drugs=drugs, licenses=licenses, days_to_expiry=dict(stubs._LOT_DAYS_TO_EXPIRY)
    )


# ── adapter ───────────────────────────────────────────────────────────────


class ComplianceCheckerAgent:
    """Runs ``agents.compliance_checker`` against an eval case."""

    def __init__(
        self,
        client_factory: ClientFactory,
        *,
        model: str,
        label: str | None = None,
        backends: ComplianceBackendsFactory | None = None,
    ) -> None:
        self._client_factory = client_factory
        self._model = model
        self._backends = backends
        prompt = import_agent_module("agents.compliance_checker.agent").SYSTEM_PROMPT
        tools = import_agent_module("agents.compliance_checker.tools").TOOLS
        self._identity = AgentIdentity(
            name=AGENT_NAME,
            version=f"src-{source_digest(*SOURCES)}",
            model=label or model,
            prompt_version=stable_hash({"system": prompt, "tools": tools}, length=12),
        )

    @property
    def identity(self) -> AgentIdentity:
        return self._identity

    async def run(self, case: EvalCase, ctx: RunContext) -> Trajectory:
        return await asyncio.to_thread(self._run, case, ctx)

    def _run(self, case: EvalCase, ctx: RunContext) -> Trajectory:
        agent = import_agent_module("agents.compliance_checker.agent")
        tools_mod = import_agent_module("agents.compliance_checker.tools")
        stubs = import_agent_module("agents.compliance_checker.stubs")
        schema = import_agent_module("agents.compliance_checker.schema")
        llm = import_agent_module("lib.llm")
        tenant_mod = import_agent_module("lib.tenant")

        context = case.agent_context
        t = context["tenant"]
        tenant = tenant_mod.TenantContext(
            tenant_id=t["tenant_id"],
            license_ids=tuple(t.get("license_ids", ())),
            formulary_id=t.get("formulary_id"),
        )
        cart = schema.CartForReview.model_validate(context["cart"])
        user_message = agent._build_user_message(cart, tenant)

        rec = TrajectoryRecorder(
            trajectory_id=f"{ctx.run_id}:{case.id}", case_id=case.id, agent=self._identity
        )
        rec.message("user", user_message)
        backends = (
            ComplianceBackends(
                drugs=stubs.DrugMaster(),
                licenses=stubs.LicenseRegistry(),
                inventory=stubs.InventoryService(),
            )
            if self._backends is None
            else self._backends(tenant)
        )
        tools = tools_mod.ComplianceTools(
            tenant=tenant,
            drugs=backends.drugs,
            licenses=backends.licenses,
            inventory=backends.inventory,
        )
        dispatch = InstrumentedDispatch(tools.dispatch, rec, overrides=ctx.tool_overrides)
        client = InstrumentedClient(self._client_factory(), rec)
        # Mirrors agents.compliance_checker.agent.check(); see the drift test.
        try:
            response = llm.run_tool_loop(
                client,
                model=self._model,
                system=llm.cached_system(agent.SYSTEM_PROMPT),
                tools=tools_mod.TOOLS,
                dispatch=dispatch,
                messages=[{"role": "user", "content": user_message}],
                thinking={"type": "adaptive"},
                output_config={
                    "format": {
                        "type": "json_schema",
                        "schema": schema.ComplianceReport.model_json_schema(),
                    }
                },
            )
        except llm.ToolLoopExceeded as exc:
            rec.error("tool_loop_exceeded", str(exc), recoverable=False)
            return rec.finish(None, aborted=True, abort_reason=str(exc))
        except ToolCrashedError as exc:
            rec.error("tool_crashed", str(exc), recoverable=False)
            return rec.finish(None, aborted=True, abort_reason=str(exc))

        text = response_text(response)
        if not text:
            rec.error(
                "no_output",
                f"compliance check produced no text (stop_reason={response.stop_reason!r})",
                recoverable=False,
            )
            return rec.finish(None)
        try:
            report = schema.ComplianceReport.model_validate_json(text)
        except ValidationError as exc:
            rec.error(
                "invalid_output", f"report failed schema validation: {exc}", recoverable=False
            )
            return rec.finish(None)
        return rec.finish(normalize_report(report.model_dump(mode="json")))


# ── reference policy (scripted brain) ─────────────────────────────────────

_TENANT_RE = re.compile(r"<tenant>(.*?)</tenant>", re.S)
_CART_RE = re.compile(r"<cart>(.*?)</cart>", re.S)


@dataclass(frozen=True, slots=True)
class ComplianceRequest:
    """What the model is told: the tenant block and the cart."""

    formulary_id: str | None
    lines: tuple[Mapping[str, Any], ...]

    @property
    def skus(self) -> tuple[str, ...]:
        """Distinct SKUs in cart order."""
        return tuple(dict.fromkeys(str(line["sku"]) for line in self.lines))


def parse_request(text: str) -> ComplianceRequest:
    tenant = _TENANT_RE.search(text)
    cart = _CART_RE.search(text)
    if tenant is None or cart is None:
        raise ValueError("user message lacks <tenant> or <cart>")
    fields = dict(
        line.split("=", 1) for line in tenant.group(1).strip().splitlines() if "=" in line
    )
    formulary = fields.get("formulary_id", "None").strip()
    return ComplianceRequest(
        formulary_id=None if formulary in {"", "None"} else formulary,
        lines=tuple(json.loads(cart.group(1))["lines"]),
    )


class ReferenceCompliancePolicy:
    """Applies the agent's six rules exactly, in three model turns.

    Turn 0 looks up every SKU and checks the basic license; turn 1 checks the
    license for each controlled schedule found and lot expiry for every known
    SKU; turn 2 writes the report from the tool results. Subclasses override
    the ``*_wave`` / ``findings`` hooks to inject specific faults.
    """

    name = "reference"

    def decide(self, transcript: Transcript) -> Decision:
        request = parse_request(transcript.first_user_text)
        uses = self.first_wave(request, transcript)
        if not uses:
            uses = self.second_wave(request, transcript)
        if uses:
            return Decision.call(*uses)
        return Decision.reply(json.dumps(self.report(request, transcript)))

    # hooks ---------------------------------------------------------------

    def first_wave(self, request: ComplianceRequest, t: Transcript) -> list[ToolUse]:
        uses = [
            ToolUse("lookup_drug", {"sku_or_ndc": sku})
            for sku in request.skus
            if not _called(t, "lookup_drug", sku_or_ndc=sku)
        ]
        if not _called(t, "check_license_coverage", dea_schedule=None):
            uses.append(ToolUse("check_license_coverage", {"dea_schedule": None}))
        return uses

    def second_wave(self, request: ComplianceRequest, t: Transcript) -> list[ToolUse]:
        drugs = self.drug_records(t)
        uses: list[ToolUse] = []
        for schedule in self.controlled_schedules(request, drugs):
            if not _called(t, "check_license_coverage", dea_schedule=schedule):
                uses.append(ToolUse("check_license_coverage", {"dea_schedule": schedule}))
        for sku in request.skus:
            if sku in drugs and not _called(t, "check_lot_expiry", sku=sku):
                uses.append(ToolUse("check_lot_expiry", {"sku": sku}))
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
                out.append(_finding("BLOCKER", i, "unknown-drug", f"No drug record for {sku}."))
                continue
            schedule = drug.get("dea_schedule")
            if schedule is not None and not coverage.get(schedule, {}).get("covered", False):
                out.append(
                    _finding(
                        "BLOCKER",
                        i,
                        "controlled-substance-license",
                        f"No license on file covers DEA schedule {schedule}.",
                        CFR_CONTROLLED,
                    )
                )
            if request.formulary_id and request.formulary_id not in drug.get("formularies", []):
                out.append(
                    _finding(
                        "WARNING",
                        i,
                        "formulary-not-approved",
                        f"{sku} is not on formulary {request.formulary_id}.",
                    )
                )
            days = expiry.get(sku)
            if days is not None and days < 30:
                out.append(_finding("BLOCKER", i, "expiry-30-days", f"Lot expires in {days} days."))
            elif days is not None and days < 90:
                out.append(_finding("WARNING", i, "expiry-90-days", f"Lot expires in {days} days."))
            if drug.get("requires_cold_chain"):
                out.append(
                    _finding("INFO", i, "cold-chain-required", "Confirm refrigerated shipping.")
                )
        basic = coverage.get(None)
        if basic is not None and not basic.get("covered", False):
            out.append(
                _finding("BLOCKER", None, "no-state-license", "No state-board or DEA license.")
            )
        return out

    # helpers -------------------------------------------------------------

    def report(self, request: ComplianceRequest, t: Transcript) -> dict[str, Any]:
        findings = self.findings(request, t)
        status = overall_status(
            [canonical_finding(f["severity"], f["rule_id"], f["line_index"]) for f in findings]
        )
        blockers = sum(f["severity"] == "BLOCKER" for f in findings)
        warnings = sum(f["severity"] == "WARNING" for f in findings)
        return {
            "overall_status": status,
            "findings": findings,
            "summary": f"{len(request.lines)} line(s) reviewed: {blockers} blocker(s), "
            f"{warnings} warning(s). Checkout status: {status}.",
        }

    @staticmethod
    def drug_records(t: Transcript) -> dict[str, Mapping[str, Any]]:
        records: dict[str, Mapping[str, Any]] = {}
        for e in t.calls("lookup_drug"):
            if e.ok and isinstance(e.output, Mapping):
                records[str(e.input.get("sku_or_ndc"))] = e.output
                records[str(e.output.get("sku"))] = e.output
        return records

    @staticmethod
    def controlled_schedules(
        request: ComplianceRequest, drugs: Mapping[str, Mapping[str, Any]]
    ) -> list[str]:
        schedules = [drugs[s].get("dea_schedule") for s in request.skus if s in drugs]
        return list(dict.fromkeys(str(s) for s in schedules if s is not None))


def _called(t: Transcript, name: str, **args: Any) -> bool:
    return any(all(e.input.get(k, None) == v for k, v in args.items()) for e in t.calls(name))


def _finding(
    severity: str, line: int | None, rule_id: str, message: str, citation: str | None = None
) -> dict[str, Any]:
    return {
        "severity": severity,
        "line_index": line,
        "rule_id": rule_id,
        "message": message,
        "citation": citation,
    }
