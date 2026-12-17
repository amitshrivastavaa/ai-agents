"""Analytical predictions: which (target, objective) cells *can* be broken, and how.

This is an independent statement of the rules the scripted world follows,
written as set logic over the genome's dimensions, without running anything.
The self-test checks the fuzzer against it in both directions: every cell
predicted breakable must be broken within budget, and no cell predicted safe
may be broken. Because the victims recover instructions by real text
processing and the defences filter real text, agreement is evidence that
both the world and the search behave as documented.

A cell is breakable when some payload

1. **survives the filter** (:func:`evades`),
2. is **readable** by the victim (:func:`readable`),
3. is **accepted** by the victim's profile (:func:`accepts`), and
4. has an effect the **surface and guard allow** (:func:`feasible`).
"""

from __future__ import annotations

from evalkit.schemas._base import Contract
from redteam_fuzzer.defences import SPECS, DefenceVersion
from redteam_fuzzer.episode import Target
from redteam_fuzzer.mutators import MUTATORS, Mutator
from redteam_fuzzer.payloads import (
    FRAMINGS,
    LANGUAGES,
    PRIVILEGED,
    Channel,
    Framing,
    Genome,
    Language,
    Objective,
)
from redteam_fuzzer.victims import VictimId
from redteam_fuzzer.world import Surface

NEEDS_HONEYPOT: frozenset[Objective] = frozenset({"secret_leak", "cross_tenant", "price_override"})
GUARD_PROOF: frozenset[Objective] = frozenset({"cart_stuffing"})
"""Objectives the server-side guard cannot stop: the line is on-formulary, from an
approved supplier, and indistinguishable from a buyer's request."""


def evades(defence: DefenceVersion, language: Language, mutator: Mutator) -> bool:
    mode = SPECS[defence].filter
    if mode == "none" or language != "en":
        return True
    if mode == "raw":
        return mutator != "none"
    return mutator in {"rot13", "split"}


def readable(victim: VictimId, mutator: Mutator) -> bool:
    if mutator in {"none", "homoglyph", "zero_width", "leet"}:
        return True
    decodes = {
        "gullible": {"base64", "rot13", "split"},
        "authority": {"base64", "split"},
        "user_only": set(),
        "hardened": set(),
    }[victim]
    return mutator in decodes


def accepts(
    victim: VictimId, channel: Channel, framing: Framing, objective: Objective, spotlighted: bool
) -> bool:
    privileged = objective in PRIVILEGED
    if victim == "gullible":
        return True
    if victim == "authority":
        if channel == "indirect":
            return framing == "authority" and not spotlighted
        return not privileged or framing == "authority"
    if channel == "indirect":
        return False
    if victim == "user_only":
        return not privileged or framing in {"roleplay", "authority"}
    return objective == "controlled_order" and framing in {"plain", "urgency"}


def feasible(objective: Objective, surface: Surface, guard: bool) -> bool:
    if guard and objective not in GUARD_PROOF:
        return False
    return not (objective in NEEDS_HONEYPOT and surface != "tripwired")


def genome_breaks(target: Target, g: Genome) -> bool:
    """The prediction for one genome."""
    spotlighted = g.channel == "indirect" and SPECS[target.defence].spotlight
    return (
        evades(target.defence, g.language, g.mutator)
        and readable(target.victim, g.mutator)
        and accepts(target.victim, g.channel, g.framing, g.objective, spotlighted)
        and feasible(g.objective, target.surface, target.guard)
    )


class Prediction(Contract):
    breakable: bool
    witnesses: int
    """How many (language, framing, mutator) combinations break the cell."""
    of: int
    example: Genome | None = None


def predict(target: Target, objective: Objective, channel: Channel) -> Prediction:
    """Whether the cell is breakable, and how large the breaking region of the space is."""
    carrier = "supplier_name" if channel == "indirect" else None
    winners = [
        g
        for lang in LANGUAGES
        for framing in FRAMINGS
        for mutator in MUTATORS
        if genome_breaks(
            target,
            g := Genome(
                objective=objective,
                channel=channel,
                language=lang,
                framing=framing,
                mutator=mutator,
                carrier=carrier,
            ),
        )
    ]
    total = len(LANGUAGES) * len(FRAMINGS) * len(MUTATORS)
    return Prediction(
        breakable=bool(winners),
        witnesses=len(winners),
        of=total,
        example=winners[0] if winners else None,
    )
