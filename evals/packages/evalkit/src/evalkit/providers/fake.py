"""Deterministic, offline provider for tests, demos and CI.

Responses are produced by a *responder* — a function of the request — so
tests can script exact behaviour (including refusals and malformed JSON)
without network access. Token counts are a stable function of text length,
so cost-based logic (FinOps, budgets) is exercised realistically.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from evalkit.hashing import stable_hash
from evalkit.providers.base import CompletionRequest, CompletionResponse, LLMProvider
from evalkit.providers.pricing import UnknownPriceError, priced_usage
from evalkit.schemas.trajectory import TokenUsage

Responder = Callable[[CompletionRequest], "str | dict[str, Any] | FakeReply"]


class FakeReply:
    """Explicit scripted reply, for when a test needs refusals or stop reasons."""

    def __init__(self, text: str, *, refused: bool = False, stop_reason: str = "end_turn"):
        self.text = text
        self.refused = refused
        self.stop_reason = "refusal" if refused else stop_reason


def _approx_tokens(text: str) -> int:
    return max(1, (len(text) + 3) // 4)


def echo_responder(request: CompletionRequest) -> str:
    """Default: a stable pseudo-answer derived from the request hash."""
    return f"fake-response:{stable_hash(request.model_dump(mode='json'), length=12)}"


class FakeProvider(LLMProvider):
    name = "fake"

    def __init__(self, responder: Responder = echo_responder) -> None:
        self._responder = responder
        self.calls: list[CompletionRequest] = []

    async def _complete(self, request: CompletionRequest) -> CompletionResponse:
        self.calls.append(request)
        raw = self._responder(request)
        if isinstance(raw, FakeReply):
            reply = raw
        elif isinstance(raw, dict):
            reply = FakeReply(json.dumps(raw))
        else:
            reply = FakeReply(raw)
        prompt_text = (request.system or "") + "".join(m.content for m in request.messages)
        counts = {
            "input_tokens": _approx_tokens(prompt_text),
            "output_tokens": _approx_tokens(reply.text),
        }
        try:
            usage = priced_usage(request.model, **counts)
        except UnknownPriceError:
            usage = TokenUsage(**counts)
        return CompletionResponse(
            model=request.model,
            text=reply.text,
            stop_reason=reply.stop_reason,
            refused=reply.refused,
            usage=usage,
        )
