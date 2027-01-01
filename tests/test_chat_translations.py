"""Chat text that is looked up from a table, or depended on English wording."""

import pytest

import localization
from accessible_ai import models
from accessible_ai.providers import chatgpt, openrouter, protocols
from accessible_ai.providers.base import CachedResponseError, ProviderError
from accessible_ai.ui import accounts, chat_panel

# Names of products and companies, the same in every language.
NAMES = {
    label
    for provider, label in models.PROVIDER_LABELS.items()
    if label not in ("ChatGPT plan", "OpenAI-compatible", "Ollama (local)")
}


@pytest.fixture(params=["it", "pl"])
def language(request):
    yield localization.configure_language(request.param)
    localization.configure_language("en")


def test_every_table_text_is_translated(language):
    tables = (
        models.PROVIDER_LABELS,
        models.REASONING_EFFORT_LABELS,
        models.VERBOSITY_LABELS,
        models.SEARCH_CONTEXT_LABELS,
        models.PDF_ENGINE_LABELS,
        accounts.BUILTIN_PROVIDER_NOTES,
        chatgpt.PLAN_ERRORS,
        openrouter.BATCH_STATUS_TEXT,
    )
    texts = {text for table in tables for text in table.values()}
    texts |= {text for tool in models.OPENROUTER_SERVER_TOOLS for text in tool[1:]}
    texts |= {name for name, _roles in chat_panel._HISTORY_VIEWS}
    texts |= {
        *chat_panel._SPEECH_MODES,
        chat_panel.HISTORY_EMPTY_ROW,
        accounts.CUSTOM_PROVIDER_NOTE,
        accounts.CODEX_LOGIN_LABEL,
        accounts.CODEX_TURN_WAIT,
        accounts.CODEX_SWITCH_WAITS,
        accounts.CODEX_OWN_LOGIN_AGAIN,
        accounts.CODEX_SAVE_FAILED,
        "Windows Credential Manager",
        "the system keyring",
        chatgpt.SIGN_IN_AGAIN,
        protocols.LENGTH_LIMIT_NOTICE,
    }
    assert not texts - NAMES - localization.CATALOGS[language].keys()


def test_a_cached_answer_is_known_by_its_type_and_not_by_its_words(language):
    text = localization.tr(
        "Cached OpenRouter response rejected. No cached content was accepted or saved."
    )
    assert "cached" not in text.casefold()
    assert isinstance(CachedResponseError(text), ProviderError)


@pytest.mark.parametrize(
    "sentence",
    [
        "Regenerating fresh response with {name}, {model}...",
        "Generating with {name}, {model}...",
    ],
)
def test_generation_status_has_no_english_left(language, sentence):
    said = localization.tr(sentence, name="Work", model="gpt")
    assert "Generating" not in said and "response" not in said
    assert "Work" in said and "gpt" in said
