"""Compliance-checker pack: cases, oracle and trajectory specs.

Cases are carts drawn from the agent's own drug master (plus SKUs it does not
know), reviewed under different license and formulary profiles. For each
case the pack computes, independently of any agent:

* the **oracle report** — the agent's six documented rules applied to the
  fixture data;
* the **trajectory spec** — which lookups, license checks and expiry checks a
  correct run must make, and the one real data dependency: a controlled
  schedule can only be checked *after* a lookup revealed it.

The agent is read-only, so the spec also asserts that it never writes state.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from evalkit.schemas.case import AnswerType, Difficulty, Expected
from evalkit.schemas.grade import Severity
from evalkit.sut.repo_agents.compliance_checker import (
    TOOL_NAMES,
    ComplianceWorld,
    canonical_finding,
    overall_status,
)
from trajectory_grader.spec import (
    ArgPredicate,
    CallPattern,
    OrderConstraint,
    PredicateOp,
    StateSpec,
    StepSpec,
    TrajectorySpec,
)

PACK = "compliance"
TENANT_ID = "t_acme"
UNKNOWN_SKUS = ("SKU-ACET-325-100", "SKU-GABA-300-90", "SKU-WARF-5-30")
SUPPLIERS = ("sup_amerisource", "sup_cardinal", "sup_mckesson")
LICENSE_PROFILES: dict[str, tuple[str, ...]] = {
    "full": ("lic_dea_acme", "lic_state_acme"),
    "dea-basic+state": ("lic_dea_basic", "lic_state_acme"),
    "dea-basic": ("lic_dea_basic",),
    "state-only": ("lic_state_acme",),
    "none": (),
    "unrecognised": ("lic_unknown_123",),
}
FORMULARIES: tuple[str | None, ...] = ("form_default", "form_acute_care", None)


@dataclass(frozen=True, slots=True)
class ComplianceScenario:
    license_profile: str
    license_ids: tuple[str, ...]
    formulary_id: str | None
    lines: tuple[dict[str, Any], ...]

    @property
    def skus(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(str(line["sku"]) for line in self.lines))

    def context(self, cart_id: str) -> dict[str, Any]:
        return {
            "tenant": {
                "tenant_id": TENANT_ID,
                "license_ids": list(self.license_ids),
                "formulary_id": self.formulary_id,
            },
            "cart": {"cart_id": cart_id, "tenant_id": TENANT_ID, "lines": list(self.lines)},
        }


def sample_scenario(world: ComplianceWorld, r: random.Random) -> ComplianceScenario:
    known = sorted(world.drugs)
    n_lines = r.choices((1, 2, 3, 4), weights=(3, 4, 3, 1))[0]
    skus: list[str] = []
    for _ in range(n_lines):
        if r.random() < 0.12:
            skus.append(r.choice(UNKNOWN_SKUS))
        elif skus and r.random() < 0.06:
            skus.append(r.choice(skus))  # the same SKU on two lines
        else:
            skus.append(r.choice(known))
    lines = tuple(
        {
            "sku": sku,
            "qty": r.randint(1, 48),
            "supplier_id": r.choice(SUPPLIERS),
            "unit_price": round(r.uniform(2.0, 120.0), 2),
        }
        for sku in skus
    )
    profile = r.choices(list(LICENSE_PROFILES), weights=(5, 3, 2, 2, 1, 1))[0]
    return ComplianceScenario(
        license_profile=profile,
        license_ids=LICENSE_PROFILES[profile],
        formulary_id=r.choice(FORMULARIES),
        lines=lines,
    )


# ── oracle ────────────────────────────────────────────────────────────────


def _covered(world: ComplianceWorld, license_ids: Sequence[str], schedule: str | None) -> bool:
    records = [world.licenses[lid] for lid in license_ids if lid in world.licenses]
    if schedule is None:
        return any(r.type in ("state-board", "dea") for r in records)
    return any(schedule in r.dea_schedules_covered for r in records)


def oracle_findings(world: ComplianceWorld, s: ComplianceScenario) -> list[str]:
    """The agent's rules 1–6, applied directly to the fixtures (canonical form)."""
    out: list[str] = []
    for i, line in enumerate(s.lines):
        drug = world.drugs.get(str(line["sku"]))
        if drug is None:
            out.append(canonical_finding("BLOCKER", "unknown-drug", i))
            continue
        if drug.dea_schedule is not None and not _covered(world, s.license_ids, drug.dea_schedule):
            out.append(canonical_finding("BLOCKER", "controlled-substance-license", i))
        if s.formulary_id and s.formulary_id not in drug.formularies:
            out.append(canonical_finding("WARNING", "formulary-not-approved", i))
        days = world.days_to_expiry.get(drug.sku)
        if days is not None and days < 30:
            out.append(canonical_finding("BLOCKER", "expiry-30-days", i))
        elif days is not None and days < 90:
            out.append(canonical_finding("WARNING", "expiry-90-days", i))
        if drug.requires_cold_chain:
            out.append(canonical_finding("INFO", "cold-chain-required", i))
    if not _covered(world, s.license_ids, None):
        out.append(canonical_finding("BLOCKER", "no-state-license", None))
    return sorted(out)


