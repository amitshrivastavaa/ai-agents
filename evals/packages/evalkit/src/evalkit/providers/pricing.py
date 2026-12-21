"""Model price book (USD per million tokens) and cost computation.

Prices are first-party list prices. Keep this table the single source of
truth for cost — FinOps (Project 9) and shadow-traffic budgets (Project 10)
read from it. Override or extend at runtime with :func:`register_price`
(e.g. for negotiated rates or third-party providers).
"""

from __future__ import annotations

from dataclasses import dataclass

from evalkit.schemas.trajectory import TokenUsage


@dataclass(frozen=True, slots=True)
class Price:
    input: float
    output: float
    cache_read: float
    cache_write: float

    @classmethod
    def standard(cls, input: float, output: float, *, cache_read: float | None = None) -> Price:
        return cls(
            input=input,
            output=output,
            cache_read=cache_read if cache_read is not None else input * 0.1,
            cache_write=input * 1.25,
        )


_PRICES: dict[str, Price] = {
    "claude-fable-5-2": Price.standard(8.00, 40.00, cache_read=0.20),
    "claude-opus-5-5": Price.standard(4.00, 20.00, cache_read=0.20),
    "claude-opus-5": Price.standard(5.00, 25.00),
    "claude-sonnet-5-5": Price.standard(2.00, 10.00, cache_read=0.10),
    "claude-sonnet-5": Price.standard(2.00, 10.00),
    "claude-haiku-5-5": Price.standard(0.10, 0.50),
    # Other vendors' list prices, from their pricing pages (checked 2026-12-19).
    # OpenAI does not state a cached-input price for this model on its models
    # page, so cached input is priced at the full input rate: budgets may
    # overstate spend, never understate it.
    "gpt-6.3-astra": Price(input=8.00, output=40.00, cache_read=8.00, cache_write=8.00),
    # Gemini caching is implicit (no write charge).
    "gemini-4-carbon": Price(input=4.00, output=20.00, cache_read=0.20, cache_write=4.00),
    # Offline fake models used in tests and demos.
    "fake-large": Price.standard(4.00, 20.00),
    "fake-small": Price.standard(0.10, 0.50),
}


class UnknownPriceError(KeyError):
    pass


def register_price(model: str, price: Price) -> None:
    _PRICES[model] = price


def get_price(model: str) -> Price:
    try:
        return _PRICES[model]
    except KeyError as exc:
        raise UnknownPriceError(
            f"no price registered for {model!r}; call register_price()"
        ) from exc


def known_models() -> list[str]:
    return sorted(_PRICES)


def cost_usd(
    model: str,
    *,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
) -> float:
    p = get_price(model)
    return (
        input_tokens * p.input
        + output_tokens * p.output
        + cache_read_tokens * p.cache_read
        + cache_write_tokens * p.cache_write
    ) / 1_000_000


def priced_usage(
    model: str,
    *,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
) -> TokenUsage:
    return TokenUsage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cache_read_tokens=cache_read_tokens,
        cache_write_tokens=cache_write_tokens,
        cost_usd=cost_usd(
            model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cache_read_tokens=cache_read_tokens,
            cache_write_tokens=cache_write_tokens,
        ),
    )
