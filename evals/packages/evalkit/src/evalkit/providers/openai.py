"""OpenAI provider, via the official ``openai`` SDK and the Responses API.

* Structured output uses ``text.format`` with ``type: "json_schema"`` and
  ``strict: true``, so judge responses are schema-valid by construction.
  Strict mode needs every object in the schema to list all its properties as
  required and to set ``additionalProperties: false``; the judge schemas of
  the platform are written that way.
* A refusal comes back as a ``refusal`` content part; ``refused`` is set and
  the text carries the refusal message.
* ``CompletionRequest.effort`` is not forwarded: reasoning-effort values are
  model-specific on this API, and a wrong value is a 400. The model's default
  applies.
* Cached and cache-written input tokens are reported inside ``input_tokens``;
  they are split out so the price book can price them separately.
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


class OpenAIProvider(LLMProvider):
    name = "openai"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        max_retries: int = 2,
        timeout_s: float = 600.0,
        client: Any | None = None,
    ) -> None:
        try:
            import openai
        except ImportError as exc:  # pragma: no cover - exercised only without the extra
            raise ProviderError("install evalkit[openai] to use OpenAIProvider") from exc
        self._sdk = openai
        self._client = client or openai.AsyncOpenAI(
            api_key=api_key, max_retries=max_retries, timeout=timeout_s
        )

    async def _complete(self, request: CompletionRequest) -> CompletionResponse:
        kwargs: dict[str, Any] = {
            "model": request.model,
            "max_output_tokens": request.max_tokens,
            "input": [{"role": m.role, "content": m.content} for m in request.messages],
            "store": False,
        }
        if request.system:
            kwargs["instructions"] = request.system
        if request.response_schema is not None:
            kwargs["text"] = {
                "format": {
                    "type": "json_schema",
                    "name": "response",
                    "schema": request.response_schema,
                    "strict": True,
                }
            }
        sdk = self._sdk
        try:
            res = await self._client.responses.create(**kwargs)
        except sdk.RateLimitError as exc:
            raise ProviderError(str(exc), retryable=True, status=429) from exc
        except sdk.APIStatusError as exc:
            raise ProviderError(
                str(exc), retryable=exc.status_code >= 500, status=exc.status_code
            ) from exc
        except sdk.APIConnectionError as exc:
            raise ProviderError(str(exc), retryable=True) from exc

        refusal = ""
        for item in res.output or []:
            if getattr(item, "type", None) != "message":
                continue
            for part in item.content or []:
                if getattr(part, "type", None) == "refusal":
                    refusal += part.refusal or ""
        text = refusal or res.output_text
        stop_reason = res.status or "completed"
        if res.incomplete_details is not None and res.incomplete_details.reason:
            stop_reason = res.incomplete_details.reason
        served_model = res.model or request.model

        u = res.usage
        cached = written = 0
        details = u.input_tokens_details if u is not None else None
        if details is not None:
            cached = details.cached_tokens or 0
            written = getattr(details, "cache_write_tokens", 0) or 0
        counts = {
            "input_tokens": max((u.input_tokens if u else 0) - cached - written, 0),
            "output_tokens": u.output_tokens if u else 0,
            "cache_read_tokens": cached,
            "cache_write_tokens": written,
        }
        usage = _price(served_model, request.model, counts)
        return CompletionResponse(
            model=served_model,
            text=text,
            stop_reason=stop_reason,
            refused=bool(refusal) or stop_reason == "content_filter",
            usage=usage,
            provider_request_id=getattr(res, "id", None),
        )

    async def aclose(self) -> None:
        await self._client.close()


def _price(served: str, requested: str, counts: dict[str, int]) -> TokenUsage:
    """Price by the served model, falling back to the requested id.

    The API may report a dated snapshot of an alias; the alias is what the
    price book knows.
    """
    for model in (served, requested):
        try:
            return priced_usage(model, **counts)
        except UnknownPriceError:
            continue
    return TokenUsage(**counts)
