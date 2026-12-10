"""Venice AI is a built-in Chat provider: one key, no address to type."""

from accessible_ai.models import API_MODE_CHAT, PROVIDER_LABELS, PROVIDER_VENICE, Account
from accessible_ai.providers.chat_completions import ChatCompletionsProvider
from accessible_ai.providers.config import BUILTIN_PROVIDER_DEFAULTS
from accessible_ai.providers.factory import create_provider
from accessible_ai.storage.credentials import CredentialStore
from accessible_ai.ui.accounts import BUILTIN_PROVIDER_NOTES, PROVIDER_ORDER


def test_venice_is_offered_with_its_built_in_address_and_note():
    assert PROVIDER_VENICE in PROVIDER_ORDER
    assert PROVIDER_LABELS[PROVIDER_VENICE] == "Venice AI"
    assert "Venice API key" in BUILTIN_PROVIDER_NOTES[PROVIDER_VENICE]
    defaults = BUILTIN_PROVIDER_DEFAULTS[PROVIDER_VENICE]
    assert defaults["base_url"] == "https://api.venice.ai/api/v1"
    assert defaults["api_mode"] == API_MODE_CHAT


def test_a_stale_venice_row_gets_the_built_in_address_and_chat_completions():
    account = Account(id=1, name="Venice", provider=PROVIDER_VENICE, base_url="https://old.example")
    provider = create_provider(account, CredentialStore())
    assert isinstance(provider, ChatCompletionsProvider)
    assert account.base_url == "https://api.venice.ai/api/v1"
