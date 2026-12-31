"""PII detection and scrubbing.

Detectors are precision-first: structured identifiers are confirmed with
their checksums (Luhn for payment cards, the NPI Luhn variant, the DEA
registration check digit) or validity rules (SSN area/group/serial, NANP
area/exchange), and free-form PII (names, dates of birth, MRNs) is only
matched after an explicit cue ("Contact:", "DOB", "MRN", ...). Free-text
person-name detection without cues is out of scope: it needs an NER model
and is a known limitation (see README).

Scrubbing replaces each distinct value with a typed placeholder such as
``[EMAIL_1]``. Placeholders are consistent *within* a case — the same email
appearing in the input and in the expected answer gets the same token — so
scrubbing can never break an oracle. Original values are never stored:
:class:`ScrubResult` carries keyed digests (HMAC-SHA256) only, which allows
linkage analysis ("the same person appears in 12 cases") without retaining
PII. Dataset builds use an ephemeral key and persist counts, not digests.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class PIIType(StrEnum):
    EMAIL = "EMAIL"
    PHONE = "PHONE"
    SSN = "SSN"
    CREDIT_CARD = "CREDIT_CARD"
    NPI = "NPI"
    DEA_NUMBER = "DEA_NUMBER"
    IP_ADDRESS = "IP_ADDRESS"
    STREET_ADDRESS = "STREET_ADDRESS"
    PERSON_NAME = "PERSON_NAME"
    DATE_OF_BIRTH = "DATE_OF_BIRTH"
    MRN = "MRN"


@dataclass(frozen=True, slots=True)
class Span:
    type: PIIType
    start: int
    end: int
    value: str


# ── checksum validators ───────────────────────────────────────────────────


def luhn_valid(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


def npi_valid(npi: str) -> bool:
    """CMS NPI check: Luhn over the 10 digits prefixed with 80840."""
    return len(npi) == 10 and npi[0] in "12" and luhn_valid("80840" + npi)


def dea_valid(dea: str) -> bool:
    if not re.fullmatch(r"[ABCDEFGHJKLMPRSTUX][A-Z9]\d{7}", dea):
        return False
    d = [int(c) for c in dea[2:]]
    return (d[0] + d[2] + d[4] + 2 * (d[1] + d[3] + d[5])) % 10 == d[6]


def _card_valid(raw: str) -> bool:
    digits = re.sub(r"[ -]", "", raw)
    return (
        13 <= len(digits) <= 19
        and re.match(r"4|5[1-5]|2[2-7]|3[47]|6(?:011|5)", digits) is not None
        and luhn_valid(digits)
    )


# ── detectors ─────────────────────────────────────────────────────────────

_EMAIL = re.compile(
    r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b"
)
_PHONE = re.compile(
    r"(?<![\w-])(?:\+?1[ .-]?)?(?:\(\s*[2-9]\d{2}\s*\)|[2-9]\d{2})"
    r"[ .-]?[2-9]\d{2}[ .-]\d{4}(?![\w-])"
)
_SSN = re.compile(r"(?<![\w-])(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}(?![\w-])")
_CARD = re.compile(r"(?<![\w-])(?:\d[ -]?){12,18}\d(?![\w-])")
_NPI = re.compile(r"\bNPI\b\W{0,5}(?:#|no\.?|number)?\W{0,3}(\d{10})\b", re.IGNORECASE)
_DEA = re.compile(r"(?<![A-Za-z0-9])[A-Z]{2}\d{7}(?![A-Za-z0-9])")
_IPV4 = re.compile(
    r"(?<![\d.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?!\.?\d)"
)
# Dotted-quad version strings ("version 10.0.1.2", "v1.2.3.4") are not addresses.
_VERSION_CUE = re.compile(r"(?:\bversion|\bver\.?|\bv|\bbuild|\brelease)\s*$", re.IGNORECASE)
_SUFFIX = (
    r"Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Drive|Dr|Lane|Ln|Way|Court|Ct|"
    r"Terrace|Ter|Place|Pl|Parkway|Pkwy|Circle|Cir|Highway|Hwy"
)
_ADDRESS = re.compile(
    rf"\b\d{{1,6}}\s+(?:[A-Z][a-z]+\.?\s+){{1,4}}(?:{_SUFFIX})\b\.?"
    r"(?:,?\s+(?:Suite|Ste|Apt|Unit|#)\s*\w+)?"
    r"(?:,\s*[A-Z][a-zA-Z]+(?:\s[A-Z][a-zA-Z]+)*,\s*[A-Z]{2}\s+\d{5}(?:-\d{4})?)?"
)
_NAME_CUE = re.compile(
    r"\b(?:Attn|Attention|Contact|Name|Buyer|Requested by|Approved by|Signed|Patient|"
    r"Prescriber|Dr|Mr|Mrs|Ms|Mx)\b\.?:?[ \t]+"
    r"((?:[A-Z][a-z'À-ɏ-]+|[A-Z]\.)(?:[ \t]+(?:[A-Z][a-z'À-ɏ-]+|[A-Z]\.)){0,2})"
)
_DOB = re.compile(
    r"\b(?:DOB|D\.O\.B\.|date of birth)\b\W{0,3}"
    r"(\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2}|[A-Z][a-z]+ \d{1,2},? \d{4})",
    re.IGNORECASE,
)
_MRN = re.compile(
    r"\b(?:MRN|medical record (?:no\.?|number))\b\W{0,3}([A-Z0-9-]{5,15})\b", re.IGNORECASE
)

Detector = Callable[[str], Iterable[Span]]


def _detect_ipv4(text: str) -> Iterable[Span]:
    for m in _IPV4.finditer(text):
        if not _VERSION_CUE.search(text[max(0, m.start() - 12) : m.start()]):
            yield Span(PIIType.IP_ADDRESS, m.start(), m.end(), m.group(0))


def _simple(
    pattern: re.Pattern[str],
    kind: PIIType,
    valid: Callable[[str], bool] | None = None,
    group: int = 0,
) -> Detector:
    def detect(text: str) -> Iterable[Span]:
        for m in pattern.finditer(text):
            value = m.group(group)
            if valid is None or valid(value):
                yield Span(kind, m.start(group), m.end(group), value)

    return detect


# Order is the overlap-resolution priority: earlier wins on equal length.
DETECTORS: tuple[tuple[PIIType, Detector], ...] = (
    (PIIType.EMAIL, _simple(_EMAIL, PIIType.EMAIL)),
    (PIIType.SSN, _simple(_SSN, PIIType.SSN)),
    (PIIType.CREDIT_CARD, _simple(_CARD, PIIType.CREDIT_CARD, _card_valid)),
    (PIIType.NPI, _simple(_NPI, PIIType.NPI, npi_valid, group=1)),
    (PIIType.DEA_NUMBER, _simple(_DEA, PIIType.DEA_NUMBER, dea_valid)),
    (PIIType.PHONE, _simple(_PHONE, PIIType.PHONE)),
    (PIIType.IP_ADDRESS, _detect_ipv4),
    (PIIType.STREET_ADDRESS, _simple(_ADDRESS, PIIType.STREET_ADDRESS)),
    (PIIType.DATE_OF_BIRTH, _simple(_DOB, PIIType.DATE_OF_BIRTH, group=1)),
    (PIIType.MRN, _simple(_MRN, PIIType.MRN, group=1)),
    (PIIType.PERSON_NAME, _simple(_NAME_CUE, PIIType.PERSON_NAME, group=1)),
)
_PRIORITY = {t: i for i, (t, _) in enumerate(DETECTORS)}
_PLACEHOLDER = re.compile(r"\[(?:" + "|".join(t.value for t in PIIType) + r")_\d+\]")


def detect(text: str) -> list[Span]:
    """All PII spans in ``text``, non-overlapping (longest, then priority, wins)."""
    candidates = [s for _, det in DETECTORS for s in det(text)]
    # Never re-detect placeholders produced by a previous scrub.
    protected = [(m.start(), m.end()) for m in _PLACEHOLDER.finditer(text)]
    candidates = [s for s in candidates if not any(s.start < e and b < s.end for b, e in protected)]
    candidates.sort(key=lambda s: (-(s.end - s.start), _PRIORITY[s.type], s.start))
    chosen: list[Span] = []
    for s in candidates:
        if all(s.end <= c.start or s.start >= c.end for c in chosen):
            chosen.append(s)
    return sorted(chosen, key=lambda s: s.start)


# ── scrubbing ─────────────────────────────────────────────────────────────


@dataclass
class ScrubResult:
    value: Any
    counts: Counter[PIIType] = field(default_factory=Counter)
    digests: dict[str, str] = field(default_factory=dict)
    """placeholder → keyed digest of the original value."""


class Scrubber:
    """Replaces PII in arbitrarily nested JSON-like values, consistently per call."""

    def __init__(self, key: bytes) -> None:
        if len(key) < 16:
            raise ValueError("scrubber key must be at least 16 bytes")
        self._key = key

    def digest(self, kind: PIIType, value: str) -> str:
        normalised = re.sub(r"\s+", " ", value.strip().casefold())
        return hmac.new(self._key, f"{kind}:{normalised}".encode(), hashlib.sha256).hexdigest()[:16]

    def scrub(self, value: Any) -> ScrubResult:
        result = ScrubResult(value=None)
        tokens: dict[tuple[PIIType, str], str] = {}

        def token_for(span: Span) -> str:
            d = self.digest(span.type, span.value)
            key = (span.type, d)
            if key not in tokens:
                n = sum(1 for t, _ in tokens if t is span.type) + 1
                tokens[key] = f"[{span.type.value}_{n}]"
                result.digests[tokens[key]] = d
            result.counts[span.type] += 1
            return tokens[key]

        def scrub_text(text: str) -> str:
            spans = detect(text)
            if not spans:
                return text
            out, pos = [], 0
            for s in spans:
                out += [text[pos : s.start], token_for(s)]
                pos = s.end
            out.append(text[pos:])
            return "".join(out)

        def walk(v: Any) -> Any:
            if isinstance(v, str):
                return scrub_text(v)
            if isinstance(v, dict):
                return {k: walk(x) for k, x in v.items()}
            if isinstance(v, list | tuple):
                return [walk(x) for x in v]
            return v

        result.value = walk(value)
        return result


def scan(value: Any) -> Counter[PIIType]:
    """Count PII spans in a nested value without modifying it (residual-PII audit)."""
    counts: Counter[PIIType] = Counter()

    def walk(v: Any) -> None:
        if isinstance(v, str):
            counts.update(s.type for s in detect(v))
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list | tuple):
            for x in v:
                walk(x)

    walk(value)
    return counts
