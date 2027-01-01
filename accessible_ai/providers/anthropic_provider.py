from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import replace
from threading import Event
from typing import Any

import httpx

from accessible_ai.models import GenerationSettings, StreamEvent
from accessible_ai.providers.effort import claude_capabilities, fit_effort, requested_effort
from accessible_ai.providers.protocols import ProtocolMixin
from localization import tr


# Anthropic pins request and response shapes to a dated version header.
ANTHROPIC_VERSION = "2023-06-01"

# /models is paginated. One page of this size covers the whole catalogue, and
# the loop below still follows has_more if that ever stops being true.
MODEL_PAGE_SIZE = 1000
MODEL_PAGE_LIMIT = 20

# The longest answer asked for while the model's own maximum is not known. It
# covers the thinking too, so a small one can end before the answer starts.
DEFAULT_MAX_TOKENS = 64000

# Claude 4.6 and earlier: no thinking unless asked, and any temperature without
# it. Everything later thinks or can, and takes no temperature but 1.
_EARLIER_CLAUDE = re.compile(r"claude-(3|(opus|sonnet|haiku)-4(?!-([7-9]|\d\d)(?!\d)))")
_LATER_CLAUDE_4 = re.compile(r"claude-(opus|sonnet|haiku)-4-[7-9](?!\d)")

# For models that think to a token budget in place of an effort. The smallest
# Anthropic accepts is 1024, and past 32000 it advises against a live request.
MIN_BUDGET = 1024
BUDGETS = {"low": 4096, "medium": 10000, "high": 24000}


class ClaudeProvider(ProtocolMixin):
    """Anthropic's own API, which speaks the Messages protocol only."""

    def headers(self) -> dict[str, str]:
        headers = {str(k): str(v) for k, v in self.account.custom_headers.items()}
        # Anthropic authenticates API keys with x-api-key. A bearer token is
        # rejected as "Invalid bearer token", so do not send one.
        headers["x-api-key"] = self.api_key()
        headers["anthropic-version"] = ANTHROPIC_VERSION
        headers["Content-Type"] = "application/json"
        return headers

    def list_models(self) -> list[str]:
        url = self.build_url(self.account.models_endpoint)
        headers = self.headers()
        models: list[str] = []
        params: dict[str, Any] = {"limit": MODEL_PAGE_SIZE}
        with self.client() as client:
            for _ in range(MODEL_PAGE_LIMIT):
                response = client.get(url, headers=headers, params=params)
                self.raise_for_status(response)
                payload = response.json()
                if not isinstance(payload, dict):
                    break
                data = payload.get("data")
                if not isinstance(data, list) or not data:
                    break
                for item in data:
                    if isinstance(item, dict) and isinstance(item.get("id"), str):
                        models.append(item["id"])
                        self._note_claude_details(item["id"], item)
                if not payload.get("has_more"):
                    break
                last_id = payload.get("last_id")
                if not isinstance(last_id, str) or not last_id:
                    break
                params = {"limit": MODEL_PAGE_SIZE, "after_id": last_id}
        return sorted(set(models), key=str.casefold)

    def _note_claude_details(self, model_id: str, item: dict[str, Any]) -> None:
        self.note_model_details(model_id, item)
        details = self._model_details.setdefault(model_id, {})
        longest = item.get("max_tokens")
        if isinstance(longest, int) and longest > 0:
            details["max_output_tokens"] = longest
        capabilities = item.get("capabilities")
        if not isinstance(capabilities, dict):
            return

        def supported(group: Any) -> list[str]:
            return [
                name
                for name, value in (group.items() if isinstance(group, dict) else ())
                if isinstance(value, dict) and value.get("supported")
            ]

        thinking = capabilities.get("thinking")
        details["thinking_types"] = supported(
            thinking.get("types") if isinstance(thinking, dict) else None
        )
        details["efforts"] = supported(capabilities.get("effort"))

    def fit_messages_body(self, body: dict[str, Any], settings: GenerationSettings) -> str:
        """Add Claude's own limit, thinking, effort and caching to a request.

        What the account's custom body sets for itself is left as it is.
        """
        model, details = settings.model, settings.model_details
        body.setdefault("max_tokens", details.get("max_output_tokens") or DEFAULT_MAX_TOKENS)
        if httpx.URL(self.build_url(self.account.messages_endpoint)).host == "api.anthropic.com":
            body.setdefault("cache_control", {"type": "ephemeral"})

        types, efforts = claude_capabilities(model, details)
        reasoning = settings.reasoning or {}
        asked = requested_effort(reasoning)
        effort, notice = fit_effort(self.account.provider, model, asked, details)
        if asked == "none" and notice and "low" in efforts:
            # Anthropic's advice for a model whose thinking cannot be turned off.
            effort = "low"
            notice = tr("{model} always thinks, so it used low effort.", model=model)
        budget = reasoning.get("max_tokens")
        thinking: dict[str, Any] | None = None
        if effort == "none":
            thinking = {"type": "disabled"}
        elif "adaptive" in types:
            earlier = _EARLIER_CLAUDE.match(model) or _LATER_CLAUDE_4.match(model)
            if effort or budget or not earlier:
                thinking = {"type": "adaptive"}
        elif "enabled" in types and (effort or budget):
            # Room is left for an answer after the thinking.
            tokens = min(
                budget or BUDGETS.get(effort, BUDGETS["high"]), body["max_tokens"] - MIN_BUDGET
            )
            if tokens >= MIN_BUDGET:
                thinking = {"type": "enabled", "budget_tokens": tokens}
        if thinking is not None and thinking["type"] != "disabled":
            thinking["display"] = "omitted" if reasoning.get("exclude") else "summarized"
        if thinking is not None:
            body.setdefault("thinking", thinking)
        if effort in efforts:
            body.setdefault("output_config", {"effort": effort})

        thinks = (body.get("thinking") or {}).get("type") not in {None, "disabled"}
        if thinks or not _EARLIER_CLAUDE.match(model):
            body.pop("temperature", None)
        return notice

    def generate(self, settings: GenerationSettings, cancel: Event) -> Iterator[StreamEvent]:
        if settings.streaming:
            yield from self.generate_messages(settings, cancel)
            return
        # Streamed all the same, and handed over whole: a long answer sends
        # nothing until it is finished otherwise, and the account's timeout,
        # which counts silence, would end it first.
        held: StreamEvent | None = None
        for event in self.generate_messages(replace(settings, streaming=True), cancel):
            if held is not None and held.kind == event.kind:
                held.text += event.text
                continue
            if held is not None:
                yield held
                held = None
            if event.kind in {"text", "reasoning"}:
                held = event
            else:
                yield event
