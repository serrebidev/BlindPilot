from __future__ import annotations

from accessible_ai.models import (
    API_MODE_AUTO,
    API_MODE_CHAT,
    API_MODE_MESSAGES,
    API_MODE_RESPONSES,
    Account,
    PROVIDER_CHATGPT,
    PROVIDER_CLAUDE,
    PROVIDER_COMMAND_CODE,
    PROVIDER_GROQ,
    PROVIDER_MISTRAL,
    PROVIDER_XAI,
    PROVIDER_OLLAMA_CLOUD,
    PROVIDER_DEEPSEEK,
    PROVIDER_DEMON_ROUTE,
    PROVIDER_VENICE,
    PROVIDER_GEMINI,
    PROVIDER_KIMI,
    PROVIDER_MOONSHOT,
    PROVIDER_OPENAI,
    PROVIDER_OPENCODE_GO,
    PROVIDER_OLLAMA,
    PROVIDER_OPENROUTER,
    PROVIDER_Z_AI,
)


# Every built-in provider speaks the same four paths; only the host and the
# API mode differ, so that is all the table below says.
_ENDPOINTS = {
    "models_endpoint": "/models",
    "chat_endpoint": "/chat/completions",
    "responses_endpoint": "/responses",
    "messages_endpoint": "/messages",
}

_BUILTIN_PROVIDERS: dict[str, tuple[str, str]] = {
    PROVIDER_OPENROUTER: ("https://openrouter.ai/api/v1", API_MODE_AUTO),
    PROVIDER_OPENAI: ("https://api.openai.com/v1", API_MODE_AUTO),
    # Signed in with ChatGPT rather than a key: plan usage is served on the
    # Responses API only.
    PROVIDER_CHATGPT: ("https://api.openai.com/v1", API_MODE_RESPONSES),
    PROVIDER_OPENCODE_GO: ("https://opencode.ai/zen/go/v1", API_MODE_AUTO),
    # Command Code serves both protocols from one host: the OpenAI shape for
    # every model except Claude, which it only serves on the Messages shape.
    # Which endpoint a model belongs on is per-model routing, in the provider.
    PROVIDER_COMMAND_CODE: ("https://api.commandcode.ai/provider/v1", API_MODE_AUTO),
    # Anthropic speaks only its own Messages API and authenticates with an
    # x-api-key header rather than a bearer token.  The chat and responses paths
    # are placeholders that this provider never calls.
    PROVIDER_CLAUDE: ("https://api.anthropic.com/v1", API_MODE_MESSAGES),
    # Google exposes Gemini through an OpenAI-compatible surface.  Only /models
    # and /chat/completions exist there.
    PROVIDER_GEMINI: ("https://generativelanguage.googleapis.com/v1beta/openai", API_MODE_CHAT),
    PROVIDER_Z_AI: ("https://api.z.ai/api/paas/v4", API_MODE_CHAT),
    # Moonshot AI's international endpoint.
    PROVIDER_MOONSHOT: ("https://api.moonshot.ai/v1", API_MODE_CHAT),
    # Kimi is Moonshot's mainland China service.  It is a separate account with
    # a separate API key, which is why it is a separate provider here.
    PROVIDER_KIMI: ("https://api.moonshot.cn/v1", API_MODE_CHAT),
    PROVIDER_GROQ: ("https://api.groq.com/openai/v1", API_MODE_CHAT),
    PROVIDER_MISTRAL: ("https://api.mistral.ai/v1", API_MODE_CHAT),
    PROVIDER_XAI: ("https://api.x.ai/v1", API_MODE_CHAT),
    PROVIDER_OLLAMA_CLOUD: ("https://ollama.com/v1", API_MODE_CHAT),
    PROVIDER_DEEPSEEK: ("https://api.deepseek.com/v1", API_MODE_CHAT),
    # Demon Route: one prepaid key routing to open-weight models over an
    # OpenAI-compatible surface. Text only; it has no server-side tools.
    PROVIDER_DEMON_ROUTE: ("https://api.demonroute.com/v1", API_MODE_CHAT),
    # Venice AI: its own and open-weight models over an OpenAI-compatible surface.
    PROVIDER_VENICE: ("https://api.venice.ai/api/v1", API_MODE_CHAT),
    # Local server, no key. Chat uses Ollama's OpenAI-compatible surface;
    # the catalog comes from /api/tags in the provider itself.
    PROVIDER_OLLAMA: ("http://localhost:11434", API_MODE_CHAT),
}

# Endpoints that differ from the shared table above.
_BUILTIN_ENDPOINT_OVERRIDES: dict[str, dict[str, str]] = {
    PROVIDER_OLLAMA: {"chat_endpoint": "/v1/chat/completions"},
}

BUILTIN_PROVIDER_DEFAULTS: dict[str, dict[str, str]] = {
    provider: {
        "base_url": base_url,
        "api_mode": api_mode,
        **_ENDPOINTS,
        **_BUILTIN_ENDPOINT_OVERRIDES.get(provider, {}),
    }
    for provider, (base_url, api_mode) in _BUILTIN_PROVIDERS.items()
}


def is_builtin_provider(provider: str) -> bool:
    return provider in BUILTIN_PROVIDER_DEFAULTS


def apply_builtin_provider_defaults(account: Account) -> Account:
    """Force canonical connection settings for built-in providers.

    These values are application configuration, not user configuration.  Calling
    this before provider construction also repairs old account rows that contain
    blank or stale URLs.
    """
    defaults = BUILTIN_PROVIDER_DEFAULTS.get(account.provider)
    if defaults is None:
        return account

    account.base_url = defaults["base_url"]
    account.models_endpoint = defaults["models_endpoint"]
    account.chat_endpoint = defaults["chat_endpoint"]
    account.responses_endpoint = defaults["responses_endpoint"]
    account.messages_endpoint = defaults["messages_endpoint"]
    account.api_mode = defaults["api_mode"]
    return account
