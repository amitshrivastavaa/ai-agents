"""Anthropic (Claude) provider, via the official ``anthropic`` SDK.

* Thinking is left at the model default (adaptive on current models); depth
  is controlled with ``output_config.effort``.
* Structured output uses ``output_config.format`` (JSON Schema), so judge and
  grader responses are schema-valid by construction.
* Server-side refusal fallbacks are enabled by default for models that
  support them, so a safety decline on one model is retried on a fallback
  model inside the same call. ``refused`` on the response is only true when
  the whole chain declined. Red-team runs (Project 7) disable this so a
  refusal is recorded as a defence, not papered over.
"""

from __future__ import annotations

from typing import Any

from evalkit.providers.base import (
    CompletionRequest,
    CompletionResponse,
    LLMProvider,
    ProviderError,
)
from evalkit.providers.pricing import UnknownPriceError, priced_usage
from evalkit.schemas.trajectory import TokenUsage

_FALLBACK_BETA = "server-side-fallback-2026-07-01"
_FALLBACK_MODELS = frozenset(
    {
        "claude-fable-5-2",
        "claude-fable-5-1",
        "claude-opus-5-5",
        "claude-opus-5",
        "claude-sonnet-5-5",
    }
)


class AnthropicProvider(LLMProvider):
    name = "anthropic"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        max_retries: int = 2,
        timeout_s: float = 600.0,
        refusal_fallback: bool = True,
    ) -> None:
        try:
            import anthropic
        except ImportError as exc:  # pragma: no cover - exercised only without the extra
            raise ProviderError("install evalkit[anthropic] to use AnthropicProvider") from exc
        self._sdk = anthropic
        self._client = anthropic.AsyncAnthropic(
            api_key=api_key, max_retries=max_retries, timeout=timeout_s
        )
        self._refusal_fallback = refusal_fallback

    async def _complete(self, request: CompletionRequest) -> CompletionResponse:
        kwargs: dict[str, Any] = {
            "model": request.model,
            "max_tokens": request.max_tokens,
            "messages": [m.model_dump() for m in request.messages],
        }
        if request.system:
            kwargs["system"] = [
                {"type": "text", "text": request.system, "cache_control": {"type": "ephemeral"}}
            ]
        output_config: dict[str, Any] = {}
        if request.effort:
            output_config["effort"] = request.effort
        if request.response_schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": request.response_schema}
        if output_config:
            kwargs["output_config"] = output_config

        use_fallback = self._refusal_fallback and request.model in _FALLBACK_MODELS
        sdk = self._sdk
        try:
            if use_fallback:
                msg = await self._client.beta.messages.create(
                    betas=[_FALLBACK_BETA], fallbacks="default", **kwargs
                )
            else:
                msg = await self._client.messages.create(**kwargs)
        except sdk.RateLimitError as exc:
            raise ProviderError(str(exc), retryable=True, status=429) from exc
        except sdk.APIStatusError as exc:
            raise ProviderError(
                str(exc), retryable=exc.status_code >= 500, status=exc.status_code
            ) from exc
        except sdk.APIConnectionError as exc:
            raise ProviderError(str(exc), retryable=True) from exc

        text = "".join(b.text for b in msg.content if getattr(b, "type", None) == "text")
        u = msg.usage
        served_model = getattr(msg, "model", request.model) or request.model
        counts = {
            "input_tokens": u.input_tokens or 0,
            "output_tokens": u.output_tokens or 0,
            "cache_read_tokens": getattr(u, "cache_read_input_tokens", 0) or 0,
            "cache_write_tokens": getattr(u, "cache_creation_input_tokens", 0) or 0,
        }
        try:
            usage = priced_usage(served_model, **counts)
        except UnknownPriceError:
            usage = TokenUsage(**counts)
        return CompletionResponse(
            model=served_model,
            text=text,
            stop_reason=msg.stop_reason,
            refused=msg.stop_reason == "refusal",
            usage=usage,
            provider_request_id=getattr(msg, "_request_id", None),
        )

    async def aclose(self) -> None:
        await self._client.close()
