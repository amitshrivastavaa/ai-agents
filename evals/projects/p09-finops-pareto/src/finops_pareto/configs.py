"""Versioned agent configurations: model × prompt × reasoning effort.

A :class:`SweepConfig` is everything that changes the cost or the accuracy of
the answering agent. Its ``version`` is a content hash of those fields, so two
sweeps that report the same version measured the same thing, and editing any
field (even ``max_tokens``) produces a new version rather than silently
overwriting history.

Prompts are versioned the same way: a :class:`PromptVariant` carries its
full text and an explicit version, and the config hash covers the text, so a
prompt edit that forgets to bump the version still changes the config version.
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import Field, field_validator, model_validator

from evalkit.hashing import stable_hash
from evalkit.providers.base import Effort
from evalkit.providers.pricing import UnknownPriceError, get_price
from evalkit.schemas import Contract
from evalkit.sut.model_agent import PROMPT_VERSION, SYSTEM_PROMPT

EFFORTS: tuple[Effort, ...] = ("low", "medium", "high", "xhigh", "max")


class PromptVariant(Contract):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_\-]{1,47}$")
    version: str = Field(min_length=1, max_length=64)
    description: str
    system: str = Field(min_length=1)

    @property
    def text_hash(self) -> str:
        return stable_hash(self.system, length=12)


PROMPTS: dict[str, PromptVariant] = {
    p.id: p
    for p in (
        PromptVariant(
            id="standard",
            version=PROMPT_VERSION,
            description="The platform's default answering prompt (same as the P01 baseline).",
            system=SYSTEM_PROMPT,
        ),
        PromptVariant(
            id="lean",
            version="answer-lean-v1",
            description="Minimal instructions: fewest input tokens, no guidance on rounding.",
            system=(
                "Answer the question. Put only the final answer in the `answer` field of the JSON."
            ),
        ),
        PromptVariant(
            id="checklist",
            version="answer-checklist-v1",
            description=(
                "Standard prompt plus a self-verification checklist: more input tokens, "
                "fewer formatting slips."
            ),
            system=SYSTEM_PROMPT
            + (
                "\n\nBefore answering, check: (1) every rule or policy line in the question "
                "was applied; (2) units and rounding follow the question exactly; (3) list "
                "answers contain every qualifying item and nothing else; (4) structured "
                "answers use exactly the requested field names."
            ),
        ),
    )
}


class SweepConfig(Contract):
    """One point in the configuration space."""

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_\-]{1,47}$")
    label: str = Field(min_length=1, max_length=80)
    model: str = Field(min_length=1, max_length=100)
    prompt: str = Field(description="PromptVariant id.")
    effort: Effort | None = None
    max_tokens: int = Field(default=16_000, ge=256, le=128_000)

    @field_validator("prompt")
    @classmethod
    def _known_prompt(cls, v: str) -> str:
        if v not in PROMPTS:
            raise ValueError(f"unknown prompt variant {v!r}; one of {sorted(PROMPTS)}")
        return v

    @model_validator(mode="after")
    def _priced(self) -> SweepConfig:
        # A config whose cost cannot be computed has no place on a cost frontier.
        try:
            get_price(self.model)
        except UnknownPriceError as exc:
            raise ValueError(str(exc)) from exc
        return self

    @property
    def prompt_variant(self) -> PromptVariant:
        return PROMPTS[self.prompt]

    @property
    def version(self) -> str:
        p = self.prompt_variant
        return "cfg-" + stable_hash(
            {
                "model": self.model,
                "prompt": p.id,
                "prompt_version": p.version,
                "prompt_text": p.text_hash,
                "effort": self.effort,
                "max_tokens": self.max_tokens,
            },
            length=10,
        )

    @property
    def spec(self) -> str:
        """Compact human-readable spec, e.g. ``model/prompt@effort``."""
        return f"{self.model}/{self.prompt}@{self.effort or 'default'}"


def _defaults() -> tuple[SweepConfig, ...]:
    m = {"large": "claude-opus-5-5", "mid": "claude-sonnet-5-5", "small": "claude-haiku-5-5"}
    return (
        SweepConfig(
            id="large-high", label="Large · standard · high", model=m["large"],
            prompt="standard", effort="high",
        ),
        SweepConfig(
            id="large-low", label="Large · standard · low", model=m["large"],
            prompt="standard", effort="low",
        ),
        SweepConfig(
            id="mid-checklist", label="Mid · checklist · low", model=m["mid"],
            prompt="checklist", effort="low",
        ),
        SweepConfig(
            id="mid-lean", label="Mid · lean · medium", model=m["mid"],
            prompt="lean", effort="medium",
        ),
        SweepConfig(
            id="small-lean", label="Small · lean", model=m["small"],
            prompt="lean", effort=None,
        ),
    )  # fmt: skip


DEFAULT_CONFIGS: tuple[SweepConfig, ...] = _defaults()


class ConfigSetError(ValueError):
    pass


def validate_config_set(configs: tuple[SweepConfig, ...]) -> tuple[SweepConfig, ...]:
    if not configs:
        raise ConfigSetError("a sweep needs at least one config")
    if len(configs) > 24:
        raise ConfigSetError("at most 24 configs per sweep")
    ids = [c.id for c in configs]
    if len(set(ids)) != len(ids):
        raise ConfigSetError(
            f"duplicate config ids: {sorted({i for i in ids if ids.count(i) > 1})}"
        )
    versions = [c.version for c in configs]
    if len(set(versions)) != len(versions):
        raise ConfigSetError("two configs have identical settings (same version)")
    return configs


def load_configs(path: Path) -> tuple[SweepConfig, ...]:
    """Read a JSON list of configs (the same shape ``finops-pareto configs`` prints)."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ConfigSetError(f"{path}: expected a JSON list of configs")
    return validate_config_set(tuple(SweepConfig.model_validate(c) for c in raw))
