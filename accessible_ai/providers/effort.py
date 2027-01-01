"""Which thinking levels each model takes, from its provider's own documentation.

A level a model does not offer is a 400 at most providers, and the profile that
holds it is shared by every model, so only what is known here is ever sent.
"""

from __future__ import annotations

import re
from typing import Any

from accessible_ai.models import (
    PROVIDER_CLAUDE,
    PROVIDER_DEEPSEEK,
    PROVIDER_GEMINI,
    PROVIDER_GROQ,
    PROVIDER_OLLAMA,
    PROVIDER_OPENAI,
    PROVIDER_OPENROUTER,
    PROVIDER_XAI,
    REASONING_EFFORT_LABELS,
    REASONING_EFFORTS,
)
from localization import tr


# Providers whose Chat requests carry the profile's effort through this module.
EFFORT_PROVIDERS = {
    PROVIDER_CLAUDE,
    PROVIDER_DEEPSEEK,
    PROVIDER_GEMINI,
    PROVIDER_GROQ,
    PROVIDER_OLLAMA,
    PROVIDER_XAI,
}

_LOW_TO_HIGH = ("low", "medium", "high")

_LEVELS: dict[str, dict[str, tuple[str, ...]]] = {
    PROVIDER_GEMINI: {
        "gemini-helium": ("minimal", *_LOW_TO_HIGH, "xhigh"),
        "gemini-4-neon": (*_LOW_TO_HIGH, "xhigh"),
        "gemini-4-hydrogen": (*_LOW_TO_HIGH, "xhigh"),
        "gemini-4-carbon": _LOW_TO_HIGH,
        "gemini-3.8-flash": _LOW_TO_HIGH,
        "gemini-3.6-flash": ("minimal", *_LOW_TO_HIGH),
        "gemini-3.5-flash-lite": ("minimal", *_LOW_TO_HIGH),
        "gemini-3.1-pro": _LOW_TO_HIGH,
        "gemini-3.1-flash-lite": ("minimal", *_LOW_TO_HIGH),
        "gemini-3-flash": ("minimal", *_LOW_TO_HIGH),
        "gemini-3-pro": ("low", "high"),
        "gemini-2.5-flash-lite": ("none", "minimal", *_LOW_TO_HIGH),
        "gemini-2.5-flash": ("none", "minimal", *_LOW_TO_HIGH),
    },
    PROVIDER_XAI: {
        "grok-5-beta": (*_LOW_TO_HIGH, "max"),
        "grok-4.7": (*_LOW_TO_HIGH, "xhigh"),
        "grok-4.6": (*_LOW_TO_HIGH, "xhigh"),
        "grok-4.5": _LOW_TO_HIGH,
        "grok-4.3": ("none", *_LOW_TO_HIGH),
    },
    PROVIDER_GROQ: {
        "openai/gpt-oss-20b": _LOW_TO_HIGH,
        "openai/gpt-oss-120b": _LOW_TO_HIGH,
        "qwen/qwen3.8-27b": ("none", *_LOW_TO_HIGH),
        "meta-models/muse-spark-open": (*_LOW_TO_HIGH, "xhigh"),
    },
    PROVIDER_DEEPSEEK: {
        "deepseek-flash": ("none", "low", "high", "max"),
        "deepseek-v4-flash": ("none", "low", "high", "max"),
        "deepseek-v4-pro": ("none", "low", "high", "max"),
    },
}


def claude_capabilities(
    model: str, details: dict[str, Any] | None = None
) -> tuple[set[str], tuple[str, ...]]:
    """The `thinking.type` values and `output_config.effort` levels Claude takes.

    Anthropic's models list states both. The table stands in until the saved
    list has been refreshed since BlindPilot began keeping them.
    """
    if details and "thinking_types" in details:
        return set(details["thinking_types"]), tuple(details.get("efforts") or ())
    match = re.match(
        r"claude-(fable|mythos|opus|sonnet|haiku)-(\d{1,2})(?!\d)(?:-(\d{1,2})(?!\d))?", model
    )
    if match is None:
        return set(), ()
    family, version = match[1], (int(match[2]), int(match[3] or 0))
    if version >= (4, 7):
        types = {"adaptive"}
        if version[0] == 4 or match[0] in {"claude-opus-5", "claude-sonnet-5", "claude-haiku-5-5"}:
            types.add("disabled")
        return types, (*_LOW_TO_HIGH, "xhigh", "max")
    if version == (4, 6):
        return {"adaptive", "disabled"}, (*_LOW_TO_HIGH, "max")
    return {"enabled", "disabled"}, _LOW_TO_HIGH if (family, version) == ("opus", (4, 5)) else ()


def effort_levels(
    provider: str, model: str, details: dict[str, Any] | None = None
) -> tuple[str, ...]:
    """The thinking levels this model takes, lowest first; empty when unknown.

    ``details`` is what ``ModelService.model_details`` returns. "" (the model's
    own default) is always allowed besides these and is not listed.
    """
    details = details or {}
    levels: tuple[str, ...]
    if provider == PROVIDER_CLAUDE:
        types, levels = claude_capabilities(model, details)
        if not levels and "enabled" in types:
            levels = _LOW_TO_HIGH  # Sent as a thinking budget.
        if levels and "disabled" in types:
            levels = ("none", *levels)
    elif "efforts" in details:
        levels = tuple(details["efforts"])
    elif provider in {PROVIDER_OPENAI, PROVIDER_OPENROUTER}:
        levels = REASONING_EFFORTS
        if model.startswith("gpt-6.3-astra"):
            levels = tuple(level for level in levels if level not in {"none", "minimal"})
    else:
        known = _LEVELS.get(provider, {})
        # A dated, "-latest" or "-preview" id is the same model; any other
        # suffix may be a different one.
        base = re.sub(r"(-(latest|preview|\d{2,}))+$", "", model)
        levels = known.get(model) or known.get(base) or ()
    return tuple(level for level in REASONING_EFFORTS if level in levels)


def requested_effort(reasoning: dict[str, Any] | None) -> str:
    """The effort in a settings ``reasoning`` object, "" for the model's default."""
    if not reasoning:
        return ""
    return "none" if reasoning.get("enabled") is False else str(reasoning.get("effort") or "")


def fit_effort(
    provider: str, model: str, effort: str, details: dict[str, Any] | None = None
) -> tuple[str, str]:
    """(the effort to send, a notice when the model does not offer the one asked)."""
    levels = effort_levels(provider, model, details)
    if not effort or not levels:
        return "", ""
    # DeepSeek documents its own mapping for the levels it does not have.
    if effort in levels or provider == PROVIDER_DEEPSEEK:
        return effort, ""
    return "", tr(
        "{model} does not offer the thinking effort {effort}, so it used its default.",
        model=model,
        effort=tr(REASONING_EFFORT_LABELS.get(effort, effort)),
    )
