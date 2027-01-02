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


def test_tool_announcements_translate_only_the_spoken_part(language, monkeypatch):
    from accessible_ai import web_tools

    monkeypatch.setattr(web_tools, "web_search", lambda query: f"Results for {query}")
    result, announcement = web_tools.run("web_search", {"query": "wxPython"})
    assert result == "Results for wxPython"
    assert "wxPython" in announcement and "Searching the web" not in announcement
    result, announcement = web_tools.run("custom_tool", {})
    assert result == "There is no tool named custom_tool."
    assert announcement == localization.tr(
        "The model asked for an unknown tool, {name}", name="custom_tool"
    )
    assert "unknown tool" not in announcement
    collector = protocols.ToolCallCollector()
    spoken = collector.absorb(
        {"tool_calls": [{"id": "a", "function": {"name": "openrouter:web_search"}}]}
    )
    assert spoken == [localization.tr("Running {name}", name=localization.tr("Web search"))]
    assert "web search" not in spoken[0].casefold()
    assert not collector.client_side_names()


def test_plan_default_effort_is_translated_without_changing_request(language):
    entry = {
        "default_reasoning_level": "low",
        "supported_reasoning_levels": [{"effort": "low"}],
        "supports_reasoning_summary_parameter": False,
        "support_verbosity": False,
    }
    for level in ("low", None):
        entry["default_reasoning_level"] = level
        reasoning, verbosity, notice = chatgpt.fit_to_model(
            "m", {"effort": "high", "summary": "auto"}, "high", {"m": entry}
        )
        assert not reasoning and not verbosity
        assert "low" not in notice and "high" not in notice
        if level:
            assert localization.tr("Low").lower() in notice
