"""PII detection, scrubbing and the seeded benchmark."""

from __future__ import annotations

import pytest

from evalkit.hashing import rng
from golden_dataset.pii import (
    PIIType,
    Scrubber,
    dea_valid,
    detect,
    luhn_valid,
    npi_valid,
    scan,
)
from golden_dataset.pii_bench import make_doc, run_benchmark

KEY = b"k" * 32


def kinds(text: str) -> list[PIIType]:
    return [s.type for s in detect(text)]


@pytest.mark.parametrize(
    ("text", "kind", "value"),
    [
        ("mail dana.whitfield@clinic.example now", PIIType.EMAIL, "dana.whitfield@clinic.example"),
        ("call (415) 555-0142 today", PIIType.PHONE, "(415) 555-0142"),
        ("call +1 608 555 0138", PIIType.PHONE, "+1 608 555 0138"),
        ("SSN 123-45-6789.", PIIType.SSN, "123-45-6789"),
        ("card 4111 1111 1111 1111 ok", PIIType.CREDIT_CARD, "4111 1111 1111 1111"),
        ("Prescriber NPI 1234567893", PIIType.NPI, "1234567893"),
        ("DEA AB1234563 on file", PIIType.DEA_NUMBER, "AB1234563"),
        ("from 192.168.10.4.", PIIType.IP_ADDRESS, "192.168.10.4"),
        (
            "Ship to: 241 Juniper Drive, Madison, WI 53779",
            PIIType.STREET_ADDRESS,
            "241 Juniper Drive, Madison, WI 53779",
        ),
        ("Patient Elena Moreau, DOB 04/12/1961", PIIType.DATE_OF_BIRTH, "04/12/1961"),
        ("MRN MR-123456 admitted", PIIType.MRN, "MR-123456"),
        ("Contact: Tomás Okafor, ext", PIIType.PERSON_NAME, "Tomás Okafor"),
    ],
)
def test_detects_each_type(text: str, kind: PIIType, value: str) -> None:
    spans = [s for s in detect(text) if s.type is kind]
    assert [s.value for s in spans] == [value]
    assert text[spans[0].start : spans[0].end] == value


@pytest.mark.parametrize(
    "text",
    [
        "NDC 00020-5434-86 and SKU-53088",  # product codes
        "PO-2026-002147 placed 2026-10-30",  # PO number and ISO date
        "ref 4111 1111 1111 1112",  # Luhn-invalid card
        "registry AB1234567",  # DEA with a bad check digit
        "batch 000-12-3456",  # SSN-shaped but invalid area
        "upgrade to version 10.0.12.1",  # dotted-quad version string
        "total $15,261.32 for lot L4821",
        "NPI-like 1234567890 without a cue",  # 10 digits, no NPI cue
        "phone-ish 5550142",  # no separators
    ],
)
def test_decoys_are_not_pii(text: str) -> None:
    assert detect(text) == []


def test_checksums() -> None:
    assert luhn_valid("4111111111111111")
    assert not luhn_valid("4111111111111112")
    assert npi_valid("1234567893")
    assert not npi_valid("1234567890")
    assert dea_valid("AB1234563")
    assert not dea_valid("AB1234567")


def test_overlaps_resolve_to_longest_span() -> None:
    # The email contains a name-like token; only the email is reported.
    assert kinds("Contact: dana@clinic.example") == [PIIType.EMAIL]


def test_scrub_is_consistent_within_a_value() -> None:
    value = {
        "input": "Email dana@x.example or dana@x.example; cc li@x.example",
        "nested": ["dana@x.example"],
    }
    res = Scrubber(KEY).scrub(value)
    assert res.value == {
        "input": "Email [EMAIL_1] or [EMAIL_1]; cc [EMAIL_2]",
        "nested": ["[EMAIL_1]"],
    }
    assert res.counts[PIIType.EMAIL] == 4
    assert set(res.digests) == {"[EMAIL_1]", "[EMAIL_2]"}
    assert "dana" not in repr(res.digests)


def test_scrub_is_idempotent_and_leaves_no_residue() -> None:
    doc = make_doc(rng(1, "doc")).text
    s = Scrubber(KEY)
    once = s.scrub(doc).value
    assert s.scrub(once).value == once
    assert not scan(once)
    assert scan(doc)


def test_digests_depend_on_key_but_placeholders_do_not() -> None:
    text = "Contact: Dana Whitfield, dana@x.example"
    a = Scrubber(b"a" * 16).scrub(text)
    b = Scrubber(b"b" * 16).scrub(text)
    assert a.value == b.value
    assert a.digests != b.digests


def test_short_key_rejected() -> None:
    with pytest.raises(ValueError, match="16 bytes"):
        Scrubber(b"short")


def test_non_string_leaves_untouched() -> None:
    assert Scrubber(KEY).scrub({"n": 5, "f": 1.5, "b": True, "x": None}).value == {
        "n": 5,
        "f": 1.5,
        "b": True,
        "x": None,
    }


def test_benchmark_meets_acceptance_bar() -> None:
    rep = run_benchmark(n_docs=300, seed=11)
    assert rep.recall >= 0.99
    assert rep.precision >= 0.99
    assert set(rep.per_type) == {t.value for t in PIIType}
    for score in rep.per_type.values():
        assert score.recall >= 0.99
