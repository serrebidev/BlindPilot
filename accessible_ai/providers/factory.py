from __future__ import annotations

from localization import tr

from accessible_ai.models import (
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
    PROVIDER_OPENAI_COMPATIBLE,
    PROVIDER_OPENCODE_GO,
    PROVIDER_OLLAMA,
    PROVIDER_OPENROUTER,
    PROVIDER_Z_AI,
)
from accessible_ai.providers.anthropic_provider import ClaudeProvider
from accessible_ai.providers.base import BaseProvider, ProviderError
from accessible_ai.providers.chatgpt import ChatGPTProvider
from accessible_ai.providers.chat_completions import ChatCompletionsProvider, GeminiProvider
from accessible_ai.providers.command_code import CommandCodeProvider
from accessible_ai.providers.config import apply_builtin_provider_defaults
from accessible_ai.providers.ollama import OllamaProvider
from accessible_ai.providers.openai_compatible import OpenAICompatibleProvider
from accessible_ai.providers.openai_provider import OpenAIProvider
from accessible_ai.providers.opencode_go import OpenCodeGoProvider
from accessible_ai.providers.openrouter import OpenRouterProvider
from accessible_ai.storage.credentials import CredentialStore


# Services that need nothing beyond the built-in address and a Chat Completions
# request. Anything with its own protocol or authentication gets its own class.
CHAT_COMPLETIONS_PROVIDERS = {
    PROVIDER_Z_AI,
    PROVIDER_MOONSHOT,
    PROVIDER_KIMI,
    PROVIDER_GROQ,
    PROVIDER_MISTRAL,
    PROVIDER_XAI,
    PROVIDER_OLLAMA_CLOUD,
    PROVIDER_DEEPSEEK,
    PROVIDER_DEMON_ROUTE,
    PROVIDER_VENICE,
}


def create_provider(account: Account, credentials: CredentialStore) -> BaseProvider:
    # Built-in provider URLs and endpoint paths are application-owned.  Never
    # trust stale values from an old database row for those providers.
    apply_builtin_provider_defaults(account)

    if account.provider == PROVIDER_OPENROUTER:
        return OpenRouterProvider(account, credentials)
    if account.provider == PROVIDER_OPENAI:
        return OpenAIProvider(account, credentials)
    if account.provider == PROVIDER_CHATGPT:
        return ChatGPTProvider(account, credentials)
    if account.provider == PROVIDER_CLAUDE:
        return ClaudeProvider(account, credentials)
    if account.provider == PROVIDER_GEMINI:
        return GeminiProvider(account, credentials)
    if account.provider in CHAT_COMPLETIONS_PROVIDERS:
        return ChatCompletionsProvider(account, credentials)
    if account.provider == PROVIDER_OPENCODE_GO:
        return OpenCodeGoProvider(account, credentials)
    if account.provider == PROVIDER_COMMAND_CODE:
        return CommandCodeProvider(account, credentials)
    if account.provider == PROVIDER_OPENAI_COMPATIBLE:
        return OpenAICompatibleProvider(account, credentials)
    if account.provider == PROVIDER_OLLAMA:
        return OllamaProvider(account, credentials)
    raise ProviderError(tr("Unknown provider type: {provider}", provider=account.provider))
