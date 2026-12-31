"""Google (Gemini) provider, via the official ``google-genai`` SDK.

* Structured output uses ``response_mime_type="application/json"`` with
  ``response_json_schema``, so judge responses are schema-valid JSON.
* A blocked prompt (``prompt_feedback.block_reason``) or a candidate stopped
  for a safety reason is reported as ``refused``.
* Thinking tokens are billed as output tokens, so they are added to
  ``output_tokens``; implicitly cached prompt tokens are reported inside the
  prompt count and are split out for the price book.
* ``CompletionRequest.effort`` is not forwarded: thinking controls differ by
  model, and the model's default applies.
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

_SAFETY_STOPS = frozenset(
    {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION", "IMAGE_SAFETY"}
)


class GoogleProvider(LLMProvider):
    name = "google"

    def __init__(self, *, api_key: str | None = None, client: Any | None = None) -> None:
        try:
            from google import genai
            from google.genai import errors, types
        except ImportError as exc:  # pragma: no cover - exercised only without the extra
            raise ProviderError("install evalkit[google] to use GoogleProvider") from exc
        self._types = types
        self._errors = errors
        self._client = client or genai.Client(api_key=api_key)

    async def _complete(self, request: CompletionRequest) -> CompletionResponse:
        types = self._types
        contents = [
            types.Content(
                role="model" if m.role == "assistant" else "user",
                parts=[types.Part(text=m.content)],
            )
            for m in request.messages
        ]
        config: dict[str, Any] = {"max_output_tokens": request.max_tokens}
        if request.system:
            config["system_instruction"] = request.system
        if request.response_schema is not None:
            config["response_mime_type"] = "application/json"
            config["response_json_schema"] = request.response_schema
        try:
            res = await self._client.aio.models.generate_content(
                model=request.model,
                contents=contents,
                config=types.GenerateContentConfig(**config),
            )
        except self._errors.APIError as exc:
            status = getattr(exc, "code", None)
            retryable = status is None or status == 429 or status >= 500
            raise ProviderError(str(exc), retryable=retryable, status=status) from exc

        refused = False
        stop_reason: str | None = None
        feedback = getattr(res, "prompt_feedback", None)
        if feedback is not None and getattr(feedback, "block_reason", None):
            refused, stop_reason = True, f"blocked:{feedback.block_reason}"
        candidates = res.candidates or []
        texts: list[str] = []
        if candidates:
            cand = candidates[0]
            reason = getattr(cand.finish_reason, "name", None) or (
                str(cand.finish_reason) if cand.finish_reason else None
            )
            stop_reason = stop_reason or reason
            if reason in _SAFETY_STOPS:
                refused = True
            for part in cand.content.parts if cand.content and cand.content.parts else []:
                if part.text and not getattr(part, "thought", False):
                    texts.append(part.text)

        meta = res.usage_metadata
        prompt = (meta.prompt_token_count or 0) if meta else 0
        cached = (meta.cached_content_token_count or 0) if meta else 0
        output = 0
        if meta:
            output = (meta.candidates_token_count or 0) + (meta.thoughts_token_count or 0)
        counts = {
            "input_tokens": max(prompt - cached, 0),
            "output_tokens": output,
            "cache_read_tokens": cached,
            "cache_write_tokens": 0,
        }
        served = getattr(res, "model_version", None) or request.model
        usage: TokenUsage
        try:
            usage = priced_usage(request.model, **counts)
        except UnknownPriceError:
            usage = TokenUsage(**counts)
        return CompletionResponse(
            model=served,
            text="".join(texts),
            stop_reason=stop_reason,
            refused=refused,
            usage=usage,
            provider_request_id=getattr(res, "response_id", None),
        )

    async def aclose(self) -> None:
        aio = getattr(self._client, "aio", None)
        close = getattr(aio, "aclose", None)
        if close is not None:
            await close()
