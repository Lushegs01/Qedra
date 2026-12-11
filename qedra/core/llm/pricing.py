"""LLM token prices and exact cost arithmetic (Rule 13: cost is reported for every run).

Costs are ``Decimal`` US dollars, never floats (Rule 5 applies to our own spend too). A model missing from the table
cannot be priced, so it cannot be budgeted, so it is refused (D-093).

Prices are first-party Anthropic API list prices per million tokens, as published on 2026-11-03 (checked again before
any paid run, D-093). Where a price is not published we charge the higher of the candidates, so the ledger can only
over-state cost, never under-state it.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

MILLION = Decimal(1_000_000)


@dataclass(frozen=True)
class Price:
    """USD per million tokens."""

    input: Decimal
    output: Decimal
    cache_read: Decimal
    cache_write: Decimal  # 5-minute TTL writes: 1.25 x input
    # Long-prompt tier: prompts above ``long_threshold`` input tokens are charged at these rates instead.
    long_threshold: int | None = None
    long_input: Decimal | None = None
    long_output: Decimal | None = None


def _p(inp: str, out: str, read: str | None = None, **long: object) -> Price:
    i = Decimal(inp)
    return Price(
        input=i,
        output=Decimal(out),
        cache_read=Decimal(read) if read is not None else i,  # unpublished: charge as uncached input
        cache_write=i * Decimal("1.25"),
        **long,  # type: ignore[arg-type]
    )


PRICES: dict[str, Price] = {
    "claude-opus-5-5": _p("4.00", "20.00", "0.20"),
    "claude-sonnet-5-5": _p("2.00", "10.00", "0.10"),
    "claude-haiku-5-5": _p(
        "0.10",
        "0.50",
        long_threshold=100_000,
        long_input=Decimal("0.50"),
        long_output=Decimal("2.50"),
    ),
    "claude-fable-5-2": _p("8.00", "40.00", "0.20"),
}


class UnpricedModel(ValueError):  # noqa: N818
    """No price is known for this model, so its calls cannot be budgeted."""


@dataclass(frozen=True)
class Usage:
    input_tokens: int  # uncached input
    output_tokens: int  # includes thinking tokens
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    @property
    def prompt_tokens(self) -> int:
        return self.input_tokens + self.cache_read_tokens + self.cache_write_tokens


def price_for(model: str, overrides: dict[str, Price] | None = None) -> Price:
    table = {**PRICES, **(overrides or {})}
    if model not in table:
        raise UnpricedModel(f"no price for model {model!r}; add one to the configuration before using it")
    return table[model]


def cost(price: Price, usage: Usage) -> Decimal:
    """Exact dollar cost of one call."""
    inp, out = price.input, price.output
    if price.long_threshold is not None and usage.prompt_tokens > price.long_threshold:
        inp = price.long_input if price.long_input is not None else inp
        out = price.long_output if price.long_output is not None else out
        cache_read, cache_write = max(price.cache_read, inp), inp * Decimal("1.25")
    else:
        cache_read, cache_write = price.cache_read, price.cache_write
    total = (
        usage.input_tokens * inp
        + usage.output_tokens * out
        + usage.cache_read_tokens * cache_read
        + usage.cache_write_tokens * cache_write
    )
    return total / MILLION


def upper_bound(price: Price, prompt_tokens: int, max_output_tokens: int) -> Decimal:
    """The most one call can cost: every prompt token written to cache at the dearest rate, and ``max_tokens`` out."""
    inp = max(price.input, price.long_input or price.input)
    out = max(price.output, price.long_output or price.output)
    return (prompt_tokens * inp * Decimal("1.25") + max_output_tokens * out) / MILLION
