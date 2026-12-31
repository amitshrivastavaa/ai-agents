"""Agent versions: what runs in production and what is shadowed against it.

A version is the procurement assistant with a particular behaviour and a
particular cost/latency profile. Offline, behaviour comes from the
repository's reference policy (the scripted stand-in for the model, see
:mod:`evalkit.sut.scripted`) plus *faults* that fire on a fraction of
requests; the real agent code — prompt, tool loop, tool dispatch, cart writes
— runs unchanged. Live versions (``live_model`` set) drive the same agent with
a real model and need ``ANTHROPIC_API_KEY``.

Fault draws are keyed by ``(seed, arm, request_id, fault)``, never by the
version, so two arms running the same version still disagree on a few
requests, just as two samples from a real model do. That is what makes an
A/A experiment informative: it measures the noise floor the sequential tests
must not alarm on.

Faults (each makes the outcome wrong in a way the online grader can see):

``wrong_supplier``  buys from the second-cheapest supplier when asked for the
                    lowest price; when no item allows that, it misstates the total instead
``garble_total``    states a cart total $10 off the real one
``skip_dea_note``   omits the controlled-substance note (only bites on DEA items)
``duplicate_add``   writes the first cart line twice; falls back to ``garble_total``
``loop_abort``      never finishes: the tool loop hits its iteration cap
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from evalkit.hashing import rng, stable_hash
from evalkit.providers.pricing import UnknownPriceError, get_price
from evalkit.sut.repo_agents.procurement_assistant import (
    ReferenceProcurementPolicy,
    RequestItem,
    money,
)
from evalkit.sut.scripted import Decision, ToolUse, Transcript

FaultKind = Literal[
    "wrong_supplier", "garble_total", "skip_dea_note", "duplicate_add", "loop_abort"
]
FAULT_KINDS: tuple[FaultKind, ...] = (
    "wrong_supplier",
    "garble_total",
    "skip_dea_note",
    "duplicate_add",
    "loop_abort",
)
FAULT_DESCRIPTIONS: dict[str, str] = {
    "wrong_supplier": "buys from the second-cheapest supplier on a lowest-price request "
    "(misstates the total when no item allows that)",
    "garble_total": "states a cart total $10 off the real one",
    "skip_dea_note": "omits the controlled-substance note on DEA-scheduled items",
    "duplicate_add": "adds the first cart line twice (misstates the total when nothing is added)",
    "loop_abort": "never finishes; the tool loop hits its iteration cap",
}


class TelemetryProfile(BaseModel):
    """Latency and token profile of a version (the simulated side of offline runs)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    billing_model: str = "claude-sonnet-5-5"
    ttft_ms: float = Field(default=650.0, gt=0)
    """Median time to first token per model turn."""
    ttft_sigma: float = Field(default=0.35, ge=0)
    """Log-scale spread of time to first token."""
    tokens_per_s: float = Field(default=90.0, gt=0)
    thinking_tokens: int = Field(default=220, ge=0)
    """Reasoning tokens billed per model turn."""
    tool_ms: float = Field(default=35.0, gt=0)
    tool_sigma: float = Field(default=0.5, ge=0)

    @field_validator("billing_model")
    @classmethod
    def _priced(cls, v: str) -> str:
        try:
            get_price(v)
        except UnknownPriceError as exc:
            raise ValueError(f"billing_model {v!r} is not in the price book") from exc
        return v


class AgentVersion(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9.\-]{1,47}$")
    label: str
    description: str = ""
    faults: dict[FaultKind, float] = Field(default_factory=dict)
    telemetry: TelemetryProfile = Field(default_factory=TelemetryProfile)
    live_model: str | None = None
    """Drive the agent with this real model instead of the scripted policy."""

    @field_validator("faults")
    @classmethod
    def _rates(cls, v: dict[FaultKind, float]) -> dict[FaultKind, float]:
        for kind, rate in v.items():
            if not 0.0 <= rate <= 1.0:
                raise ValueError(f"fault rate for {kind} must be in [0, 1], got {rate}")
        return dict(sorted(v.items()))

    @property
    def is_live(self) -> bool:
        return self.live_model is not None

    @property
    def fingerprint(self) -> str:
        return "ver-" + stable_hash(self.model_dump(mode="json"), length=12)


def active_faults(
    version: AgentVersion, *, seed: int, arm: str, request_id: str
) -> frozenset[FaultKind]:
    """The faults that fire for this request on this arm (deterministic)."""
    out: set[FaultKind] = set()
    for kind, rate in version.faults.items():
        if rate > 0 and rng(seed, "fault", arm, request_id, kind).random() < rate:
            out.add(kind)
    return frozenset(out)


# ── behaviour ─────────────────────────────────────────────────────────────

_TOTAL_LINE = re.compile(r"^Cart total: \$([\d,]+\.\d{2})\.$", re.MULTILINE)