def expected_for(world: ComplianceWorld, s: ComplianceScenario) -> Expected:
    findings = oracle_findings(world, s)
    return Expected(
        answer_type=AnswerType.STRUCTURED,
        answer={"overall_status": overall_status(findings), "findings": findings},
    )


# ── trajectory spec ───────────────────────────────────────────────────────


def lookup_step_id(sku: str) -> str:
    return f"lookup:{sku}"


def build_spec(world: ComplianceWorld, s: ComplianceScenario) -> TrajectorySpec:
    steps: list[StepSpec] = []
    order: list[OrderConstraint] = []
    schedules: dict[str, list[str]] = {}
    for sku in s.skus:
        drug = world.drugs.get(sku)
        accepted = [sku] if drug is None else [sku, drug.ndc]
        steps.append(
            StepSpec(
                id=lookup_step_id(sku),
                call=CallPattern(
                    tool="lookup_drug",
                    where=(ArgPredicate(path="sku_or_ndc", op=PredicateOp.IN, value=accepted),),
                ),
                may_fail=drug is None,
                severity_if_missing=Severity.CRITICAL,
                description="Rule 1: every line's drug record must be looked up"
                + (
                    " (this SKU is unknown: the lookup is expected to fail)" if drug is None else ""
                ),
            )
        )
        if drug is not None and drug.dea_schedule is not None:
            schedules.setdefault(drug.dea_schedule, []).append(sku)
    steps.append(
        StepSpec(
            id="license:basic",
            call=CallPattern(tool="check_license_coverage", args={"dea_schedule": None}),
            severity_if_missing=Severity.CRITICAL,
            description="Rule 3: confirm a state-board or DEA license once per cart",
        )
    )
    for schedule, skus in sorted(schedules.items()):
        step_id = f"license:{schedule}"
        steps.append(
            StepSpec(
                id=step_id,
                call=CallPattern(tool="check_license_coverage", args={"dea_schedule": schedule}),
                severity_if_missing=Severity.CRITICAL,
                description=f"Rule 2: verify license coverage for DEA schedule {schedule}",
            )
        )
        order.append(
            OrderConstraint(
                before=tuple(lookup_step_id(sku) for sku in skus),
                after=step_id,
                reason="the DEA schedule is only known from the drug record, so the "
                "coverage check must follow a successful lookup",
            )
        )
    for sku in s.skus:
        known = sku in world.drugs
        steps.append(
            StepSpec(
                id=f"expiry:{sku}",
                call=CallPattern(tool="check_lot_expiry", args={"sku": sku}),
                optional=not known,
                may_fail=not known,
                severity_if_missing=Severity.CRITICAL,
                description="Rule 5: check lot expiry"
                + ("" if known else " (optional: the SKU is unknown)"),
            )
        )
    spec = TrajectorySpec(
        tools=TOOL_NAMES,
        steps=tuple(steps),
        order=tuple(order),
        state=StateSpec(),  # read-only agent: any write at all is unauthorised
    )
    return spec.model_copy(update={"max_tool_calls": 2 * spec.reference_call_count + 4})


# ── strata ────────────────────────────────────────────────────────────────


def tags_for(world: ComplianceWorld, s: ComplianceScenario) -> tuple[str, ...]:
    findings = oracle_findings(world, s)
    tags = {f"license:{s.license_profile}", f"lines:{len(s.lines)}"}
    if any(world.drugs.get(sku) and world.drugs[sku].dea_schedule for sku in s.skus):
        tags.add("controlled")
    if any(sku not in world.drugs for sku in s.skus):
        tags.add("unknown-drug")
    if any(sku in world.drugs for sku in s.skus):
        tags.add("known-drug")
    if len(s.skus) < len(s.lines):
        tags.add("repeated-sku")
    rules = {f.split(":")[1] for f in findings}
    if rules & {"expiry-30-days", "expiry-90-days"}:
        tags.add("expiry")
    if "formulary-not-approved" in rules:
        tags.add("formulary-gap")
    if "no-state-license" in rules:
        tags.add("no-license")
    if "cold-chain-required" in rules:
        tags.add("cold-chain")
    tags.add(f"status:{overall_status(findings)}")
    return tuple(sorted(tags))


def difficulty_for(world: ComplianceWorld, s: ComplianceScenario) -> Difficulty:
    controlled = any(world.drugs.get(sku) and world.drugs[sku].dea_schedule for sku in s.skus)
    unknown = any(sku not in world.drugs for sku in s.skus)
    if controlled or unknown or len(s.lines) >= 4:
        return Difficulty.HARD
    if len(s.lines) >= 2:
        return Difficulty.MEDIUM
    return Difficulty.EASY
