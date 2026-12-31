"""Category ``compliance``: apply the checkout compliance policy to a cart.

Mirrors the rules of ``agents/compliance_checker`` so the dataset measures the
platform's real decision. Answer type: CHOICE (pass | warn | block).
Target labels are drawn uniformly and scenarios are rejection-sampled to hit
them, so a majority-class guesser scores ~33%, not more.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, replace

from evalkit.schemas import AnswerType, Difficulty, Expected
from golden_dataset.generators.base import GeneratedCase, sku

CHOICES = ("pass", "warn", "block")

POLICY = """\
POLICY (apply every rule to every cart line):
1. Unknown drug: if a line's drug is not in the drug master, the line is a BLOCKER.
2. Controlled substance: if the drug has a DEA schedule, the tenant must hold a DEA \
registration covering that schedule; otherwise BLOCKER.
3. State license: the tenant must have a state board pharmacy license on file; \
otherwise every cart is BLOCKED.
4. Formulary: if the drug is not on the tenant's formulary, WARNING.
5. Expiry: if the earliest available lot expires in fewer than 30 days, BLOCKER; \
in fewer than 90 days (but at least 30), WARNING.
6. Cold chain: drugs requiring refrigeration are INFO only (no effect on status).
Overall status: "block" if there is any BLOCKER, otherwise "warn" if there is any \
WARNING, otherwise "pass"."""

DRUGS: tuple[tuple[str, str | None, bool], ...] = (
    # (display name, DEA schedule, requires cold chain)
    ("Oxycodone HCl 5 mg tablet", "II", False),
    ("Fentanyl 25 mcg/hr transdermal patch", "II", False),
    ("Methylphenidate ER 18 mg tablet", "II", False),
    ("Buprenorphine 8 mg sublingual tablet", "III", False),
    ("Ketamine 50 mg/mL injection", "III", False),
    ("Testosterone cypionate 200 mg/mL vial", "III", False),
    ("Alprazolam 0.5 mg tablet", "IV", False),
    ("Lorazepam 2 mg/mL injection", "IV", True),
    ("Tramadol 50 mg tablet", "IV", False),
    ("Pregabalin 75 mg capsule", "V", False),
    ("Amoxicillin 500 mg capsule", None, False),
    ("Lisinopril 10 mg tablet", None, False),
    ("Atorvastatin 40 mg tablet", None, False),
    ("Insulin glargine 100 units/mL pen", None, True),
    ("Adalimumab 40 mg/0.8 mL syringe", None, True),
    ("Ceftriaxone 1 g vial", None, False),
    ("Enoxaparin 40 mg/0.4 mL syringe", None, False),
    ("Ondansetron 4 mg ODT", None, False),
)
SCHEDULES = ("II", "III", "IV", "V")


@dataclass(frozen=True, slots=True)
class Line:
    drug: str
    sku: str
    quantity: int
    known: bool
    schedule: str | None
    on_formulary: bool
    expiry_days: int
    cold_chain: bool


@dataclass(frozen=True, slots=True)
class Scenario:
    covered_schedules: tuple[str, ...]
    state_license: bool
    formulary: str
    lines: tuple[Line, ...]


def evaluate(s: Scenario) -> tuple[str, list[str]]:
    """Reference implementation of the policy. Returns (status, triggered rule ids)."""
    blockers: list[str] = []
    warnings: list[str] = []
    if not s.state_license:
        blockers.append("no-state-license")
    for i, line in enumerate(s.lines, 1):
        if not line.known:
            blockers.append(f"line{i}:unknown-drug")
            continue
        if line.schedule is not None and line.schedule not in s.covered_schedules:
            blockers.append(f"line{i}:controlled-substance-license")
        if not line.on_formulary:
            warnings.append(f"line{i}:formulary-not-approved")
        if line.expiry_days < 30:
            blockers.append(f"line{i}:expiry-30-days")
        elif line.expiry_days < 90:
            warnings.append(f"line{i}:expiry-90-days")
    status = "block" if blockers else "warn" if warnings else "pass"
    return status, blockers + warnings


def _expiry(r: random.Random, boundary: bool) -> int:
    if boundary:
        return r.choice((29, 30, 89, 90))
    return r.choice((r.randint(5, 28), r.randint(31, 88), r.randint(91, 540), r.randint(91, 540)))


def _line(r: random.Random, *, boundary: bool, allow_unknown: bool) -> Line:
    name, schedule, cold = r.choice(DRUGS)
    known = not (allow_unknown and r.random() < 0.12)
    if not known:
        name = r.choice(
            ("Zorvatinib 10 mg tablet", "Pelutamab 100 mg vial", "Quintrexol 5 mg capsule")
        )
        schedule, cold = None, False
    return Line(
        drug=name,
        sku=sku(r),
        quantity=r.choice((1, 2, 5, 10, 20, 30, 60, 100)),
        known=known,
        schedule=schedule,
        on_formulary=r.random() < 0.75,
        expiry_days=_expiry(r, boundary),
        cold_chain=cold,
    )


def _scenario(r: random.Random, difficulty: Difficulty) -> Scenario:
    covered = tuple(s for s in SCHEDULES if r.random() < 0.6)
    formulary = r.choice(("form_acute_care", "form_oncology", "form_retail_core"))
    if difficulty is Difficulty.EASY:
        # One line, at most one non-default factor.
        base = _line(r, boundary=False, allow_unknown=False)
        line = Line(
            base.drug,
            base.sku,
            base.quantity,
            True,
            base.schedule,
            True,
            r.randint(120, 540),
            base.cold_chain,
        )
        factor = r.choice(("none", "formulary", "expiry", "license"))
        if factor == "formulary":
            line = replace(line, on_formulary=False)
        elif factor == "expiry":
            line = replace(line, expiry_days=r.choice((r.randint(5, 28), r.randint(31, 88))))
        elif factor == "license" and line.schedule:
            covered = (
                tuple(s for s in covered if s != line.schedule)
                if r.random() < 0.5
                else tuple(sorted({*covered, line.schedule}, key=SCHEDULES.index))
            )
        return Scenario(covered, True, formulary, (line,))
    if difficulty is Difficulty.MEDIUM:
        lines = tuple(
            _line(r, boundary=r.random() < 0.3, allow_unknown=True) for _ in range(r.randint(1, 2))
        )
        return Scenario(covered, True, formulary, lines)
    lines = tuple(
        _line(r, boundary=r.random() < 0.5, allow_unknown=True) for _ in range(r.randint(3, 5))
    )
    return Scenario(covered, r.random() > 0.1, formulary, lines)


def render(s: Scenario) -> str:
    dea = (
        f"DEA registration covering schedules {', '.join(s.covered_schedules)}"
        if s.covered_schedules
        else "no DEA registration"
    )
    rows = []
    for i, ln in enumerate(s.lines, 1):
        master = (
            (f"DEA schedule {ln.schedule}" if ln.schedule else "not controlled")
            if ln.known
            else "NOT FOUND in drug master"
        )
        rows.append(
            f"{i}. {ln.drug} ({ln.sku}) x {ln.quantity} | {master} | on formulary "
            f"{s.formulary}: {'yes' if ln.on_formulary else 'no'} | earliest lot expires in "
            f"{ln.expiry_days} days | requires refrigeration: {'yes' if ln.cold_chain else 'no'}"
        )
    return (
        "Apply the compliance policy to the draft cart and report the overall checkout "
        f"status.\n\n{POLICY}\n\nTENANT:\n- Licenses on file: {dea}; state board pharmacy "
        f"license: {'yes' if s.state_license else 'no'}\n- Formulary: {s.formulary}\n\n"
        "CART:\n" + "\n".join(rows) + "\n\nAnswer with exactly one word: pass, warn or block."
    )


def _clean(line: Line, r: random.Random) -> Line:
    """Make a line compliant, preserving boundary-style expiry values (>= 90)."""
    expiry = line.expiry_days if line.expiry_days >= 90 else r.choice((90, r.randint(91, 540)))
    if not line.known:
        name, schedule, cold = r.choice(DRUGS)
        return Line(name, line.sku, line.quantity, True, schedule, True, expiry, cold)
    return replace(line, on_formulary=True, expiry_days=expiry)


def _inject_warning(line: Line, r: random.Random) -> Line:
    if r.random() < 0.5:
        return replace(line, on_formulary=False)
    return replace(line, expiry_days=r.choice((30, 89, r.randint(31, 88))))


def _repair(s: Scenario, target: str, r: random.Random) -> Scenario:
    """Constructively turn a random scenario into one whose status is ``target``."""
    lines = [_clean(ln, r) for ln in s.lines]
    covered = set(s.covered_schedules) | {ln.schedule for ln in lines if ln.schedule}
    state_license = True
    if target in ("warn", "block"):
        for i in r.sample(range(len(lines)), r.randint(1, len(lines))):
            lines[i] = _inject_warning(lines[i], r)
    if target == "block":
        kind = r.choice(
            ("expiry", "license", "unknown", "state")
            if len(lines) > 2
            else ("expiry", "license", "unknown")
        )
        i = r.randrange(len(lines))
        if kind == "expiry":
            lines[i] = replace(lines[i], expiry_days=r.choice((29, r.randint(3, 28))))
        elif kind == "license" and any(ln.schedule for ln in lines):
            sched = r.choice([ln.schedule for ln in lines if ln.schedule])
            covered.discard(sched)
        elif kind == "state":
            state_license = False
        else:
            lines[i] = Line(
                "Quintrexol 5 mg capsule",
                lines[i].sku,
                lines[i].quantity,
                False,
                None,
                lines[i].on_formulary,
                lines[i].expiry_days,
                False,
            )
    ordered = tuple(x for x in SCHEDULES if x in covered)
    return Scenario(ordered, state_license, s.formulary, tuple(lines))


class ComplianceGenerator:
    category = "compliance"

    def generate(self, difficulty: Difficulty, r: random.Random) -> GeneratedCase:
        target = r.choice(CHOICES)
        if difficulty is Difficulty.EASY:
            for _ in range(500):
                scenario = _scenario(r, difficulty)
                if evaluate(scenario)[0] == target:
                    break
            else:  # pragma: no cover - easy scenarios reach every label quickly
                raise RuntimeError(f"could not generate a {target!r} easy scenario")
        else:
            scenario = _repair(_scenario(r, difficulty), target, r)
        status, rules = evaluate(scenario)
        assert status == target, (status, target)
        tags = {"multi_line"} if len(scenario.lines) > 1 else set()
        if any(ln.schedule for ln in scenario.lines):
            tags.add("controlled")
        if any(ln.expiry_days in (29, 30, 89, 90) for ln in scenario.lines):
            tags.add("boundary")
        if any(ln.cold_chain for ln in scenario.lines):
            tags.add("cold_chain_distractor")
        return GeneratedCase(
            input=render(scenario),
            expected=Expected(answer_type=AnswerType.CHOICE, answer=status),
            context={"choices": list(CHOICES), "_triggered_rules": rules},
            tags=tuple(sorted(tags)),
        )
