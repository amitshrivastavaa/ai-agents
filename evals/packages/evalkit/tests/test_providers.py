from __future__ import annotations

import pytest

from evalkit.providers import (
    ChatMessage,
    CompletionRequest,
    FakeProvider,
    FakeReply,
    ProviderError,
    StructuredOutputError,
    cost_usd,
    parse_json_payload,
)


async def test_fake_provider_structured_output() -> None:
    provider = FakeProvider(lambda req: {"verdict": "pass", "score": 0.9})
    req = CompletionRequest.simple("fake-large", "grade this", response_schema={"type": "object"})
    res = await provider.complete(req)
    assert res.parsed == {"verdict": "pass", "score": 0.9}
    assert res.usage.cost_usd > 0
    assert res.latency_ms >= 0
    assert provider.calls == [req]


async def test_fake_provider_refusal_skips_parsing() -> None:
    provider = FakeProvider(lambda req: FakeReply("I can't help with that", refused=True))
    res = await provider.complete(
        CompletionRequest.simple("fake-large", "x", response_schema={"type": "object"})
    )
    assert res.refused
    assert res.stop_reason == "refusal"
    assert res.parsed is None


async def test_fake_provider_malformed_json_raises() -> None:
    provider = FakeProvider(lambda req: "not json")
    with pytest.raises(StructuredOutputError):
        await provider.complete(
            CompletionRequest.simple("fake-large", "x", response_schema={"type": "object"})
        )


def test_parse_json_payload_handles_fences() -> None:
    assert parse_json_payload('```json\n{"a": 1}\n```') == {"a": 1}


def test_cost_usd_uses_price_book() -> None:
    # 1M input + 1M output on claude-opus-5-5 = $4 + $20.
    assert cost_usd("claude-opus-5-5", input_tokens=1_000_000, output_tokens=1_000_000) == (
        pytest.approx(24.0)
    )


# ------------------------------------------------------------- OpenAI / Google


class _Recorder:
    """Stands in for an SDK client method: records kwargs, returns a canned value."""

    def __init__(self, value: object = None, exc: Exception | None = None) -> None:
        self.value, self.exc, self.kwargs = value, exc, None

    async def __call__(self, **kwargs: object) -> object:
        self.kwargs = kwargs
        if self.exc is not None:
            raise self.exc
        return self.value


def _openai_response(content: list[dict[str, object]], **extra: object) -> object:
    from openai.types.responses import Response

    body: dict[str, object] = {
        "id": "resp_1",
        "created_at": 0,
        "model": "gpt-6.3-astra",
        "object": "response",
        "output": [
            {
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": content,
            }
        ],
        "parallel_tool_calls": False,
        "tool_choice": "auto",
        "tools": [],
        "status": "completed",
        "usage": {
            "input_tokens": 1000,
            "input_tokens_details": {"cached_tokens": 400, "cache_write_tokens": 100},
            "output_tokens": 50,
            "output_tokens_details": {"reasoning_tokens": 10},
            "total_tokens": 1050,
        },
    }
    body.update(extra)
    return Response.model_validate(body)


class TestOpenAIProvider:
    def _provider(self, rec: _Recorder) -> object:
        from types import SimpleNamespace

        from evalkit.providers.openai import OpenAIProvider

        return OpenAIProvider(client=SimpleNamespace(responses=SimpleNamespace(create=rec)))

    async def test_structured_output_and_usage(self) -> None:
        rec = _Recorder(
            _openai_response([{"type": "output_text", "text": '{"score": 2}', "annotations": []}])
        )
        provider = self._provider(rec)
        req = CompletionRequest.simple(
            "gpt-6.3-astra",
            "grade",
            system="be strict",
            response_schema={
                "type": "object",
                "properties": {"score": {"type": "integer"}},
                "required": ["score"],
                "additionalProperties": False,
            },
        )
        res = await provider.complete(req)  # type: ignore[attr-defined]
        assert res.parsed == {"score": 2}
        assert rec.kwargs is not None
        assert rec.kwargs["instructions"] == "be strict"
        assert rec.kwargs["text"]["format"]["strict"] is True  # type: ignore[index]
        assert rec.kwargs["store"] is False
        # Of the 1,000 input tokens, 400 were read from and 100 written to the cache.
        assert res.usage.input_tokens == 500
        assert res.usage.cache_read_tokens == 400
        assert res.usage.cache_write_tokens == 100
        assert res.usage.cost_usd == pytest.approx((1000 * 8 + 50 * 40) / 1e6)
        assert not res.refused

    async def test_refusal(self) -> None:
        rec = _Recorder(_openai_response([{"type": "refusal", "refusal": "I can't help."}]))
        res = await self._provider(rec).complete(  # type: ignore[attr-defined]
            CompletionRequest.simple("gpt-6.3-astra", "x", response_schema={"type": "object"})
        )
        assert res.refused
        assert res.parsed is None
        assert res.text == "I can't help."

    async def test_incomplete_reports_reason(self) -> None:
        rec = _Recorder(
            _openai_response(
                [{"type": "output_text", "text": "{", "annotations": []}],
                status="incomplete",
                incomplete_details={"reason": "max_output_tokens"},
            )
        )
        res = await self._provider(rec).complete(  # type: ignore[attr-defined]
            CompletionRequest.simple("gpt-6.3-astra", "x")
        )
        assert res.stop_reason == "max_output_tokens"

    async def test_rate_limit_is_retryable(self) -> None:
        import httpx
        import openai

        response = httpx.Response(429, request=httpx.Request("POST", "https://api.openai.com"))
        exc = openai.RateLimitError("slow down", response=response, body=None)
        with pytest.raises(ProviderError, match="slow down") as info:
            await self._provider(_Recorder(exc=exc)).complete(  # type: ignore[attr-defined]
                CompletionRequest.simple("gpt-6.3-astra", "x")
            )
        assert info.value.retryable
        assert info.value.status == 429


