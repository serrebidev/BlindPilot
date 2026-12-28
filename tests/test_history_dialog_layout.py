# SPDX-License-Identifier: MIT
"""Recent Conversations: the list comes first, then search, actions in one menu."""

from __future__ import annotations

import pytest
import wx

import blindpilot_app as app
from session_history import HistoryEntry

ONE = HistoryEntry("claude", "a", "Fix login", "", 2.0, folder="C:/work/site")
TWO = HistoryEntry("codex", "b", "Write docs", "", 1.0, folder="C:/work/book")


@pytest.fixture
def dialog(frame, monkeypatch):
    saved: dict = {}
    said: list[str] = []
    monkeypatch.setattr(app, "_load_config", lambda: dict(saved))
    monkeypatch.setattr(app, "_save_config", lambda cfg: saved.update(cfg) or True)
    monkeypatch.setattr(app.HistoryDialog, "_reload", lambda _self: None)
    monkeypatch.setattr(app, "announce", lambda text, **_k: said.append(text))
    window = app.HistoryDialog(frame, backend="claude", cwd=".")
    window._entries = [ONE, TWO]
    window._refresh()
    window.said = said
    try:
        yield window
    finally:
        window.Destroy()


def _actions(dialog) -> dict[str, bool]:
    menu = dialog._build_actions_menu()
    try:
        return {
            item.GetItemLabelText(): item.IsEnabled()
            for item in menu.GetMenuItems()
            if not item.IsSeparator()
        }
    finally:
        menu.Destroy()


def test_tab_goes_from_the_list_to_search_to_what_it_covers(dialog):
    stops = [
        child.GetName() if not isinstance(child, wx.Button) else child.GetLabelText()
        for child in dialog.GetChildren()
        if not isinstance(child, wx.StaticText)
    ]
    assert stops[:8] == [
        "Conversations",
        "Search conversations",
        "Last exchange",
        "Show",
        "Backend",
        "Sort",
        "More Filters…",
        "Actions…",
    ]
    assert len(stops) == 10, stops


def test_no_two_controls_share_an_alt_letter(dialog):
    letters = [
        child.GetLabel().split("&")[1][0].lower()
        for child in dialog.GetChildren()
        if isinstance(child, (wx.StaticText, wx.Button))
        and "&" in child.GetLabel()
        and child.GetId() != wx.ID_CANCEL  # the system's own label; Escape does it
    ]
    assert len(letters) == len(set(letters)), letters


@pytest.mark.parametrize(("typed", "found"), [("login", ONE), ("BOOK", TWO), ("codex", TWO)])
def test_search_looks_in_title_folder_and_backend(dialog, typed, found):
    dialog.filter_box.ChangeValue(typed)
    dialog._refresh()
    assert dialog._shown == [found]


def test_the_actions_menu_follows_the_selected_conversation(dialog):
    assert _actions(dialog)["Hide"] and _actions(dialog)["Rename…"]
    assert "Import Desktop Transcript…" not in _actions(dialog)

    dialog._toggle_hidden()
    assert dialog._shown == [TWO]
    dialog._toggle_show_hidden()
    dialog.list_box.SetSelection(dialog._shown.index(ONE))
    assert "Bring Back" in _actions(dialog)

    dialog.filter_box.ChangeValue("nothing like it")
    dialog._refresh()
    assert not _actions(dialog)["Open"] and not _actions(dialog)["Export Shown…"]


def test_an_empty_folder_says_where_else_to_look(dialog):
    dialog._entries = []
    dialog._refresh()
    assert "All folders" in dialog.summary.GetLabel()


def test_the_first_conversation_is_said_when_the_list_fills_under_focus(dialog, monkeypatch):
    monkeypatch.setattr(dialog.list_box, "HasFocus", lambda: True)
    dialog._history_loaded(dialog._load_serial, [ONE, TWO], "")
    assert dialog.said[-1].startswith("2 conversations. Fix login")

    monkeypatch.setattr(dialog.list_box, "HasFocus", lambda: False)
    dialog._history_loaded(dialog._load_serial, [ONE, TWO], "")
    assert dialog.said[-1] == "2 conversations"


def test_agent_pin_stays_first_and_keeps_selection(dialog):
    dialog.list_box.SetSelection(dialog._shown.index(TWO))
    dialog._toggle_pin()
    dialog._refresh()
    assert dialog._shown == [TWO, ONE]
    assert dialog._current() == TWO
    assert "Unpin" in _actions(dialog)
    dialog._toggle_pin()
    assert dialog._shown == [ONE, TWO]
    assert dialog._current() == TWO
