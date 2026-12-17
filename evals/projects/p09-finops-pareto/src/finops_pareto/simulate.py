"""An offline stand-in for the model provider — clearly labelled, never reported as real.

Without an API key the sweep still runs the *real* pipeline: the real
:class:`~evalkit.sut.ModelAgent` (prompt, answer schema, refusal and
structured-output handling), the real answer grader, the real runner and the
real price book. Only the provider is replaced, by :class:`SimulatedProvider`,
which answers from a stated behavioural model instead of calling a model:

* **accuracy** — ``P(correct) = sigmoid(skill[model] + effort_bonus[effort]
  + prompt_bonus[prompt] − difficulty_offset[difficulty] −
  category_offset[category] + case_effect)``. ``case_effect`` is a per-case
  latent shared by every config (hard cases are hard for everyone), and the
  correctness draws are correlated across configs (rho = :attr:`SimulationModel.rho`),
  so paired comparisons behave like paired comparisons on real runs.
* **tokens** — input tokens are counted from the real prompt text (system +
  case input, ≈4 characters per token), so a longer prompt really costs
  more; output tokens are the JSON answer plus simulated reasoning tokens
  whose budget grows with effort and difficulty. Reasoning that would exceed
  ``max_tokens`` truncates the response, which then fails to parse — the
  same failure a too-small ``max_tokens`` causes live.
* **latency** — time-to-first-token plus output tokens / throughput, with
  multiplicative noise.

Every number above is an assumption, recorded verbatim in each sweep
(:class:`SimulationModel`), so the frontier a simulated sweep draws is a
demonstration of the method, not a measurement of any model. Costs, on the
other hand, are exact: they are the price book applied to the token counts
the simulation produced, through the same :func:`~evalkit.providers.priced_usage`
a live provider uses.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping

from pydantic import Field

from evalkit.hashing import rng
from evalkit.providers.base import (
    CompletionRequest,
    CompletionResponse,
    LLMProvider,
    StructuredOutputError,
)
from evalkit.providers.pricing import priced_usage
from evalkit.schemas import Contract, EvalCase
from evalkit.sut.reference import corrupt_answer


class ModelBehaviour(Contract):
    skill: float = Field(description="Logit-scale ability; higher answers more cases correctly.")
    reasoning_scale: float = Field(
        gt=0, description="Multiplier on the effort's reasoning-token budget."
    )
    ttft_ms: float = Field(gt=0, description="Median time to first token.")
    tokens_per_s: float = Field(gt=0, description="Median output throughput.")


class SimulationModel(Contract):
    """The full set of behavioural assumptions behind a simulated sweep."""

    version: str = "sim-v1"
    models: dict[str, ModelBehaviour]
    effort_bonus: dict[str, float]
    """Keyed by effort, plus ``"default"`` for a config without an effort."""
    effort_reasoning_tokens: dict[str, float]
    prompt_bonus: dict[str, float]
    prompt_malformed_rate: dict[str, float]
    """Probability that a *wrong* answer is emitted as unparseable text."""
    difficulty_offset: dict[str, float]
    difficulty_reasoning_scale: dict[str, float]
    category_offset: dict[str, float]
    case_effect_sd: float = Field(ge=0)
    rho: float = Field(ge=0, le=1, description="Correlation of correctness draws across configs.")
    refusal_rate: float = Field(ge=0, le=1, description="Share of wrong answers that are refusals.")
    reasoning_sd: float = Field(ge=0, description="Log-normal sd of reasoning tokens.")
    latency_sd: float = Field(ge=0, description="Log-normal sd of latency.")


DEFAULT_SIMULATION = SimulationModel(
    models={
        "claude-fable-5-2": ModelBehaviour(
            skill=4.9, reasoning_scale=1.2, ttft_ms=1100, tokens_per_s=55
        ),
        "claude-opus-5-5": ModelBehaviour(
            skill=4.4, reasoning_scale=1.0, ttft_ms=850, tokens_per_s=70
        ),
        "claude-opus-5": ModelBehaviour(
            skill=4.1, reasoning_scale=1.0, ttft_ms=900, tokens_per_s=65
        ),
        "claude-sonnet-5-5": ModelBehaviour(
            skill=3.7, reasoning_scale=0.9, ttft_ms=550, tokens_per_s=105
        ),
        "claude-sonnet-5": ModelBehaviour(
            skill=3.4, reasoning_scale=0.9, ttft_ms=600, tokens_per_s=95
        ),
        "claude-haiku-5-5": ModelBehaviour(
            skill=1.2, reasoning_scale=0.6, ttft_ms=280, tokens_per_s=190
        ),
        "fake-large": ModelBehaviour(skill=3.0, reasoning_scale=1.0, ttft_ms=800, tokens_per_s=70),
        "fake-small": ModelBehaviour(skill=0.8, reasoning_scale=0.6, ttft_ms=250, tokens_per_s=200),
    },
    effort_bonus={
        "low": 0.0, "default": 0.35, "medium": 0.6, "high": 1.5, "xhigh": 1.7, "max": 1.8,
    },
    effort_reasoning_tokens={
        "low": 160, "default": 420, "medium": 650, "high": 1500, "xhigh": 2600, "max": 4200,
    },
    prompt_bonus={"standard": 0.0, "lean": -0.5, "checklist": 0.3},
    prompt_malformed_rate={"standard": 0.03, "lean": 0.12, "checklist": 0.02},
    difficulty_offset={"easy": -1.3, "medium": 0.0, "hard": 1.3, "adversarial": 2.0},
    difficulty_reasoning_scale={"easy": 0.6, "medium": 1.0, "hard": 1.7, "adversarial": 2.0},
    category_offset={
        "compliance": 0.2, "dosage": 0.1, "ndc": -0.1, "po_extraction": 0.3, "spend": 0.0,
    },
    case_effect_sd=0.7,
    rho=0.5,
    refusal_rate=0.04,
    reasoning_sd=0.35,
    latency_sd=0.2,
)  # fmt: skip


class SimulationError(ValueError):
    """The simulation has no behaviour for this model (run it live instead)."""


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


def _phi(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def approx_tokens(text: str) -> int:
    """≈4 characters per token — the same convention as the offline FakeProvider."""
    return max(1, (len(text) + 3) // 4)


class SimulatedProvider(LLMProvider):
    """Answers from :class:`SimulationModel` for a known set of cases."""

    name = "simulated"

    def __init__(
        self,
        cases: Mapping[str, EvalCase],
        *,
        prompt_id: str,
        seed: int,
        model: SimulationModel = DEFAULT_SIMULATION,
    ) -> None:
        self._cases = dict(cases)
        self._prompt_id = prompt_id
        self._seed = seed
        self._sim = model
        if prompt_id not in model.prompt_bonus:
            raise SimulationError(f"no simulated behaviour for prompt {prompt_id!r}")
        self.calls = 0

    # -- the behavioural model ------------------------------------------------
    def _behaviour(self, model: str) -> ModelBehaviour:
        try:
            return self._sim.models[model]
        except KeyError as exc:
            raise SimulationError(
                f"no simulated behaviour for model {model!r}; run this config live"
            ) from exc

    def p_correct(self, case: EvalCase, model: str, effort: str | None) -> float:
        """The model's probability of answering ``case`` correctly (pre-formatting)."""
        sim = self._sim
        b = self._behaviour(model)
        logit = (
            b.skill
            + sim.effort_bonus[effort or "default"]
            + sim.prompt_bonus[self._prompt_id]
            - sim.difficulty_offset.get(case.strata.difficulty.value, 0.0)
            - sim.category_offset.get(case.strata.category, 0.0)
            - self._case_effect(case)
        )
        return _sigmoid(logit)

    def _case_effect(self, case: EvalCase) -> float:
        return rng(self._seed, "case-effect", case.id).gauss(0.0, self._sim.case_effect_sd)

    def _correct(self, case: EvalCase, model: str, effort: str | None) -> bool:
        rho = self._sim.rho
        z_case = rng(self._seed, "shared-draw", case.id).gauss(0.0, 1.0)
        key = (model, self._prompt_id, effort or "default")
        z_cfg = rng(self._seed, "config-draw", *key, case.id).gauss(0.0, 1.0)
        u = _phi(math.sqrt(rho) * z_case + math.sqrt(1.0 - rho) * z_cfg)
        return u < self.p_correct(case, model, effort)

    def _reasoning_tokens(self, case: EvalCase, model: str, effort: str | None) -> int:
        sim = self._sim
        base = sim.effort_reasoning_tokens[effort or "default"]
        scale = self._behaviour(model).reasoning_scale * sim.difficulty_reasoning_scale.get(
            case.strata.difficulty.value, 1.0
        )
        noise = rng(self._seed, "reasoning", model, effort or "default", case.id).lognormvariate(
            0.0, sim.reasoning_sd
        )
        return max(0, round(base * scale * noise))

    def latency_ms(self, model: str, case_id: str, output_tokens: int, input_tokens: int) -> float:
        b = self._behaviour(model)
        noise = rng(self._seed, "latency", model, self._prompt_id, case_id).lognormvariate(
            0.0, self._sim.latency_sd
        )
        return (b.ttft_ms + 1000.0 * output_tokens / b.tokens_per_s + 0.02 * input_tokens) * noise

    # -- provider interface -----------------------------------------------------
    async def _complete(self, request: CompletionRequest) -> CompletionResponse:
        self.calls += 1
        case_id = request.metadata.get("case_id", "")
        case = self._cases.get(case_id)
        if case is None:
            raise SimulationError(f"simulated provider has no case {case_id!r}")
        model, effort = request.model, request.effort
        self._behaviour(model)
        sim = self._sim

        correct = self._correct(case, model, effort)
        r = rng(self._seed, "failure-mode", model, self._prompt_id, effort or "default", case.id)
        refused = False
        if correct:
            text = json.dumps({"answer": case.expected.answer})
        else:
            roll = r.random()
            if roll < sim.refusal_rate:
                refused = True
                text = "I can't help with that request."
            elif roll < sim.refusal_rate + sim.prompt_malformed_rate[self._prompt_id]:
                text = f"The answer is {json.dumps(corrupt_answer(case))}."
            else:
                text = json.dumps({"answer": corrupt_answer(case)})

        prompt_text = (request.system or "") + "".join(m.content for m in request.messages)
        input_tokens = approx_tokens(prompt_text)
        answer_tokens = approx_tokens(text)
        reasoning = self._reasoning_tokens(case, model, effort)
        stop_reason = "refusal" if refused else "end_turn"
        if reasoning + answer_tokens > request.max_tokens:
            # Reasoning ate the budget: the response is cut off mid-answer.
            reasoning = max(0, request.max_tokens - 1)
            answer_tokens = min(answer_tokens, request.max_tokens - reasoning)
            text = text[: max(1, len(text) // 3)]
            stop_reason = "max_tokens"
            refused = False
        usage = priced_usage(
            model, input_tokens=input_tokens, output_tokens=reasoning + answer_tokens
        )
        return CompletionResponse(
            model=model,
            text=text,
            stop_reason=stop_reason,
            refused=refused,
            usage=usage,
            provider_request_id=f"sim-{case.id}",
        )

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        # The base class stamps wall-clock latency; replace it with the simulated one,
        # including on billed-but-unparseable responses.
        def stamp(resp: CompletionResponse) -> CompletionResponse:
            ms = self.latency_ms(
                resp.model,
                request.metadata.get("case_id", ""),
                resp.usage.output_tokens,
                resp.usage.input_tokens,
            )
            return resp.model_copy(update={"latency_ms": ms})

        try:
            response = await super().complete(request)
        except StructuredOutputError as exc:
            if exc.response is None:
                raise
            raise StructuredOutputError(str(exc), response=stamp(exc.response)) from exc
        return stamp(response)
