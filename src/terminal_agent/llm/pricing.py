"""Token prices and cost arithmetic.

Prices are USD per million tokens, first-party API list prices as of November 2026.
They change; override or extend them with ``[pricing."<model>"]`` in the config file
rather than trusting this table forever. Unknown models report no cost instead of a
made-up one.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from terminal_agent.domain import Usage


@dataclass(frozen=True, slots=True)
class Price:
    input: float
    output: float
    cache_read: float
    cache_write: float

    def cost(self, usage: Usage) -> float:
        return (
            usage.input_tokens * self.input
            + usage.output_tokens * self.output
            + usage.cache_read_tokens * self.cache_read
            + usage.cache_write_tokens * self.cache_write
        ) / 1_000_000


# Cache writes are priced at 1.25x input (5-minute TTL).
DEFAULT_PRICES: Mapping[str, Price] = {
    "claude-fable-5-2": Price(input=8.00, output=40.00, cache_read=0.20, cache_write=10.00),
    "claude-opus-5-5": Price(input=4.00, output=20.00, cache_read=0.20, cache_write=5.00),
    "claude-sonnet-5-5": Price(input=2.00, output=10.00, cache_read=0.10, cache_write=2.50),
}


class PriceBook:
    def __init__(self, overrides: Mapping[str, Price] | None = None) -> None:
        self._prices = {**DEFAULT_PRICES, **(overrides or {})}

    def price_for(self, model: str) -> Price | None:
        return self._prices.get(model)

    def cost(self, model: str, usage: Usage) -> float | None:
        price = self.price_for(model)
        return price.cost(usage) if price is not None else None


@dataclass(slots=True)
class UsageTracker:
    """Running totals for a session. ``cost`` is ``None`` once any call was unpriced."""

    prices: PriceBook
    usage: Usage = field(default_factory=Usage)
    cost: float | None = 0.0
    calls: int = 0

    def record(self, model: str, usage: Usage) -> float | None:
        call_cost = self.prices.cost(model, usage)
        self.usage = self.usage + usage
        self.calls += 1
        self.cost = None if self.cost is None or call_cost is None else self.cost + call_cost
        return call_cost