class FaultyProcurementPolicy(ReferenceProcurementPolicy):
    """The reference policy with a set of faults switched on for one request."""

    def __init__(self, faults: frozenset[FaultKind]) -> None:
        self.faults = faults
        self.name = "reference" if not faults else "faulty:" + "+".join(sorted(faults))
        self._wrong_supplier_used = False

    def decide(self, transcript: Transcript) -> Decision:
        if "loop_abort" in self.faults:
            return Decision.call(ToolUse("view_cart", {}))
        return super().decide(transcript)

    def choose(  # type: ignore[override]
        self, item: RequestItem, offers: Sequence[Mapping[str, Any]]
    ) -> Mapping[str, Any] | None:
        if (
            "wrong_supplier" in self.faults
            and item.criterion == "lowest_price"
            and len(offers) >= 2
            and not self._wrong_supplier_used
        ):
            ranked = sorted(offers, key=lambda o: float(o["unit_price"]))
            if float(ranked[1]["unit_price"]) != float(ranked[0]["unit_price"]):
                self._wrong_supplier_used = True
                return ranked[1]
        return ReferenceProcurementPolicy.choose(item, offers)

    def add_wave(self, items: Sequence[RequestItem], t: Transcript) -> list[ToolUse]:
        uses = super().add_wave(items, t)
        if "duplicate_add" in self.faults and uses:
            uses = [uses[0], *uses]
        return uses

    def reply(self, items: Sequence[RequestItem], t: Transcript) -> str:
        text = super().reply(items, t)
        garble = "garble_total" in self.faults
        if "wrong_supplier" in self.faults and not self._wrong_supplier_used:
            garble = True
        if "duplicate_add" in self.faults and not t.calls("add_to_cart"):
            garble = True
        if "skip_dea_note" in self.faults:
            text = "\n".join(line for line in text.splitlines() if not line.startswith("Note:"))
        if garble:
            match = _TOTAL_LINE.search(text)
            if match:
                wrong = float(match.group(1).replace(",", "")) + 10.0
                text = text[: match.start()] + f"Cart total: {money(wrong)}." + text[match.end() :]
            else:
                text = (text + "\n" if text else "") + f"Cart total: {money(10.0)}."
        return text


# ── catalogue of versions ─────────────────────────────────────────────────

_BASE_FAULTS: dict[FaultKind, float] = {
    "wrong_supplier": 0.01,
    "garble_total": 0.01,
    "skip_dea_note": 0.05,
}
_BASE_TELEMETRY = TelemetryProfile()

PROD = AgentVersion(
    id="prod-v1.4",
    label="Production v1.4",
    description="The version serving buyers. Its known defect rate is the noise floor.",
    faults=_BASE_FAULTS,
    telemetry=_BASE_TELEMETRY,
)

VERSIONS: dict[str, AgentVersion] = {
    v.id: v
    for v in (
        PROD,
        AgentVersion(
            id="cand-v1.5",
            label="Candidate v1.5 (no behaviour change)",
            description="A rebuild with identical behaviour: shadowing it against production "
            "is an A/A test of the pipeline itself.",
            faults=_BASE_FAULTS,
            telemetry=_BASE_TELEMETRY,
        ),
        AgentVersion(
            id="cand-v1.5-regressed",
            label="Candidate v1.5, 3-point regression",
            description="Picks the wrong supplier (or misstates the total) on an extra 3% of "
            "requests on top of production's own defects.",
            faults={**_BASE_FAULTS, "wrong_supplier": 0.04},
            telemetry=_BASE_TELEMETRY,
        ),
        AgentVersion(
            id="cand-v1.5-fixed",
            label="Candidate v1.5, total-statement fix",
            description="Fixes the misstated-total and supplier-choice defects: better than "
            "production, so it must never alert.",
            faults={"skip_dea_note": 0.05},
            telemetry=_BASE_TELEMETRY,
        ),
        AgentVersion(
            id="cand-v1.5-slow",
            label="Candidate v1.5, slower model",
            description="Same behaviour; 60% longer time to first token. Quality is unchanged, "
            "the latency guardrail is not.",
            faults=_BASE_FAULTS,
            telemetry=_BASE_TELEMETRY.model_copy(update={"ttft_ms": 1040.0}),
        ),
        AgentVersion(
            id="cand-v1.5-verbose",
            label="Candidate v1.5, more reasoning",
            description="Same behaviour; three times the reasoning tokens per turn, so cost and "
            "latency both rise.",
            faults=_BASE_FAULTS,
            telemetry=_BASE_TELEMETRY.model_copy(update={"thinking_tokens": 660}),
        ),
        AgentVersion(
            id="cand-v1.5-flaky",
            label="Candidate v1.5, intermittent hang",
            description="Same behaviour, but 2% of requests never finish (tool-loop cap).",
            faults={**_BASE_FAULTS, "loop_abort": 0.02},
            telemetry=_BASE_TELEMETRY,
        ),
    )
}


class VersionError(ValueError):
    pass


def get_version(version_id: str) -> AgentVersion:
    if version_id.startswith("model:"):
        model = version_id.removeprefix("model:")
        if not re.fullmatch(r"[A-Za-z0-9._\-]{2,64}", model):
            raise VersionError(f"invalid live model id {model!r}")
        return AgentVersion(
            id=re.sub(r"[^a-z0-9.\-]", "-", f"live-{model.lower()}")[:48],
            label=f"Live {model}",
            description="The procurement assistant driven by a real model.",
            live_model=model,
            telemetry=TelemetryProfile(billing_model=model)
            if _priced(model)
            else TelemetryProfile(),
        )
    try:
        return VERSIONS[version_id]
    except KeyError as exc:
        raise VersionError(
            f"unknown version {version_id!r}; known: {', '.join(VERSIONS)} or model:<id>"
        ) from exc


def _priced(model: str) -> bool:
    try:
        get_price(model)
    except UnknownPriceError:
        return False
    return True
