from __future__ import annotations

import pytest

from evalkit.providers import (
    CompletionRequest,
    FakeProvider,
    FakeReply,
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
