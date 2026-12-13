"""Seeded PII benchmark: measures detector recall and precision.

Each document plants labelled PII of every supported type inside realistic
procurement templates, together with *decoys*: identifiers that look like
PII but are not (NDCs, SKUs, PO and lot numbers, ISO dates, prices,
checksum-invalid cards / DEA numbers / SSN-shaped strings). A span counts as
a true positive only if its type matches and it overlaps the planted span.
"""

from __future__ import annotations

import random
from collections import Counter
from dataclasses import dataclass, field

from evalkit.hashing import rng
from golden_dataset.generators.base import address, dea_number, person, phone
from golden_dataset.pii import PIIType, Span, detect, luhn_valid


@dataclass(frozen=True, slots=True)
class Planted:
    type: PIIType
    start: int
    end: int


@dataclass
class BenchDoc:
    text: str
    planted: list[Planted] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class TypeScore:
    planted: int
    found: int
    false_positives: int

    @property
    def recall(self) -> float:
        return self.found / self.planted if self.planted else 1.0


@dataclass(frozen=True, slots=True)
class BenchReport:
    n_docs: int
    per_type: dict[str, TypeScore]
    false_positives: int
    total_detections: int

    @property
    def recall(self) -> float:
        planted = sum(s.planted for s in self.per_type.values())
        return sum(s.found for s in self.per_type.values()) / planted if planted else 1.0

    @property
    def precision(self) -> float:
        if not self.total_detections:
            return 1.0
        return (self.total_detections - self.false_positives) / self.total_detections


class _Builder:
    def __init__(self) -> None:
        self.parts: list[str] = []
        self.planted: list[Planted] = []
        self.pos = 0

    def text(self, s: str) -> None:
        self.parts.append(s)
        self.pos += len(s)

    def pii(self, kind: PIIType, s: str) -> None:
        self.planted.append(Planted(kind, self.pos, self.pos + len(s)))
        self.text(s)

    def build(self) -> BenchDoc:
        return BenchDoc("".join(self.parts), self.planted)


def _card(r: random.Random) -> str:
    prefix = r.choice(("4", "51", "37", "6011"))
    length = 15 if prefix == "37" else 16
    body = prefix + "".join(str(r.randint(0, 9)) for _ in range(length - len(prefix) - 1))
    check = next(d for d in "0123456789" if luhn_valid(body + d))
    digits = body + check
    return " ".join(digits[i : i + 4] for i in range(0, len(digits), 4))


def _npi(r: random.Random) -> str:
    body = r.choice("12") + "".join(str(r.randint(0, 9)) for _ in range(8))
    return body + next(d for d in "0123456789" if luhn_valid("80840" + body + d))


def _ssn(r: random.Random) -> str:
    return f"{r.randint(100, 665):03d}-{r.randint(1, 99):02d}-{r.randint(1, 9999):04d}"


def _decoys(r: random.Random) -> str:
    bad_card = "4111 1111 1111 1112"  # Luhn-invalid
    bad_dea = "AB1234567"  # wrong check digit
    return (
        f"NDC {r.randint(10000, 99999)}-{r.randint(1000, 9999)}-{r.randint(10, 99)}, "
        f"SKU-{r.randint(10000, 99999)}, PO-2026-{r.randint(1, 999999):06d}, lot "
        f"L{r.randint(1000, 9999)}, shipped 2026-{r.randint(1, 12):02d}-{r.randint(1, 28):02d}, "
        f"total $1,{r.randint(100, 999)}.{r.randint(10, 99)}, ref {bad_card}, "
        f"registry {bad_dea}, batch 000-12-3456, version 10.0.{r.randint(0, 300)}.1"
    )


def make_doc(r: random.Random) -> BenchDoc:
    b = _Builder()
    name, email = person(r)
    b.text("From the vendor portal. Contact: ")
    b.pii(PIIType.PERSON_NAME, name)
    b.text(" <")
    b.pii(PIIType.EMAIL, email)
    b.text(">, tel ")
    b.pii(PIIType.PHONE, phone(r))
    b.text(".\nShip to: ")
    b.pii(PIIType.STREET_ADDRESS, address(r))
    b.text(".\nPrescriber NPI ")
    b.pii(PIIType.NPI, _npi(r))
    b.text(", DEA ")
    b.pii(PIIType.DEA_NUMBER, dea_number(r, name.split()[-1]))
    b.text(".\nPatient ")
    pname, _ = person(r)
    b.pii(PIIType.PERSON_NAME, pname)
    b.text(", DOB ")
    b.pii(
        PIIType.DATE_OF_BIRTH,
        f"{r.randint(1, 12):02d}/{r.randint(1, 28):02d}/19{r.randint(40, 99)}",
    )
    b.text(", MRN ")
    b.pii(PIIType.MRN, f"MR-{r.randint(100000, 999999)}")
    b.text(", SSN ")
    b.pii(PIIType.SSN, _ssn(r))
    b.text(".\nPaid with card ")
    b.pii(PIIType.CREDIT_CARD, _card(r))
    b.text(" from ")
    b.pii(PIIType.IP_ADDRESS, f"10.{r.randint(0, 255)}.{r.randint(0, 255)}.{r.randint(1, 254)}")
    b.text(".\nDecoys: " + _decoys(r) + "\n")
    return b.build()


def run_benchmark(n_docs: int = 500, seed: int = 0) -> BenchReport:
    planted: Counter[str] = Counter()
    found: Counter[str] = Counter()
    fps: Counter[str] = Counter()
    total = 0
    for i in range(n_docs):
        doc = make_doc(rng(seed, "pii-bench", i))
        spans: list[Span] = detect(doc.text)
        total += len(spans)
        for p in doc.planted:
            planted[p.type] += 1
            if any(s.type is p.type and s.start < p.end and p.start < s.end for s in spans):
                found[p.type] += 1
        for s in spans:
            if not any(
                s.type is p.type and s.start < p.end and p.start < s.end for p in doc.planted
            ):
                fps[s.type] += 1
    per_type = {t.value: TypeScore(planted[t], found[t], fps[t]) for t in PIIType}
    return BenchReport(
        n_docs=n_docs, per_type=per_type, false_positives=sum(fps.values()), total_detections=total
    )
