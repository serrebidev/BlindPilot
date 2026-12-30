# SPDX-License-Identifier: MIT
"""The menu bar shows what works now, in menus short enough to listen to.

"Find and Browse" had grown to 25 commands and two more submenus, Codex's tools
were read out in every Claude session, and each mode carried the other mode's
menu, greyed out from top to bottom.
"""

from __future__ import annotations

import pytest
import wx

import blindpilot_app as app
import chat_integration


@pytest.fixture
def window(wx_app, monkeypatch, tmp_path):
    saved: dict[str, object] = {"setup_complete": True, "app_mode": "agent"}
    monkeypatch.setattr(app, "_load_config", lambda: dict(saved))
    monkeypatch.setattr(app, "_save_config", lambda cfg: saved.update(cfg) or True)
    monkeypatch.setattr(app, "announce", lambda *_a, **_k: None)
    monkeypatch.setattr(chat_integration, "database_path", lambda: tmp_path / "chat.sqlite3")
    monkeypatch.setattr(chat_integration, "import_existing_accessible_ai_data", lambda _t: None)
    frame = app.MainFrame(str(tmp_path))
    try:
        yield frame
    finally:
        if frame.chat_book is not None:
            for index in range(frame.chat_book.GetPageCount()):
                frame.chat_book.GetPage(index).shutdown()
        frame.Destroy()
        wx_app.ProcessPendingEvents()


def _bar(frame) -> list[str]:
    bar = frame.GetMenuBar()
    return [bar.GetMenuLabelText(index) for index in range(bar.GetMenuCount())]


def _labels(menu) -> list[str]:
    return [item.GetItemLabelText() for item in menu.GetMenuItems() if not item.IsSeparator()]


def test_each_mode_has_only_its_own_menus(window):
    agent = _bar(window)
    assert agent[:5] == ["File", "Conversation", "Model", "Projects", "Utilities"]
    assert "Chat" not in agent

    window._set_app_mode(app.APP_MODE_CHAT, announce_change=False)
    chat = _bar(window)
    assert chat[:4] == ["File", "Conversation", "Chat", "Utilities"]
    assert "Model" not in chat and "Projects" not in chat

    window._set_app_mode(app.APP_MODE_AGENT, announce_change=False)
    assert _bar(window) == agent


def test_utilities_holds_the_tools_of_the_agent_in_front(window):
    def tools():
        return [label for label in _labels(window._utilities_menu) if label.endswith(" Tools")]

    for backend, wanted in (
        (app.BACKEND_CLAUDE, ["Claude Code Tools"]),
        (app.BACKEND_CODEX, ["Codex Tools"]),
        (app.BACKEND_OPENCODE, []),
        (app.BACKEND_CLAUDE, ["Claude Code Tools"]),
    ):
        window._backend = backend
        window._refresh_backend_items()
        assert tools() == wanted
        window._refresh_backend_items()
        assert tools() == wanted, "refreshing twice changed the menu"

    window._set_app_mode(app.APP_MODE_CHAT, announce_change=False)
    assert tools() == []
    window._set_app_mode(app.APP_MODE_AGENT, announce_change=False)
    assert tools() == ["Claude Code Tools"]


@pytest.mark.parametrize(
    "backend",
    [app.BACKEND_CLAUDE, app.BACKEND_CODEX, app.BACKEND_HERMES, app.BACKEND_MUSEAI],
)
def test_no_menu_is_longer_than_ten_or_deeper_than_two(window, backend):
    window._backend = backend
    window._refresh_backend_items()

    def check(menu: wx.Menu, path: str, depth: int) -> None:
        # The Backend list is one choice, as long as there are agents.
        if path != "Model > Backend":
            assert len(_labels(menu)) <= 10, f"{path}: {_labels(menu)}"
        for item in menu.GetMenuItems():
            if item.GetSubMenu() is not None:
                assert depth < 3, f"{path} > {item.GetItemLabelText()} is nested too deep"
                check(item.GetSubMenu(), f"{path} > {item.GetItemLabelText()}", depth + 1)

    bar = window.GetMenuBar()
    for index in range(bar.GetMenuCount()):
        check(bar.GetMenu(index), bar.GetMenuLabelText(index), 1)


def test_recent_conversations_opens_the_list_of_the_mode_in_front(window, monkeypatch):
    opened: list[str] = []
    monkeypatch.setattr(window, "_open_history", lambda: opened.append("agent"))
    monkeypatch.setattr(window, "_show_chat_conversations", lambda: opened.append("chat"))
    item = next(
        entry
        for entry in window._file_menu.GetMenuItems()
        if entry.GetItemLabelText() == "Recent Conversations…"
    )
    for mode in (app.APP_MODE_AGENT, app.APP_MODE_CHAT):
        window._set_app_mode(mode, announce_change=False)
        assert item.IsEnabled()
        window.ProcessEvent(wx.CommandEvent(wx.wxEVT_MENU, item.GetId()))
    assert opened == ["agent", "chat"]


def test_ctrl_s_opens_a_muse_side_chat_in_its_own_tab(window, monkeypatch):
    opened: list[object] = []
    said: list[str] = []
    monkeypatch.setattr(
        app.SessionPanel, "open_museai_main", lambda self, **_k: opened.append(self)
    )
    monkeypatch.setattr(app, "announce", lambda text, **_k: said.append(text))

    window._museai_side_chat_active()
    assert window.notebook.GetPageCount() == 1
    assert "muse.ai" in said[-1]

    window._backend = app.BACKEND_MUSEAI
    window._museai_side_chat_active()
    assert window.notebook.GetPageCount() == 2
    page = window.notebook.GetCurrentPage()
    assert page.selected_backend() == app.BACKEND_MUSEAI
    # Without a session or the main chat, the first message starts a side chat.
    assert not opened and page._session_id is None and not page._museai_main_required
