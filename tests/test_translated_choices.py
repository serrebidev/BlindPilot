"""Behavior that once read the English words on screen, in every interface language."""

from types import SimpleNamespace

import pytest

import blindpilot_app as app
import localization
from agent_backends import BACKEND_CLAUDE, BACKEND_HERMES
from localization import tr
from test_prompt_keys_and_hermes_menu import _FrameStub, _MenuStub

LANGUAGES = ["en", "it", "pl"]


@pytest.fixture(params=LANGUAGES)
def language(request, monkeypatch):
    monkeypatch.setattr(localization, "_catalog", {})
    localization.configure_language(request.param)
    return request.param


def _plain(label):
    return tr(label).replace("&", "")


def test_hermes_conversations_returns_after_recent_conversations(language):
    frame = _FrameStub(BACKEND_HERMES)
    names = [_plain(one) for one in ("&New Session…", "&Recent Conversations…", "&Side Chat")]
    hermes = _plain("&Hermes Conversations…")
    frame._file_menu = _MenuStub([*names[:2], hermes, names[2]])
    frame._hermes_sessions_item = frame._file_menu.GetMenuItems()[2]
    for backend in (BACKEND_CLAUDE, BACKEND_HERMES):
        frame._backend = backend
        frame._refresh_hermes_sessions_item()

    assert frame._file_menu.labels() == [*names[:2], hermes, names[2]]


@pytest.mark.parametrize(
    "url, pick, copied", [("https://x", 0, True), ("https://x", 1, False), ("", 0, False)]
)
def test_remote_control_copies_or_turns_off(language, monkeypatch, url, pick, copied):
    class Dialog:
        def __init__(self, _parent, _message, _title, choices):
            assert choices[-1] == tr("Turn Remote Control off")
            assert len(choices) == (2 if url else 1)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def ShowModal(self):
            return app.wx.ID_OK

        def GetSelection(self):
            return pick

    taken: list[str] = []
    monkeypatch.setattr(app.wx, "SingleChoiceDialog", Dialog)
    monkeypatch.setattr(app, "_copy_to_clipboard", lambda text: taken.append(text) or True)
    panel = SimpleNamespace(
        selected_backend=lambda: BACKEND_CLAUDE,
        remote_control=True,
        remote_url=url,
        _session_id="",
        _run_in_progress=lambda: False,
        _disconnect_claude=lambda: None,
        _announce=lambda _text: None,
    )

    app.SessionPanel.remote_control_menu(panel)

    assert taken == ([url] if copied else [])
    assert panel.remote_control is copied


def test_the_shortcut_list_names_the_access_keys_of_this_language(language):
    text = app._keyboard_shortcuts()
    reply, add = {"en": ("R", "A"), "it": ("R", "A"), "pl": ("O", "D")}[language]

    assert len(text.split("\n")) == len(app.KEYBOARD_SHORTCUTS.split("\n"))
    assert "{" not in text
    assert f"Alt+{reply} " in text and f"Alt+{add} " in text
    if language != "en":
        untranslated = set(text.split("\n")) & set(app.KEYBOARD_SHORTCUTS.split("\n")) - {""}
        assert not {line for line in untranslated if " " in line}


def test_an_answered_option_stays_marked_in_every_language(language):
    assert app._alt_key("&Reply…").startswith("Alt+")
    for template in ("Option: {option} (answered)", "Option: {option} (your answer)"):
        assert tr(template, option="x") != tr("Option: {option}", option="x")


def test_other_machines_recognizes_a_localized_list_agents_result(language):
    from agent_backends import _tool_use_label
    from markdown_rows import Row

    label = _tool_use_label("ListAgents", {"description": "List computers"})
    panel = SimpleNamespace(
        _rows=[Row("tool", label, label, 1), Row("result", "Laptop", "Laptop", 1)]
    )
    assert app.SessionPanel.list_agents_results(panel) == ["Laptop"]
