"""Estimated prices in US dollars per million tokens. Source: Anthropic price list, 10 December 2026.

Add or override models with the MODEL_PRICES environment variable, a JSON object:
{"provider:model": {"input": 1.0, "output": 2.0, "cache_read": 0.1, "cache_write": 1.25}}
"""

from __future__ import annotations

import json
import os
from functools import lru_cache

from agents.llm.base import Usage

_PRICES: dict[str, dict[str, float]] = {
    "anthropic:claude-opus-5-6": {"input": 4.0, "output": 20.0, "cache_read": 0.2, "cache_write": 5.0},
    "anthropic:claude-opus-5-5": {"input": 4.0, "output": 20.0, "cache_read": 0.2, "cache_write": 5.0},
    "anthropic:claude-opus-4-8": {"input": 5.0, "output": 25.0, "cache_read": 0.5, "cache_write": 6.25},
    "anthropic:claude-sonnet-5-6": {"input": 2.0, "output": 10.0, "cache_read": 0.1, "cache_write": 2.5},
    "anthropic:claude-sonnet-5": {"input": 2.0, "output": 10.0, "cache_read": 0.2, "cache_write": 2.5},
    # Prompts over 100,000 tokens cost five times as much; see estimate_cost.
    "anthropic:claude-haiku-5-5": {"input": 0.1, "output": 0.5, "cache_read": 0.1, "cache_write": 0.125},
    "scripted:scripted": {"input": 0.0, "output": 0.0, "cache_read": 0.0, "cache_write": 0.0},
}


class UnknownPrice(LookupError):
    pass


@lru_cache
def _all_prices() -> dict[str, dict[str, float]]:
    return _PRICES | json.loads(os.environ.get("MODEL_PRICES") or "{}")


def price_of(model_ref: str) -> dict[str, float]:
    prices = _all_prices()
    if model_ref not in prices:
        raise UnknownPrice(
            f"No price is known for {model_ref}, so the spending limit cannot work. Add it to MODEL_PRICES."
        )
    return prices[model_ref]


def estimate_cost(model_ref: str, usage: Usage) -> float:
    price = price_of(model_ref)
    cost = (
        usage.input_tokens * price["input"]
        + usage.output_tokens * price["output"]
        + usage.cache_read_tokens * price.get("cache_read", price["input"])
        + usage.cache_write_tokens * price.get("cache_write", price["input"])
    ) / 1_000_000
    prompt = usage.input_tokens + usage.cache_read_tokens + usage.cache_write_tokens
    return cost * 5 if "haiku-5-5" in model_ref and prompt > 100_000 else cost
