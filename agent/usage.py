"""Estimate model charges using the usage reported by OpenAI."""

from typing import Any

from langchain_core.messages import AIMessage

LUNA = "gpt-6-luna"
LUNA_EFFORT = "low"
PER_MILLION = 1_000_000
LONG_CONTEXT = 272_000


def model_usage(reply: AIMessage, model: str) -> dict[str, Any]:
    """Return billable token counts and the estimated cost of one response."""
    usage = reply.usage_metadata
    if usage is None:
        return {
            "input_tokens": None,
            "cached_input_tokens": None,
            "cache_write_tokens": None,
            "output_tokens": None,
            "cost": None,
        }
    details = usage.get("input_token_details", {})
    cached = details.get("cache_read", 0)
    written = details.get("cache_creation", 0)
    tokens_in = usage["input_tokens"]
    tokens_out = usage["output_tokens"]
    cost = None
    if model == LUNA:
        regular = tokens_in - cached - written
        input_multiplier, output_multiplier = (
            (2, 1.5) if tokens_in > LONG_CONTEXT else (1, 1)
        )
        cost = (
            (regular * 0.10 + cached * 0.01 + written * 0.125) * input_multiplier
            + tokens_out * 0.50 * output_multiplier
        ) / PER_MILLION
    return {
        "input_tokens": tokens_in,
        "cached_input_tokens": cached,
        "cache_write_tokens": written,
        "output_tokens": tokens_out,
        "cost": cost,
    }
