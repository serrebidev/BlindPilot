"""Ollama: local models through Ollama's own catalog and chat surface."""

from __future__ import annotations

from collections.abc import Iterator
from threading import Event
from typing import Any

import httpx

from accessible_ai.models import REASONING_EFFORTS, GenerationSettings, StreamEvent
from accessible_ai.providers.base import BaseProvider, ProviderError
from accessible_ai.providers.protocols import ProtocolMixin
from localization import tr


def show_details(payload: Any) -> dict[str, Any]:
    """What one ``/api/show`` answer says of a model."""
    payload = payload if isinstance(payload, dict) else {}
    details: dict[str, Any] = {}
    info = payload.get("model_info")
    info = info if isinstance(info, dict) else {}
    window = info.get(f"{info.get('general.architecture')}.context_length")
    if isinstance(window, int) and window > 0:
        details["context_window"] = window
    capabilities = payload.get("capabilities")
    if isinstance(capabilities, list):
        details["vision"] = "vision" in capabilities
        details["tools"] = "tools" in capabilities
    thinking = payload.get("thinking")
    values = thinking.get("values") if isinstance(thinking, dict) else None
    if isinstance(values, list):
        named = [value for value in values if value in REASONING_EFFORTS]
        if not named and True in values and False in values:
            named = ["high"]  # Only on or off: Ollama reads any effort as on.
        details["efforts"] = ["none", *named] if named and False in values else named
    return details


class OllamaProvider(ProtocolMixin, BaseProvider):
    """Local Ollama chat. No API key: the server runs on this machine.

    Model discovery comes from ``GET /api/tags`` (Ollama's own catalog
    shape); chat uses Ollama's OpenAI-compatible surface at ``/v1``.
    """

    _names: list[str] = []

    def headers(self) -> dict[str, str]:
        headers = {str(k): str(v) for k, v in self.account.custom_headers.items()}
        headers["Content-Type"] = "application/json"
        return headers

    def list_models(self) -> list[str]:
        """Model names from ``/api/tags``."""
        import json

        try:
            with self.client().stream("GET", self.build_url("/api/tags")) as response:
                self.raise_for_status(response)
                data = json.loads(response.read().decode("utf-8"))
        except httpx.TransportError as exc:
            raise ProviderError(
                tr(
                    "Ollama is not answering at {address}. Start Ollama, then refresh the models.",
                    address=self.account.base_url,
                )
            ) from exc
        models = data.get("models") if isinstance(data, dict) else None
        names = {
            str(item.get("name") or "").strip()
            for item in (models or [])
            if isinstance(item, dict) and str(item.get("name") or "").strip()
        }
        self._names = sorted(names)
        return self._names

    def model_details(self) -> dict[str, dict[str, Any]]:
        """Context window and thinking levels, which only ``/api/show`` gives."""
        found: dict[str, dict[str, Any]] = {}
        with self.client() as client:
            for name in self._names:
                try:
                    response = client.post(self.build_url("/api/show"), json={"model": name})
                    self.raise_for_status(response)
                    found[name] = show_details(response.json())
                except (ProviderError, httpx.HTTPError, ValueError):
                    continue  # The model still works; only its details are unknown.
        return found

    def generate(self, settings: GenerationSettings, cancel: Event) -> Iterator[StreamEvent]:
        yield from self.generate_chat_completions(settings, cancel)
