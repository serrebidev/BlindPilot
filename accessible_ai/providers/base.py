from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from abc import ABC, abstractmethod
from collections.abc import Iterator
from threading import Event
from typing import Any
from urllib.parse import urljoin

import httpx

from localization import tr

from accessible_ai.models import Account, GenerationSettings, StreamEvent
from accessible_ai.storage.credentials import CredentialStore


class ProviderError(RuntimeError):
    def __init__(
        self, message: str, *, status_code: int | None = None, retry_after: float | None = None
    ):
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after


class CachedResponseError(ProviderError):
    """A provider answered from its cache, which is never accepted."""


class BaseProvider(ABC):
    def __init__(self, account: Account, credentials: CredentialStore):
        if account.id is None:
            raise ValueError(tr("Account must be saved before it can be used"))
        self.account = account
        self.credentials = credentials
        self._model_details: dict[str, dict[str, Any]] = {}

    def api_key(self) -> str:
        key = self.credentials.get_api_key(int(self.account.id)).strip()
        if not key:
            raise ProviderError(
                tr("No API key is stored for account '{name}'.", name=self.account.name)
            )
        return key

    def build_url(self, endpoint: str) -> str:
        endpoint = endpoint.strip()
        if endpoint.lower().startswith(("http://", "https://")):
            return endpoint
        base = self.account.base_url.rstrip("/") + "/"
        return urljoin(base, endpoint.lstrip("/"))

    def headers(self) -> dict[str, str]:
        headers = {str(k): str(v) for k, v in self.account.custom_headers.items()}
        headers["Authorization"] = f"Bearer {self.api_key()}"
        headers["Content-Type"] = "application/json"
        return headers

    def client(self) -> httpx.Client:
        return httpx.Client(
            timeout=httpx.Timeout(self.account.timeout_seconds),
            follow_redirects=True,
        )

    @staticmethod
    def raise_for_status(response: httpx.Response) -> None:
        if response.status_code < 400:
            return
        # Responses opened through client.stream() do not buffer their body.
        # Load failed responses before extracting the provider's error message.
        try:
            response.read()
        except Exception:
            # The HTTP status and reason phrase still provide a useful error if
            # the server closes the response before its body can be read.
            pass
        try:
            data = response.json()
            # Gemini wraps its error object in a single-element array. Unwrap it
            # so the user reads the provider's sentence, not a dumped list.
            if isinstance(data, list) and len(data) == 1 and isinstance(data[0], dict):
                data = data[0]
            if isinstance(data, dict):
                error = data.get("error")
                if isinstance(error, dict):
                    detail = error.get("message") or json.dumps(error, ensure_ascii=False)
                elif isinstance(error, str) and error:
                    detail = error
                else:
                    detail = str(data.get("message") or error or data)
            else:
                detail = str(data)
        except Exception:
            try:
                detail = response.text.strip()
            except Exception:
                detail = ""
            detail = detail or response.reason_phrase
        retry_after = None
        value = response.headers.get("Retry-After", "")
        try:
            retry_after = float(value)
        except ValueError:
            try:
                stamp = parsedate_to_datetime(value)
                retry_after = (stamp - datetime.now(timezone.utc)).total_seconds()
            except (ValueError, TypeError, OverflowError):
                pass
        if retry_after is not None and (not math.isfinite(retry_after) or retry_after < 0):
            retry_after = None
        raise ProviderError(
            f"HTTP {response.status_code}: {detail}",
            status_code=response.status_code,
            retry_after=retry_after,
        )

    @abstractmethod
    def list_models(self) -> list[str]:
        raise NotImplementedError

    def model_published_at(self) -> dict[str, int]:
        """Provider release times for the most recently fetched catalog.

        Most compatible APIs return only identifiers.  Providers that expose
        a publication timestamp override this after listing their catalog.
        """
        return {}

    def model_details(self) -> dict[str, dict[str, Any]]:
        """What the most recently fetched catalog said of each model, by id."""
        return dict(self._model_details)

    def note_model_details(self, model_id: str, item: dict[str, Any]) -> None:
        """Keep the context window and longest answer where a list entry states them."""
        spec, top = item.get("model_spec"), item.get("top_provider")
        spec = spec if isinstance(spec, dict) else {}
        top = top if isinstance(top, dict) else {}
        found = {
            "context_window": (
                item.get("context_length"),  # OpenRouter, xAI
                item.get("context_window"),  # Groq
                item.get("max_context_length"),  # Mistral
                item.get("max_input_tokens"),  # Anthropic
                spec.get("availableContextTokens"),  # Venice
            ),
            "max_output_tokens": (
                top.get("max_completion_tokens"),  # OpenRouter
                item.get("max_completion_tokens"),  # Groq
                spec.get("maxCompletionTokens"),  # Venice
            ),
        }
        details: dict[str, Any] = {}
        for name, values in found.items():
            size = next((v for v in values if isinstance(v, int) and v > 0), None)
            if size is not None:
                details[name] = size
        if details:
            self._model_details.setdefault(model_id, {}).update(details)

    @abstractmethod
    def generate(self, settings: GenerationSettings, cancel: Event) -> Iterator[StreamEvent]:
        raise NotImplementedError


def iter_sse_json(response: httpx.Response, cancel: Event) -> Iterator[dict[str, Any]]:
    for raw_line in response.iter_lines():
        if cancel.is_set():
            return
        line = raw_line.strip()
        if not line or line.startswith(":"):
            continue
        if line.startswith("data:"):
            payload = line[5:].strip()
            if payload == "[DONE]":
                return
            try:
                parsed = json.loads(payload)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                error = parsed.get("error")
                if error:
                    if isinstance(error, dict):
                        detail = error.get("message") or json.dumps(error, ensure_ascii=False)
                    else:
                        detail = str(error)
                    raise ProviderError(tr("Provider stream error: {detail}", detail=detail))
                yield parsed


def content_to_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for item in content:
        if isinstance(item, str):
            parts.append(item)
        elif isinstance(item, dict):
            text = item.get("text")
            if isinstance(text, str):
                parts.append(text)
    return "".join(parts)
