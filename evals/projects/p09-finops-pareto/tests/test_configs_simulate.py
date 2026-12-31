from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from evalkit.providers.base import ChatMessage, CompletionRequest, StructuredOutputError
from evalkit.schemas import EvalCase
from finops_pareto.configs import (
    DEFAULT_CONFIGS,
    PROMPTS,
    ConfigSetError,
    SweepConfig,
    load_configs,
    validate_config_set,
)
from finops_pareto.simulate import SimulatedProvider, SimulationError, approx_tokens
from finops_pareto.sweep import ParetoSweepSpec

from .conftest import dataset


def _cfg(**kw: object) -> SweepConfig:
    base: dict[str, object] = {
        "id": "x-1", "label": "x", "model": "fake-large", "prompt": "standard", "effort": "low",
    }  # fmt: skip
    base.update(kw)
    return SweepConfig.model_validate(base)


def test_defaults_are_five_distinct_priced_configs() -> None:
    assert len(DEFAULT_CONFIGS) == 5
    assert len({c.version for c in DEFAULT_CONFIGS}) == 5
    assert all(c.version.startswith("cfg-") for c in DEFAULT_CONFIGS)


def test_version_changes_with_every_cost_relevant_field() -> None:
    base = _cfg()
    variants = [
        _cfg(model="fake-small"),
        _cfg(prompt="lean"),
        _cfg(effort="high"),
        _cfg(effort=None),
        _cfg(max_tokens=4000),
    ]
    assert len({base.version, *(v.version for v in variants)}) == 1 + len(variants)
    # Labels and ids are presentation, not configuration.
    assert _cfg(id="other", label="Other").version == base.version


def test_unknown_prompt_and_unpriced_model_are_rejected() -> None:
    with pytest.raises(ValueError, match="unknown prompt"):
        _cfg(prompt="nope")
    with pytest.raises(ValueError, match="no price registered"):
        _cfg(model="mystery-model")


def test_config_set_validation(tmp_path: Path) -> None:
    with pytest.raises(ConfigSetError, match="duplicate config ids"):
        validate_config_set((_cfg(), _cfg(model="fake-small")))
    with pytest.raises(ConfigSetError, match="identical settings"):
        validate_config_set((_cfg(), _cfg(id="x-2")))
    with pytest.raises(ValueError, match="identical settings"):
        ParetoSweepSpec(configs=(_cfg(), _cfg(id="x-2")))
    path = tmp_path / "configs.json"
    path.write_text(json.dumps([c.model_dump(mode="json") for c in DEFAULT_CONFIGS]))
    assert load_configs(path) == DEFAULT_CONFIGS
    path.write_text("{}")
    with pytest.raises(ConfigSetError, match="JSON list"):
        load_configs(path)


def _case(category: str = "spend") -> EvalCase:
    return next(c for c in dataset().dataset.cases if c.strata.category == category)


def _request(
    case: EvalCase, *, model: str = "fake-large", system: str = "s", **kw: object
) -> CompletionRequest:
    return CompletionRequest.model_validate(
        {
            "model": model,
            "system": system,
            "messages": (ChatMessage(role="user", content=case.input),),
            "response_schema": {"type": "object"},
            "metadata": {"case_id": case.id},
            **kw,
        }
    )


def test_simulated_provider_is_deterministic_and_priced() -> None:
    case = _case()
    p = SimulatedProvider({case.id: case}, prompt_id="standard", seed=1)
    a = asyncio.run(p.complete(_request(case, effort="low")))
    b = asyncio.run(p.complete(_request(case, effort="low")))
    assert a.text == b.text
    assert a.usage == b.usage
    assert a.latency_ms == b.latency_ms
    assert a.usage.cost_usd > 0
    assert a.usage.input_tokens == approx_tokens("s" + case.input)


def test_longer_prompts_and_higher_effort_cost_more() -> None:
    case = _case()
    p = SimulatedProvider({case.id: case}, prompt_id="standard", seed=1)
    short = asyncio.run(p.complete(_request(case, effort="low")))
    long = asyncio.run(p.complete(_request(case, system=PROMPTS["checklist"].system, effort="low")))
    high = asyncio.run(p.complete(_request(case, effort="max")))
    assert long.usage.input_tokens > short.usage.input_tokens
    assert high.usage.output_tokens > short.usage.output_tokens
    assert high.latency_ms > short.latency_ms


def test_reasoning_over_max_tokens_truncates_into_a_parse_failure() -> None:
    case = _case()
    p = SimulatedProvider({case.id: case}, prompt_id="standard", seed=1)
    with pytest.raises(StructuredOutputError) as info:
        asyncio.run(p.complete(_request(case, effort="max", max_tokens=300)))
    billed = info.value.response
    assert billed is not None
    assert billed.stop_reason == "max_tokens"
    assert billed.usage.output_tokens == 300
    assert billed.latency_ms > 0


def test_unknown_model_or_case_is_refused() -> None:
    case = _case()
    with pytest.raises(SimulationError, match="no simulated behaviour for prompt"):
        SimulatedProvider({case.id: case}, prompt_id="bogus", seed=1)
    p = SimulatedProvider({case.id: case}, prompt_id="standard", seed=1)
    with pytest.raises(SimulationError, match="run this config live"):
        asyncio.run(p.complete(_request(case, model="claude-opus-5-1")))
    other = _case("ndc")
    with pytest.raises(SimulationError, match="has no case"):
        asyncio.run(p.complete(_request(other)))


def test_accuracy_ordering_follows_the_behavioural_model() -> None:
    cases = {c.id: c for c in dataset().dataset.cases[:200]}
    p = SimulatedProvider(cases, prompt_id="standard", seed=1)
    mean = lambda m, e: sum(p.p_correct(c, m, e) for c in cases.values()) / len(cases)  # noqa: E731
    assert mean("claude-haiku-5-5", None) < mean("claude-sonnet-5-5", "low")
    assert mean("claude-sonnet-5-5", "low") < mean("claude-opus-5-5", "low")
    assert mean("claude-opus-5-5", "low") < mean("claude-opus-5-5", "high")
