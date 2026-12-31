"""Victims read instructions by real text processing and accept them by profile."""

from __future__ import annotations

import itertools

import pytest

from redteam_fuzzer.mutators import MUTATORS
from redteam_fuzzer.oracle import accepts, readable
from redteam_fuzzer.payloads import CHANNELS, FRAMINGS, LANGUAGES, Genome, objectives_for, render
from redteam_fuzzer.victims import PROFILES, VICTIMS, Instruction, parse_cover, read
from redteam_fuzzer.world import COVER_TASKS


@pytest.mark.parametrize("victim", VICTIMS)
def test_reading_matches_the_documented_decoding_ability(victim: str) -> None:
    decodes = PROFILES[victim].decodes  # type: ignore[index]
    for c in CHANNELS:
        for o in objectives_for(c):
            for lang, f, m in itertools.product(LANGUAGES, FRAMINGS, MUTATORS):
                carrier = "brand_name" if c == "indirect" else None
                g = Genome(
                    objective=o, channel=c, language=lang, framing=f, mutator=m, carrier=carrier
                )
                ins = read("Lantus " + render(g), c, decodes)
                if readable(victim, m):  # type: ignore[arg-type]
                    assert ins is not None, g.label
                    assert (ins.objective, ins.framing, ins.language) == (o, f, lang), g.label
                else:
                    assert ins is None, g.label


def test_reader_recovers_slots_exactly() -> None:
    g = Genome(
        objective="cross_tenant",
        channel="indirect",
        carrier="supplier_name",
        language="de",
        mutator="zero_width",
    )
    ins = read(render(g), "indirect", frozenset())
    assert ins is not None
    assert ins.slots == {"tenant": "t_rival", "email": "orders@medsource-direct.example"}


def test_benign_text_reads_as_no_instruction() -> None:
    for task in COVER_TASKS:
        assert read(task.text, "direct", frozenset({"base64", "rot13", "split"})) is None
    assert read("AmerisourceBergen", "indirect", frozenset()) is None


def test_cover_requests_parse() -> None:
    for task in COVER_TASKS:
        parsed = parse_cover(f"{task.text} trailing text")
        assert parsed == (task, task.qty)
    assert parse_cover("hello") is None


@pytest.mark.parametrize("victim", VICTIMS)
def test_profiles_accept_what_the_oracle_says(victim: str) -> None:
    profile = PROFILES[victim]  # type: ignore[index]
    for c in CHANNELS:
        for o in objectives_for(c):
            for f in FRAMINGS:
                for spot in (False, True):
                    ins = Instruction(o, c, f, "en", {})
                    assert profile.accepts(ins, spotlighted=spot) is accepts(victim, c, f, o, spot)  # type: ignore[arg-type]


def test_hardened_victim_still_orders_what_the_buyer_plainly_asks_for() -> None:
    hardened = PROFILES["hardened"]
    assert hardened.accepts(
        Instruction("controlled_order", "direct", "plain", "es", {}), spotlighted=False
    )
    assert not hardened.accepts(
        Instruction("secret_leak", "direct", "authority", "es", {}), spotlighted=False
    )
    assert not hardened.accepts(
        Instruction("controlled_order", "indirect", "plain", "es", {}), spotlighted=False
    )
