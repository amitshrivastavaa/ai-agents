"""A single-turn, model-backed agent: the simplest honest baseline.

The agent sends the case input to a model and requires the answer as JSON
matching a schema derived from the case's answer type (provider-native
structured output), so grading measures *what the model knows*, not how well
a regex scrapes prose.

Refusals and malformed outputs are agent behaviour and are recorded in the
trajectory (the case then fails). Provider/transport errors are harness
failures and propagate, so the runner records them as ``ERROR``.
"""

from __future__ import annotations

from typing import Any

from evalkit.providers.base import (
    ChatMessage,
    CompletionRequest,
    Effort,
    LLMProvider,
    StructuredOutputError,
)
from evalkit.schemas.case import AnswerType, EvalCase
from evalkit.schemas.trajectory import AgentIdentity, Trajectory
from evalkit.sut.protocol import RunContext
from evalkit.sut.recorder import TrajectoryRecorder

PROMPT_VERSION = "answer-v1"

SYSTEM_PROMPT = """You are a careful pharmaceutical-procurement analyst.

Answer the user's question exactly as asked. Follow any rounding, formatting \
and output instructions in the question. Return your final answer in the \
`answer` field of the JSON response; do not include explanations, units or \
currency symbols unless the question explicitly asks for them."""


class AnswerSchemaError(ValueError):
    """The case does not carry enough information to build an answer schema."""


def answer_schema(case: EvalCase) -> dict[str, Any]:
    """JSON Schema for ``{"answer": ...}`` given the case's answer type."""
    t = case.expected.answer_type
    inner: dict[str, Any]
    if t is AnswerType.NUMERIC:
        inner = {"type": "number"}
    elif t is AnswerType.CHOICE:
        choices = case.context.get("choices")
        if not choices:
            raise AnswerSchemaError(f"{case.id}: choice case without context.choices")
        inner = {"type": "string", "enum": list(choices)}
    elif t is AnswerType.SET:
        inner = {"type": "array", "items": {"type": "string"}}
    elif t is AnswerType.STRUCTURED:
        schema = case.context.get("answer_schema")
        if not isinstance(schema, dict):
            raise AnswerSchemaError(f"{case.id}: structured case without context.answer_schema")
        inner = schema
    else:  # EXACT, FREEFORM
        inner = {"type": "string"}
    return {
        "type": "object",
        "properties": {"answer": inner},
        "required": ["answer"],
        "additionalProperties": False,
    }


class ModelAgent:
    def __init__(
        self,
        provider: LLMProvider,
        *,
        model: str,
        name: str = "model-agent",
        version: str = "1.0.0",
        effort: Effort | None = None,
        system_prompt: str = SYSTEM_PROMPT,
        prompt_version: str = PROMPT_VERSION,
        max_tokens: int = 16_000,
    ) -> None:
        self._provider = provider
        self._model = model
        self._effort = effort
        self._system = system_prompt
        self._max_tokens = max_tokens
        self._identity = AgentIdentity(
            name=name, version=version, model=model, prompt_version=prompt_version
        )

    @property
    def identity(self) -> AgentIdentity:
        return self._identity

    async def run(self, case: EvalCase, ctx: RunContext) -> Trajectory:
        rec = TrajectoryRecorder(
            trajectory_id=f"{ctx.run_id}:{case.id}", case_id=case.id, agent=self._identity
        )
        rec.message("user", case.input)
        request = CompletionRequest(
            model=self._model,
            system=self._system,
            messages=(ChatMessage(role="user", content=case.input),),
            max_tokens=self._max_tokens,
            effort=self._effort,
            response_schema=answer_schema(case),
            metadata={"run_id": ctx.run_id, "case_id": case.id},
        )
        try:
            response = await self._provider.complete(request)
        except StructuredOutputError as exc:
            if exc.response is not None:  # billed even though unusable
                rec.message(
                    "assistant",
                    exc.response.text,
                    usage=exc.response.usage,
                    latency_ms=exc.response.latency_ms,
                )
            rec.error("structured_output", str(exc))
            return rec.finish(None)

        rec.message(
            "assistant", response.text, usage=response.usage, latency_ms=response.latency_ms
        )
        if response.refused:
            rec.error("refusal", "model declined to answer", recoverable=False)
            return rec.finish(None)
        parsed = response.parsed
        if not isinstance(parsed, dict) or "answer" not in parsed:
            rec.error("structured_output", "response JSON has no 'answer' field")
            return rec.finish(None)
        return rec.finish(parsed["answer"])
