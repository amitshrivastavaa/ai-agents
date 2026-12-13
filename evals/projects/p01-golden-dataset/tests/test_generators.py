"""Generators: every oracle is re-derived *from the rendered text* by an
independent parser, so a bug in a generator's arithmetic or rendering cannot
hide behind the generator's own computation."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from decimal import ROUND_HALF_UP, Decimal

import pytest

from evalkit.hashing import rng
from evalkit.schemas import AnswerType, Difficulty
from golden_dataset.generators import GENERATORS
from golden_dataset.generators.base import GeneratedCase, dea_number
from golden_dataset.generators.dosage import half_unit, is_rounding_tie
from golden_dataset.pii import dea_valid

LEVELS = (Difficulty.EASY, Difficulty.MEDIUM, Difficulty.HARD)
N = 60


def samples(category: str, difficulty: Difficulty, n: int = N) -> list[GeneratedCase]:
    gen = GENERATORS[category]
    return [
        gen.generate(difficulty, rng(7, "test", category, difficulty.value, i)) for i in range(n)
    ]


def q(value: Decimal, places: int) -> Decimal:
    return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


@pytest.mark.parametrize("category", list(GENERATORS))
@pytest.mark.parametrize("difficulty", LEVELS)
def test_generation_is_deterministic(category: str, difficulty: Difficulty) -> None:
    gen = GENERATORS[category]
    a = gen.generate(difficulty, rng(1, category, difficulty.value))
    b = gen.generate(difficulty, rng(1, category, difficulty.value))
    assert a == b
    c = gen.generate(difficulty, rng(2, category, difficulty.value))
    assert c.input != a.input


# ── dosage ────────────────────────────────────────────────────────────────

_EASY_MED = re.compile(
    r"weighing (?P<w>[\d.]+) kg is ordered \w+ (?P<d>[\d.]+) mg/kg"
    r"(?:.*?solution is (?P<c>[\d.]+) mg/mL)?",
    re.S,
)
_HARD = re.compile(
    r"weighs (?P<lb>\d+) lb .*? ordered at (?P<daily>[\d.]+) mg/kg/day, divided every "
    r"(?P<interval>\d+) hours \((?P<n>\d) equal doses per day\), with a maximum single dose of "
    r"(?P<max>[\d.]+) mg\. The available solution is (?P<c>[\d.]+) mg/mL",
    re.S,
)


@pytest.mark.parametrize("difficulty", LEVELS)
def test_dosage_oracle(difficulty: Difficulty) -> None:
    for case in samples("dosage", difficulty):
        exp = case.expected
        assert exp.answer_type is AnswerType.NUMERIC
        if difficulty is Difficulty.HARD:
            m = _HARD.search(case.input)
            assert m, case.input
            n = int(m["n"])
            assert int(m["interval"]) * n == 24
            per_dose = Decimal(m["daily"]) * (Decimal(m["lb"]) / Decimal("2.2")) / n
            exact = min(per_dose, Decimal(m["max"])) / Decimal(m["c"])
            places = 2
            assert ("max_dose_cap" in case.tags) == (per_dose > Decimal(m["max"]))
        else:
            m = _EASY_MED.search(case.input)
            assert m, case.input
            exact = Decimal(m["w"]) * Decimal(m["d"])
            places = 1
            if difficulty is Difficulty.MEDIUM:
                exact /= Decimal(m["c"])
                places = 2
        assert Decimal(str(exp.answer)) == q(exact, places)
        assert exp.tolerance == half_unit(places)
        assert not is_rounding_tie(exact, places)
        assert f"{places} decimal place" in case.input


def test_rounding_tie_detection() -> None:
    assert is_rounding_tie(Decimal("8.125"), 2)
    assert is_rounding_tie(Decimal("0.05"), 1)
    assert not is_rounding_tie(Decimal("8.1251"), 2)
    assert not is_rounding_tie(Decimal("8.12"), 2)
    assert half_unit(2) == 0.005


# ── spend ─────────────────────────────────────────────────────────────────


def _table(text: str) -> list[tuple[str, str, str, Decimal]]:
    body = text.split("month,supplier,category,amount_usd\n", 1)[1]
    rows = []
    for line in body.strip().splitlines():
        m, s, c, a = line.split(",")
        rows.append((m, s, c, Decimal(a)))
    return rows


def test_spend_easy_total() -> None:
    for case in samples("spend", Difficulty.EASY):
        target = re.search(r"spent with (.+?) across", case.input)
        assert target
        total = sum((a for _, s, _, a in _table(case.input) if s == target[1]), Decimal(0))
        assert Decimal(str(case.expected.answer)) == total
        assert case.expected.tolerance == 0.005


def test_spend_medium_change() -> None:
    for case in samples("spend", Difficulty.MEDIUM):
        m = re.search(r"did (.+?) spend change from (\d{4}-\d\d) to (\d{4}-\d\d)", case.input)
        assert m
        cat, m1, m2 = m.groups()
        by: dict[str, Decimal] = defaultdict(Decimal)
        for month, _, c, a in _table(case.input):
            if c == cat:
                by[month] += a
        change = (by[m2] - by[m1]) / by[m1] * 100
        assert Decimal(str(case.expected.answer)) == q(change, 1)
        assert not is_rounding_tie(change, 1)


def test_spend_hard_concentration_margin() -> None:
    for case in samples("spend", Difficulty.HARD):
        assert case.expected.answer_type is AnswerType.SET
        m = re.search(r"more than (\d+)% of (.+?) spend", case.input)
        assert m, case.input[:300]
        threshold, cat = Decimal(m[1]), m[2]
        q1 = [(s, a) for mo, s, c, a in _table(case.input) if c == cat and mo <= "2026-03"]
        total = sum((a for _, a in q1), Decimal(0))
        share: dict[str, Decimal] = defaultdict(Decimal)
        for s, a in q1:
            share[s] += a / total * 100
        assert sorted(s for s, v in share.items() if v > threshold) == case.expected.answer
        assert all(abs(v - threshold) >= 1 for v in share.values())


# ── NDC ───────────────────────────────────────────────────────────────────


def _to_11(ten: str) -> str:
    a, b, c = ten.split("-")
    return f"{a.zfill(5)}-{b.zfill(4)}-{c.zfill(2)}"


@pytest.mark.parametrize("difficulty", [Difficulty.EASY, Difficulty.MEDIUM])
def test_ndc_padding(difficulty: Difficulty) -> None:
    for case in samples("ndc", difficulty):
        ten = re.search(r"NDC (\d{4,5}-\d{3,4}-\d{1,2})", case.input)
        assert ten
        assert len(ten[1].replace("-", "")) == 10
        assert case.expected.answer == _to_11(ten[1])
        assert case.expected.acceptable == [_to_11(ten[1]).replace("-", "")]


def test_ndc_hard_package_lookup() -> None:
    for case in samples("ndc", Difficulty.HARD):
        target = re.search(r"billing NDC for the (.+?)\?", case.input)
        assert target
        listing = dict(re.findall(r"- (.+?): NDC (\d+-\d+-\d+)", case.input))
        assert target[1] in listing
        assert case.expected.answer == _to_11(listing[target[1]]).replace("-", "")
        # Packages of one product share labeler + product code.
        assert len({ndc.rsplit("-", 1)[0] for ndc in listing.values()}) == 1
        assert len(set(listing.values())) == len(listing)


# ── PO extraction ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("difficulty", LEVELS)
def test_po_oracle_consistent_with_document(difficulty: Difficulty) -> None:
    for case in samples("po_extraction", difficulty):
        ans = case.expected.answer
        assert set(ans) == {"po_number", "order_date", "vendor", "currency", "line_items", "total"}
        assert ans["po_number"] in case.input
        assert ans["vendor"] in case.input
        assert re.fullmatch(r"\d{4}-\d\d-\d\d", ans["order_date"])
        assert ans["currency"] in {"USD", "EUR", "GBP"}
        for item in ans["line_items"]:
            assert item["sku"] in case.input
        subtotal = sum(Decimal(str(i["unit_price"])) * i["quantity"] for i in ans["line_items"])
        shipping = re.search(r"(?:Shipping is \D*|Shipping & handling: )([\d,]+\.\d\d)", case.input)
        expected_total = subtotal + (Decimal(shipping[1].replace(",", "")) if shipping else 0)
        assert Decimal(str(ans["total"])) == expected_total
        assert "contains_pii" in case.tags
        if difficulty is Difficulty.HARD:
            cancelled = re.findall(r"\| (SKU-\d+) \|[^\n]*\| CANCELLED \|", case.input)
            assert len(cancelled) == 1
            assert cancelled[0] not in {i["sku"] for i in ans["line_items"]}


# ── compliance ────────────────────────────────────────────────────────────

_LINE = re.compile(
    r"^\d+\. .+? \(SKU-\d+\) x \d+ \| (?P<master>.+?) \| on formulary \S+: (?P<form>yes|no) \| "
    r"earliest lot expires in (?P<exp>\d+) days \| requires refrigeration: (?:yes|no)$",
    re.M,
)


def _policy(text: str) -> str:
    """Independent implementation of the six-rule policy, applied to the rendered text."""
    licence = re.search(r"Licenses on file: (.+?); state board pharmacy license: (yes|no)", text)
    assert licence
    covered = set()
    if licence[1].startswith("DEA registration covering schedules "):
        covered = set(licence[1].removeprefix("DEA registration covering schedules ").split(", "))
    block = licence[2] == "no"
    warn = False
    lines = list(_LINE.finditer(text))
    assert lines
    for ln in lines:
        master = ln["master"]
        if master == "NOT FOUND in drug master":
            block = True
            continue
        if (
            master.startswith("DEA schedule ")
            and master.removeprefix("DEA schedule ") not in covered
        ):
            block = True
        warn |= ln["form"] == "no"
        days = int(ln["exp"])
        block |= days < 30
        warn |= 30 <= days < 90
    return "block" if block else "warn" if warn else "pass"


@pytest.mark.parametrize("difficulty", LEVELS)
def test_compliance_oracle(difficulty: Difficulty) -> None:
    labels = Counter()
    for case in samples("compliance", difficulty, n=90):
        assert case.expected.answer_type is AnswerType.CHOICE
        assert case.context["choices"] == ["pass", "warn", "block"]
        assert _policy(case.input) == case.expected.answer
        assert all(not k.startswith("_") or k == "_triggered_rules" for k in case.context)
        labels[case.expected.answer] += 1
    # Each label is well represented (the generator targets a uniform mix).
    assert min(labels.values()) >= 15, labels


# ── shared vocabulary ─────────────────────────────────────────────────────


def test_synthetic_dea_numbers_are_checksum_valid() -> None:
    r = rng(3, "dea")
    numbers = [dea_number(r, surname) for surname in ("Okafor", "Iyer", "Brennan") * 70]
    assert all(dea_valid(n) for n in numbers)
    assert all(n[1] == s[0] for n, s in zip(numbers, ("O", "I", "B") * 70, strict=True))


def test_contact_details_are_reserved_fictional_ranges() -> None:
    for case in samples("po_extraction", Difficulty.EASY):
        emails = re.findall(r"[\w.+-]+@([\w.-]+)", case.input)
        assert emails
        assert all(d.endswith(".example") for d in emails)
        assert re.search(r"555[ .-]?01\d\d", case.input)
