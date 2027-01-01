"""Token counts and cost, exactly as a provider reports them. Nothing is estimated."""

from __future__ import annotations

from typing import Any

from accessible_ai.models import PROVIDER_OPENROUTER, PROVIDER_VENICE, PROVIDER_XAI


XAI_TICKS_PER_USD = 10_000_000_000


def _count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _amount(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def read_usage(provider: str, payload: dict[str, Any]) -> dict[str, Any]:
    """One request's usage from a response or its last stream chunk.

    Returns only what was stated, under the names in ``models.USAGE_FIELDS``.
    Input includes cached tokens and output includes thinking tokens, whichever
    way the provider splits them.
    """
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        # Groq's streams carry it here.
        usage = (payload.get("x_groq") or {}).get("usage")
    if not isinstance(usage, dict):
        return {}

    def nested(name: str, key: str) -> int | None:
        part = usage.get(name)
        return _count(part.get(key)) if isinstance(part, dict) else None

    def first(*values: int | None) -> int | None:
        return next((value for value in values if value is not None), None)

    given = first(_count(usage.get("prompt_tokens")), _count(usage.get("input_tokens")))
    output = first(_count(usage.get("completion_tokens")), _count(usage.get("output_tokens")))
    cached = first(
        nested("prompt_tokens_details", "cached_tokens"),
        nested("input_tokens_details", "cached_tokens"),
        _count(usage.get("prompt_cache_hit_tokens")),
        _count(usage.get("cache_read_input_tokens")),
    )
    total = _count(usage.get("total_tokens"))
    if given is not None and "prompt_tokens" not in usage:
        # The Messages format counts cached input apart from the rest.
        given += _count(usage.get("cache_read_input_tokens")) or 0
        given += _count(usage.get("cache_creation_input_tokens")) or 0
    if given is not None and output is not None and total is not None:
        # xAI leaves thinking out of completion_tokens but not out of the total.
        output = max(output, total - given)
    cost = None
    if provider == PROVIDER_OPENROUTER:
        cost = _amount(usage.get("cost"))
    elif provider == PROVIDER_XAI:
        ticks = _amount(usage.get("cost_in_usd_ticks"))
        cost = None if ticks is None else ticks / XAI_TICKS_PER_USD
    elif provider == PROVIDER_VENICE and isinstance(payload.get("cost"), dict):
        # A part paid in DIEM has no dollar amount, so neither has the whole.
        if not payload["cost"].get("diem"):
            cost = _amount(payload["cost"].get("usd"))
    found = {
        "input_tokens": given,
        "output_tokens": output,
        "cached_tokens": cached,
        "reasoning_tokens": first(
            nested("completion_tokens_details", "reasoning_tokens"),
            nested("output_tokens_details", "reasoning_tokens"),
            nested("output_tokens_details", "thinking_tokens"),
        ),
        "cost_usd": cost,
    }
    return {name: value for name, value in found.items() if value is not None}


def total_usage(requests: list[dict[str, Any]], elapsed: float) -> dict[str, Any]:
    """One answer's usage: every request of its tool loop together."""
    total: dict[str, Any] = {"elapsed_seconds": round(elapsed, 3)}
    for name in ("input_tokens", "output_tokens", "cached_tokens", "reasoning_tokens", "cost_usd"):
        values = [request[name] for request in requests if name in request]
        # A cost missing from one request would make the sum too low.
        if values and (name != "cost_usd" or len(values) == len(requests)):
            total[name] = sum(values)
    if requests and {"input_tokens", "output_tokens"} <= requests[-1].keys():
        # Each request resends the conversation, so the sum above is what was
        # used, and only the last one shows how full the context is.
        total["context_tokens"] = requests[-1]["input_tokens"] + requests[-1]["output_tokens"]
    return total
