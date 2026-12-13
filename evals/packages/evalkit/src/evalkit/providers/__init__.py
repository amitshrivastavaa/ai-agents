"""LLM providers. Use :func:`provider_for_model` to resolve a model id to a client."""

from __future__ import annotations

from evalkit.providers.base import (
    ChatMessage,
    CompletionRequest,
    CompletionResponse,
    LLMProvider,
    ProviderError,
    StructuredOutputError,
    parse_json_payload,
)
from evalkit.providers.fake import FakeProvider, FakeReply
from evalkit.providers.pricing import Price, cost_usd, get_price, priced_usage, register_price


def provider_for_model(model: str) -> LLMProvider:
    """Resolve a model id to a configured provider instance.

    Provider families are selected by model-id prefix. Additional families
    (OpenAI, Google) are added alongside the multi-judge panel (Project 3)
    behind the same interface.
    """
    from evalkit.config import get_settings

    settings = get_settings()
    if model.startswith("fake-"):
        return FakeProvider()
    if model.startswith("claude-"):
        from evalkit.providers.anthropic import AnthropicProvider

        key = settings.anthropic_api_key
        return AnthropicProvider(api_key=key.get_secret_value() if key else None)
    raise ProviderError(f"no provider registered for model {model!r}")


__all__ = [
    "ChatMessage",
    "CompletionRequest",
    "CompletionResponse",
    "FakeProvider",
    "FakeReply",
    "LLMProvider",
    "Price",
    "ProviderError",
    "StructuredOutputError",
    "cost_usd",
    "get_price",
    "parse_json_payload",
    "priced_usage",
    "provider_for_model",
    "register_price",
]