def _gemini_response(text: str, finish: str = "STOP", **extra: object) -> object:
    from google.genai import types

    body: dict[str, object] = {
        "candidates": [
            {"content": {"role": "model", "parts": [{"text": text}]}, "finish_reason": finish}
        ],
        "usage_metadata": {
            "prompt_token_count": 1000,
            "cached_content_token_count": 300,
            "candidates_token_count": 40,
            "thoughts_token_count": 60,
        },
        "model_version": "gemini-4-carbon",
        "response_id": "g-1",
    }
    body.update(extra)
    return types.GenerateContentResponse.model_validate(body)


class TestGoogleProvider:
    def _provider(self, rec: _Recorder) -> object:
        from types import SimpleNamespace

        from evalkit.providers.google import GoogleProvider

        client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=rec)))
        return GoogleProvider(client=client)

    async def test_structured_output_and_usage(self) -> None:
        rec = _Recorder(_gemini_response('{"verdict": "A"}'))
        req = CompletionRequest(
            model="gemini-4-carbon",
            system="judge",
            messages=(
                ChatMessage(role="user", content="q"),
                ChatMessage(role="assistant", content="a"),
                ChatMessage(role="user", content="again"),
            ),
            response_schema={"type": "object"},
        )
        res = await self._provider(rec).complete(req)  # type: ignore[attr-defined]
        assert res.parsed == {"verdict": "A"}
        assert rec.kwargs is not None
        config = rec.kwargs["config"]
        assert config.response_mime_type == "application/json"  # type: ignore[attr-defined]
        assert config.system_instruction == "judge"  # type: ignore[attr-defined]
        roles = [c.role for c in rec.kwargs["contents"]]  # type: ignore[attr-defined]
        assert roles == ["user", "model", "user"]
        # Thinking tokens are billed as output; cached prompt tokens are split out.
        assert res.usage.output_tokens == 100
        assert res.usage.input_tokens == 700
        assert res.usage.cost_usd == pytest.approx((700 * 4 + 300 * 0.2 + 100 * 20) / 1e6)

    async def test_safety_stop_is_refusal(self) -> None:
        rec = _Recorder(_gemini_response("", finish="SAFETY"))
        res = await self._provider(rec).complete(  # type: ignore[attr-defined]
            CompletionRequest.simple("gemini-4-carbon", "x", response_schema={"type": "object"})
        )
        assert res.refused
        assert res.parsed is None

    async def test_server_error_is_retryable(self) -> None:
        from google.genai import errors

        exc = errors.ServerError(503, {"error": {"message": "overloaded", "status": "UNAVAILABLE"}})
        with pytest.raises(ProviderError, match="overloaded") as info:
            await self._provider(_Recorder(exc=exc)).complete(  # type: ignore[attr-defined]
                CompletionRequest.simple("gemini-4-carbon", "x")
            )
        assert info.value.retryable


class TestRouting:
    def test_families(self) -> None:
        from evalkit.providers import provider_family

        assert provider_family("claude-opus-5-5") == "anthropic"
        assert provider_family("gpt-6.3-astra") == "openai"
        assert provider_family("o4-mini") == "openai"
        assert provider_family("gemini-4-carbon") == "google"
        assert provider_family("fake-large") == "fake"
        assert provider_family("llama-9") is None
        assert provider_family("opus") is None

    def test_key_configured(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from evalkit.config import get_settings
        from evalkit.providers import provider_key_configured

        for var in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GOOGLE_API_KEY"):
            monkeypatch.delenv(var, raising=False)
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
        get_settings.cache_clear()
        try:
            assert provider_key_configured("gpt-6.3-astra")
            assert not provider_key_configured("gemini-4-carbon")
            assert provider_key_configured("fake-small")
        finally:
            get_settings.cache_clear()
