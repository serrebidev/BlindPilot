"""Where the cursor is when the keyboard lands in History.

Shift+Tabbing into the message list read out the top of the list: the
selection sat on the first row, so getting back to the conversation meant
arrowing down the whole of it to reach the message just sent. Entering the
list is a return to the conversation's present, so the cursor lands on the
newest message of the user's own -- the bottom of the exchange as he left
it. The deliberate exceptions are the paths that chose an item and hand
focus back to it (the read view, an edit): those keep their place.
"""

from __future__ import annotations

from pathlib import Path

import wx

from accessible_ai.models import Account, Message
from accessible_ai.services.generation_service import GenerationService
from accessible_ai.services.model_service import ModelService
from accessible_ai.storage.credentials import CredentialStore
from accessible_ai.storage.database import Database
from accessible_ai.ui.chat_panel import ChatPanel


def _app() -> wx.App:
    return wx.GetApp() or wx.App(False)


def _panel(frame: wx.Frame, tmp_path: Path) -> ChatPanel:
    db = Database(tmp_path / "chat.sqlite3")
    account = Account(
        name="Only", provider="openrouter", base_url="https://a", default_model="a/one"
    )
    db.save_account(account)
    db.replace_model_cache(int(account.id), ["a/one"])
    credentials = CredentialStore()
    return ChatPanel(
        frame,
        db,
        credentials,
        ModelService(db, credentials),
        GenerationService(credentials),
        lambda _text: None,
        lambda _text: None,
    )


def _focus_event(panel: ChatPanel) -> wx.FocusEvent:
    event = wx.FocusEvent()
    event.SetEventObject(panel.history_list)
    return event


def _conversation(panel: ChatPanel) -> None:
    panel._replace_history_entries(
        [
            Message(role="user", content="first question"),
            Message(role="assistant", content="first answer"),
            Message(role="user", content="second question"),
            Message(role="assistant", content="second answer"),
        ]
    )


def test_entering_the_list_lands_on_the_latest_sent_message(tmp_path):
    app = _app()
    frame = wx.Frame(None)
    try:
        panel = _panel(frame, tmp_path)
        _conversation(panel)
        panel.history_list.SetSelection(0)  # where the top landing left it

        panel.on_history_focus(_focus_event(panel))

        assert panel.history_list.GetSelection() == 2
        selected = panel._selected_history_entry()
        assert selected is not None
        assert selected[1].content == "second question"
    finally:
        frame.Destroy()
        app.ProcessPendingEvents()


def test_a_group_with_none_of_his_messages_lands_on_its_last_row(tmp_path):
    app = _app()
    frame = wx.Frame(None)
    try:
        panel = _panel(frame, tmp_path)
        panel._replace_history_entries(
            [
                Message(role="assistant", content="one answer"),
                Message(role="assistant", content="another answer"),
            ]
        )
        panel.history_list.SetSelection(0)

        panel.on_history_focus(_focus_event(panel))

        assert panel.history_list.GetSelection() == 1
    finally:
        frame.Destroy()
        app.ProcessPendingEvents()


def test_a_deliberate_focus_return_keeps_its_item(tmp_path):
    """The read view and the edit flow choose an item, then hand focus back."""
    app = _app()
    frame = wx.Frame(None)
    try:
        panel = _panel(frame, tmp_path)
        _conversation(panel)
        panel.history_list.SetSelection(1)
        panel._keep_history_selection_on_focus = True

        panel.on_history_focus(_focus_event(panel))

        assert panel.history_list.GetSelection() == 1
        assert panel._keep_history_selection_on_focus is False
    finally:
        frame.Destroy()
        app.ProcessPendingEvents()


def test_the_empty_conversation_row_is_left_alone(tmp_path):
    app = _app()
    frame = wx.Frame(None)
    try:
        panel = _panel(frame, tmp_path)
        assert panel._history_placeholder

        panel.on_history_focus(_focus_event(panel))

        assert panel.history_list.GetSelection() == 0
    finally:
        frame.Destroy()
        app.ProcessPendingEvents()


def test_the_place_is_kept_until_a_new_message_joins(tmp_path):
    app = _app()
    frame = wx.Frame(None)
    try:
        panel = _panel(frame, tmp_path)
        _conversation(panel)
        history = panel.history_list
        panel.on_history_focus(_focus_event(panel))
        history.SetSelection(0)

        # Another window in front, then back: still in the list, even if a
        # message arrived meanwhile.
        panel._append_history_entry(Message(role="user", content="third question"))
        panel.on_history_focus(_focus_event(panel))
        assert history.GetSelection() == 0

        # Out to the message box and back with nothing new.
        panel._on_child_focus(wx.ChildFocusEvent(panel.message_input))
        panel.on_history_focus(_focus_event(panel))
        assert history.GetSelection() == 0

        # Out, and a new message before coming back.
        panel._on_child_focus(wx.ChildFocusEvent(panel.message_input))
        panel._append_history_entry(Message(role="user", content="fourth question"))
        panel._append_history_entry(Message(role="assistant", content="fourth answer"))
        panel.on_history_focus(_focus_event(panel))
        assert history.GetSelection() == 5
    finally:
        frame.Destroy()
        app.ProcessPendingEvents()
