"""Provider-neutral LLM interface.

Every model call on the platform — agents under test, judges, red-team
attackers, rubric drafters — goes through :class:`LLMProvider`. That gives us
one place for cost accounting, latency measurement, structured-output
parsing and refusal handling, and lets tests swap in :class:`FakeProvider`
for fully offline, deterministic runs.
"""

from __future__ import annotations

import abc
import json
import time
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from evalkit.schemas.trajectory import TokenUsage

Role = Literal["user", "assistant"]
Effort = Literal["low", "medium", "high", "xhigh", "max"]


class ChatMessage(BaseModel):
    model_config = ConfigDict(frozen=True)

    role: Role
    content: str


class CompletionRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    model: str
    messages: tuple[ChatMessage, ...] = Field(min_length=1)
    system: str | None = None
    max_tokens: int = Field(default=16_000, gt=0)
    effort: Effort | None = None
    response_schema: dict[str, Any] | None = Field(
        default=None,
        description="JSON Schema the response must satisfy (provider-native structured output).",
    )
    metadata: dict[str, str] = Field(
        default_factory=dict, description="Tracing tags; never sent to the provider."
    )

    @classmethod
    def simple(cls, model: str, prompt: str, **kwargs: Any) -> CompletionRequest:
        return cls(model=model, messages=(ChatMessage(role="user", content=prompt),), **kwargs)


class CompletionResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    model: str
    """Model that actually served the request (may differ after a fallback)."""
    text: str
    parsed: dict[str, Any] | list[Any] | None = None
    stop_reason: str | None = None
    refused: bool = False
    usage: TokenUsage = Field(default_factory=TokenUsage)
    latency_ms: float = 0.0
    provider_request_id: str | None = None


class ProviderError(RuntimeError):
    """Base for provider failures that callers may want to handle."""

    def __init__(self, message: str, *, retryable: bool = False, status: int | None = None):
        super().__init__(message)
        self.retryable = retryable
        self.status = status


class StructuredOutputError(ProviderError):
    """The model returned text that does not parse as the requested JSON.

    ``response`` carries the raw completion when one was received: the call
    was still billed, so callers must account for its usage.
    """

    def __init__(self, message: str, *, response: CompletionResponse | None = None) -> None:
        super().__init__(message)
        self.response = response


class LLMProvider(abc.ABC):
    """Abstract async LLM client."""

    name: str

    @abc.abstractmethod
    async def _complete(self, request: CompletionRequest) -> CompletionResponse:
        """Provider-specific call. Must populate usage and text."""

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        start = time.perf_counter()
        response = await self._complete(request)
        latency = (time.perf_counter() - start) * 1000.0
        response = response.model_copy(update={"latency_ms": latency})
        parsed = response.parsed
        if request.response_schema is not None and parsed is None and not response.refused:
            try:
                parsed = parse_json_payload(response.text)
            except StructuredOutputError as exc:
                raise StructuredOutputError(str(exc), response=response) from exc
        return response.model_copy(update={"parsed": parsed})

    async def aclose(self) -> None:  # noqa: B027 - optional hook
        """Release network resources."""


def parse_json_payload(text: str) -> dict[str, Any] | list[Any]:
    """Parse a JSON object/array from model text, tolerating a fenced code block."""
    candidate = text.strip()
    if candidate.startswith("```"):
        candidate = candidate.split("\n", 1)[1] if "\n" in candidate else ""
        candidate = candidate.rsplit("```", 1)[0]
    try:
        value = json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise StructuredOutputError(f"response is not valid JSON: {exc}") from exc
    if not isinstance(value, dict | list):
        raise StructuredOutputError("response JSON must be an object or array")
    return value
