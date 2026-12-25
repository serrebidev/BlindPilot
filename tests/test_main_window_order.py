# SPDX-License-Identifier: MIT
"""Agent and Chat go in one order: the conversation, the message, its buttons, settings."""

from __future__ import annotations

import wx

import blindpilot_app as app
from accessible_ai.models import MessageAttachment
from test_menus_fit_what_you_are_doing import window  # noqa: F401


def _stops(panel) -> list[wx.Window]:
    return [
        child
        for child in panel.GetChildren()
        if child.IsShown() and child.IsEnabled() and child.AcceptsFocusFromKeyboard()
    ]


def test_agent_order(window):  # noqa: F811
    page = window.notebook.GetCurrentPage()
    assert _stops(page) == [
        page.responses,
        page.prompt,
        page.send_btn,
        page.add_btn,
        page.mode_picker,
    ]


def test_add_to_prompt_offers_what_the_prompt_submenu_does(window):  # noqa: F811
    conversation = window.GetMenuBar().GetMenu(1)
    submenu = next(
        item.GetSubMenu()
        for item in conversation.GetMenuItems()
        if item.GetItemLabelText() == "Prompt"
    )
    popup = window.notebook.GetCurrentPage()._build_add_menu()
    try:
        assert [i.GetItemLabel() for i in popup.GetMenuItems()] == [
            i.GetItemLabel() for i in submenu.GetMenuItems()
        ]
    finally:
        popup.Destroy()


def test_chat_order_and_attachment_buttons_only_with_attachments(window):  # noqa: F811
    window._set_app_mode(app.APP_MODE_CHAT, announce_change=False)
    chat = window.chat_panel
    settings = [chat.model_combo, chat.account_choice, chat.profile_choice]
    message = [chat.history_list, chat.message_input, chat.send_button, chat.add_files_button]
    assert _stops(chat) == [*message, *settings]

    chat.pending_attachments = [
        MessageAttachment(filename="a.txt", mime_type="text/plain", data=b"x")
    ]
    chat._refresh_attachment_list()
    chat.attachment_list.SetSelection(0)
    chat.on_attachment_selection(None)
    assert _stops(chat) == [
        *message,
        chat.attachment_list,
        chat.remove_files_button,
        chat.clear_files_button,
        *settings,
    ]
    chat.on_clear_files(None)
    assert _stops(chat) == [*message, *settings]


def test_f6_goes_round_the_same_parts_in_chat(window, monkeypatch):  # noqa: F811
    window._set_app_mode(app.APP_MODE_CHAT, announce_change=False)
    chat = window.chat_panel
    said: list[str] = []
    monkeypatch.setattr(app, "announce", lambda text, **_k: said.append(text))
    at = [window.tab_switcher]
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: at[0]))
    for control in (window.tab_switcher, chat.history_list, chat.message_input):
        monkeypatch.setattr(control, "SetFocus", lambda c=control: at.__setitem__(0, c))

    for expected in (chat.history_list, chat.message_input):
        window._cycle_pane(+1)
        assert at[0] is expected
    window._cycle_pane(+1)
    assert said and said[-1].startswith("Status: ")
    window._cycle_pane(+1)
    assert at[0] is window.tab_switcher


def test_no_alt_letter_is_used_twice_in_either_mode(window):  # noqa: F811
    for mode in (app.APP_MODE_AGENT, app.APP_MODE_CHAT):
        window._set_app_mode(mode, announce_change=False)
        bar = window.GetMenuBar()
        labels = [bar.GetMenuLabel(index) for index in range(bar.GetMenuCount())]
        for parent in (window._root, window._active_book().GetCurrentPage()):
            labels += [
                child.GetLabel()
                for child in parent.GetChildren()
                if isinstance(child, (wx.Button, wx.StaticText))
            ]
        letters = [label.split("&")[1][0].lower() for label in labels if "&" in label]
        assert len(letters) == len(set(letters)), f"{mode}: {labels}"
