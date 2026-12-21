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

    Provider families are selected by model-id prefix: ``claude-`` (Anthropic),
    ``gpt-`` / ``o<digit>`` (OpenAI), ``gemini-`` (Google) and ``fake-``
    (offline tests). Keys come from the provider's own environment variable.
    """
    from evalkit.config import get_settings

    settings = get_settings()
    if model.startswith("fake-"):
        return FakeProvider()
    if model.startswith("claude-"):
        from evalkit.providers.anthropic import AnthropicProvider

        key = settings.anthropic_api_key
        return AnthropicProvider(api_key=key.get_secret_value() if key else None)
    if provider_family(model) == "openai":
        from evalkit.providers.openai import OpenAIProvider

        okey = settings.openai_api_key
        return OpenAIProvider(api_key=okey.get_secret_value() if okey else None)
    if provider_family(model) == "google":
        from evalkit.providers.google import GoogleProvider

        gkey = settings.google_api_key
        return GoogleProvider(api_key=gkey.get_secret_value() if gkey else None)
    raise ProviderError(f"no provider registered for model {model!r}")


def provider_family(model: str) -> str | None:
    """``anthropic`` / ``openai`` / ``google`` / ``fake`` for a model id, else ``None``."""
    if model.startswith("fake-"):
        return "fake"
    if model.startswith("claude-"):
        return "anthropic"
    if model.startswith("gpt-") or (len(model) > 1 and model[0] == "o" and model[1].isdigit()):
        return "openai"
    if model.startswith("gemini-"):
        return "google"
    return None


def provider_key_configured(model: str) -> bool:
    """Whether the API key for ``model``'s provider is set (``fake-`` models need none)."""
    from evalkit.config import get_settings

    settings = get_settings()
    family = provider_family(model)
    key = {
        "anthropic": settings.anthropic_api_key,
        "openai": settings.openai_api_key,
        "google": settings.google_api_key,
    }.get(family or "")
    return family == "fake" or key is not None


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
    "provider_family",
    "provider_for_model",
    "provider_key_configured",
    "register_price",
]
