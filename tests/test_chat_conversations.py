"""Getting back into a Chat conversation, on the profile it was started on.

Chat mode wrote a conversation row for every conversation -- its profile, its
account, its model and the system prompt it was started with -- and could read
none of it back: the database had only `create_conversation`, and the panel had
no way to open one. Every launch started fresh and everything before it was
reachable only by opening the file by hand.

What matters most here is what happens on the way back in. A conversation that
reopened on whatever the pickers happened to say would be a conversation whose
next message went somewhere else, which is the same defect as a chat running on
the wrong profile -- just delayed by a restart.
"""

from __future__ import annotations

from pathlib import Path

import wx

from accessible_ai.models import Account, Conversation, Message, Profile
from accessible_ai.services.generation_service import GenerationService
from accessible_ai.services.model_service import ModelService
from accessible_ai.storage.credentials import CredentialStore
from accessible_ai.storage.database import Database
from accessible_ai.ui.chat_panel import ChatPanel
from accessible_ai.ui.conversations import ConversationsDialog


def _app() -> wx.App:
    return wx.GetApp() or wx.App(False)


def _seeded(tmp_path: Path) -> tuple[Database, Account, Account]:
    db = Database(tmp_path / "chat.sqlite3")
    first = Account(
        name="AAA First", provider="openrouter", base_url="https://a", default_model="a/one"
    )
    other = Account(
        name="ZZZ Other", provider="openrouter", base_url="https://z", default_model="z/one"
    )
    db.save_account(first)
    db.save_account(other)
    db.replace_model_cache(int(first.id), ["a/one", "a/two"])
    db.replace_model_cache(int(other.id), ["z/one", "z/two"])
    return db, first, other


def _panel(frame: wx.Frame, db: Database) -> ChatPanel:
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


def _pick(panel: ChatPanel, profile_id: int) -> None:
    row = [profile.id for profile in panel.profiles].index(profile_id) + 1
    panel.profile_choice.SetSelection(row)
    panel.on_profile_changed(wx.CommandEvent())


def _started(panel: ChatPanel, account: Account, model: str, text: str) -> int:
    """A conversation with one message in it, as sending would leave it."""
    panel._ensure_conversation(text, account, model)
    conversation_id = int(panel.current_conversation_id)
    panel.db.add_message(Message(conversation_id=conversation_id, role="user", content=text))
    return conversation_id


# ----- Reading conversations back -----


def test_conversations_come_back_with_what_tells_them_apart(tmp_path):
    app = _app()
    db, first, _other = _seeded(tmp_path)
    profile = Profile(name="Writing", system_prompt="BE BRIEF")
    db.save_profile(profile)
    frame = wx.Frame(None)
    try:
        panel = _panel(frame, db)
        _pick(panel, int(profile.id))
        _started(panel, first, "a/one", "the first one")

        listed = db.list_conversations()
        assert [row.title for row in listed] == ["the first one"]
        row = listed[0]
        assert row.message_count == 1
        assert row.profile_name == "Writing"
        assert row.account_name == "AAA First"
    finally:
        frame.Destroy()
        app.ProcessPendingEvents()


def test_a_conversation_outlives_the_profile_and_account_it_was_started_on(tmp_path):
    """A left join, so deleting either loses the label rather than the row."""
    app = _app()
    db, first, _other = _seeded(tmp_path)
    profile = Profile(name="Writing")
    db.save_profile(profile)
    frame = wx.Frame(None)
    try:
        panel = _panel(frame, db)
        _pick(panel, int(profile.id))
        _started(panel, first, "a/one", "still here")
        db.delete_profile(int(profile.id))
        db.delete_account(int(first.id))

        listed = db.list_conversations()
        assert [row.title for row in listed] == ["still here"]
        assert listed[0].profile_name == ""
        assert listed[0].account_name == ""
    finally:
        frame.Destroy()
        app.ProcessPendingEvents()


def test_deleting_a_conversation_takes_its_messages_with_it(tmp_path):
    app = _app()
    db, first, _other = _seeded(tmp_path)
    frame = wx.Frame(None)
    try:
        panel = _panel(frame, db)
        conversation_id = _started(panel, first, "a/one", "goes away")
        db.delete_conversation(conversation_id)
        assert db.list_conversations() == []
        assert db.list_messages(conversation_id) == []
    finally:
        frame.Destroy()
        app.ProcessPendingEvents()


# ----- Opening one again -----


def test_reopening_restores_the_profile_the_conversation_was_started_on(tmp_path):
    """Not the profile showing in the picker, and not the default."""
    app = _app()
    db, first, other = _seeded(tmp_path)
    started = Profile(
        name="Started on",
        system_prompt="FIRST",
        temperature=0.75,
        default_account_id=other.id,
        default_model="z/two",
    )
    elsewhere = Profile(name="Showing now", system_prompt="SECOND", temperature=0.1)
    db.save_profile(started)
    db.save_profile(elsewhere)
    db.set_default_profile(elsewhere.id)
    frame = wx.Frame(None)
    try:
        panel = _panel(frame, db)
        _pick(panel, int(started.id))
        conversation_id = _started(panel, other, "z/two", "carry this on")

        # A fresh window, opening on the default profile, as a restart would.
        second = _panel(frame, db)
        assert second.selected_profile().name == "Showing now"
        second.open_conversation(conversation_id)

        assert second.current_conversation_id == conversation_id
        assert second.current_profile_id == started.id
        assert second.selected_profile().name == "Started on"
        assert second.selected_account().name == "ZZZ Other"
        assert second.model_combo.GetStringSelection() == "z/two"

        settings = second._generation_settings(other, "z/two")
        assert settings.messages[0]["content"] == "FIRST"
        assert settings.temperature == 0.75
    finally:
        frame.Destroy()
        app.ProcessPendingEvents()


def test_reopening_brings_the_messages_back(tmp_path):
    app = _app()
    db, first, _other = _seeded(tmp_path)
    frame = wx.Frame(None)
    try:
        panel = _panel(frame, db)
        conversation_id = _started(panel, first, "a/one", "hello there")
        db.add_message(
            Message(conversation_id=conversation_id, role="assistant", content="hello back")
        )

        second = _panel(frame, db)
        assert second.history_list.GetCount() == 1  # the empty-conversation row
        second.open_conversation(conversation_id)

        assert [entry.content for entry in second.history_entries] == [
            "hello there",
            "hello back",
        ]
        assert second.history_list.GetCount() == 2
        # The next request carries what was said before it.
        settings = second._generation_settings(first, "a/one")
        assert [message["content"] for message in settings.messages] == [
            "hello there",
            "hello back",
        ]
    finally:
        frame.Destroy()
        app.ProcessPendingEvents()


def test_a_conversation_whose_profile_was_deleted_keeps_the_prompt_it_started_with(tmp_path):
    """The snapshot is the conversation's own; the profile it came from is not."""
    app = _app()
    db, first, _other = _seeded(tmp_path)
    profile = Profile(name="Gone", system_prompt="AS WRITTEN", temperature=0.75)
    db.save_profile(profile)
    frame = wx.Frame(None)
    try:
        panel = _panel(frame, db)
        _pick(panel, int(profile.id))
        conversation_id = _started(panel, first, "a/one", "hello there")
        db.delete_profile(int(profile.id))

        second = _panel(frame, db)
        second.open_conversation(conversation_id)
        assert second.current_profile is None
        assert second.selected_profile() is None

        settings = second._generation_settings(first, "a/one")
        assert settings.messages[0]["content"] == "AS WRITTEN"
        # Nothing is left to say what the temperature was, and inventing one
        # would be worse than letting the provider choose.
        assert settings.temperature is None
    finally:
        frame.Destroy()
        app.ProcessPendingEvents()


def test_opening_a_conversation_that_has_gone_says_so(tmp_path):
    app = _app()
    db, first, _other = _seeded(tmp_path)
    said: list[str] = []
    frame = wx.Frame(None)
    try:
        credentials = CredentialStore()
        panel = ChatPanel(
            frame,
            db,
            credentials,
            ModelService(db, credentials),
            GenerationService(credentials),
            said.append,
            lambda _text: None,
        )
        conversation_id = _started(panel, first, "a/one", "deleted elsewhere")
        db.delete_conversation(conversation_id)
        panel.on_new_conversation(wx.CommandEvent())

        panel.open_conversation(conversation_id)
        assert panel.current_conversation_id is None
        assert any("no longer there" in text for text in said)
    finally:
        frame.Destroy()
        app.ProcessPendingEvents()


# ----- The dialog -----


def test_the_dialog_says_what_each_row_is(tmp_path):
    app = _app()
    db, first, _other = _seeded(tmp_path)
    profile = Profile(name="Writing")
    db.save_profile(profile)
    frame = wx.Frame(None)
    try:
        panel = _panel(frame, db)
        _pick(panel, int(profile.id))
        _started(panel, first, "a/one", "the only one")
    finally:
        frame.Destroy()
        app.ProcessPendingEvents()

    dialog = ConversationsDialog(None, db)
    try:
        assert dialog.listbox.GetCount() == 1
        row = dialog.listbox.GetString(0)
        assert row.startswith("the only one, 1 message, Writing profile, AAA First")
        assert "1 conversation listed" in dialog.summary.GetLabel()
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_the_dialog_says_when_a_filter_matches_nothing(tmp_path):
    app = _app()
    db, first, _other = _seeded(tmp_path)
    frame = wx.Frame(None)
    try:
        panel = _panel(frame, db)
        _started(panel, first, "a/one", "findable")
    finally:
        frame.Destroy()
        app.ProcessPendingEvents()

    dialog = ConversationsDialog(None, db)
    try:
        dialog.filter_box.SetValue("nothing like it")
        dialog._refresh()
        assert dialog.listbox.GetCount() == 0
        assert dialog.selected() is None
        # A silent empty list is the thing this sentence exists to prevent.
        assert dialog.summary.GetLabel() == "No conversations match that search."
        assert dialog.open_button.IsEnabled() is False
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_an_empty_dialog_says_there_is_nothing_rather_than_nothing(tmp_path):
    app = _app()
    db = Database(tmp_path / "chat.sqlite3")
    dialog = ConversationsDialog(None, db)
    try:
        assert dialog.summary.GetLabel() == "No conversations yet."
        assert dialog.open_button.IsEnabled() is False
        assert dialog.delete_button.IsEnabled() is False
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_deleting_a_conversation_is_spoken_and_names_the_new_selection(tmp_path, monkeypatch):
    """The row vanished and focus landed elsewhere without a word being said."""
    app = _app()
    db, first, _other = _seeded(tmp_path)
    frame = wx.Frame(None)
    try:
        panel = _panel(frame, db)
        _started(panel, first, "a/one", "first one")
        # A second send continues the open conversation, so close it first:
        # this test needs a row that survives the delete.
        panel.current_conversation_id = None
        _started(panel, first, "a/one", "second one")
        assert len(db.list_conversations()) == 2
    finally:
        frame.Destroy()
        app.ProcessPendingEvents()

    spoken: list[str] = []
    dialog = ConversationsDialog(None, db, speak=spoken.append)
    try:
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
        dialog.listbox.SetSelection(0)
        going = dialog.selected()
        assert going is not None
        dialog.on_delete(wx.CommandEvent())

        assert going.title not in [each.title for each in db.list_conversations()]
        # Taken from the database, not from the dialog being tested: the point
        # is which row is named, not that the dialog agrees with itself.
        remaining = [each.title for each in db.list_conversations()]
        assert spoken == [f"Deleted {going.title}. {remaining[0]} is selected."]
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_deleting_the_last_conversation_does_not_promise_a_selection(tmp_path, monkeypatch):
    """With nothing left in the list there is no next row to name."""
    app = _app()
    db, first, _other = _seeded(tmp_path)
    frame = wx.Frame(None)
    try:
        panel = _panel(frame, db)
        _started(panel, first, "a/one", "only one")
    finally:
        frame.Destroy()
        app.ProcessPendingEvents()

    spoken: list[str] = []
    dialog = ConversationsDialog(None, db, speak=spoken.append)
    try:
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
        dialog.listbox.SetSelection(0)
        going = dialog.selected()
        assert going is not None
        dialog.on_delete(wx.CommandEvent())

        assert db.list_conversations() == []
        assert spoken == [f"Deleted {going.title}."]
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_clear_all_deletes_every_conversation_and_says_how_many(tmp_path, monkeypatch):
    app = _app()
    db, first, _other = _seeded(tmp_path)
    frame = wx.Frame(None)
    try:
        panel = _panel(frame, db)
        _started(panel, first, "a/one", "first one")
        panel.current_conversation_id = None
        _started(panel, first, "a/one", "second one")
    finally:
        frame.Destroy()
        app.ProcessPendingEvents()

    spoken: list[str] = []
    dialog = ConversationsDialog(None, db, speak=spoken.append)
    try:
        dialog.filter_box.SetValue("second")  # the filter narrows the list, not Clear All
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
        dialog.on_clear_all(wx.CommandEvent())

        assert db.list_conversations() == []
        with db.connect() as conn:
            assert conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 0
        assert spoken == ["Deleted 2 conversations."]
        assert not dialog.clear_all_button.IsEnabled()
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_clear_all_keeps_everything_when_not_confirmed(tmp_path, monkeypatch):
    app = _app()
    db, first, _other = _seeded(tmp_path)
    frame = wx.Frame(None)
    try:
        _started(_panel(frame, db), first, "a/one", "kept")
    finally:
        frame.Destroy()
        app.ProcessPendingEvents()

    dialog = ConversationsDialog(None, db)
    try:
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.NO)
        dialog.on_clear_all(wx.CommandEvent())
        assert [each.title for each in db.list_conversations()] == ["kept"]
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_a_message_after_its_conversation_was_deleted_starts_a_new_one(tmp_path):
    app = _app()
    db, first, _other = _seeded(tmp_path)
    frame = wx.Frame(None)
    try:
        panel = _panel(frame, db)
        _started(panel, first, "a/one", "before")
        gone = panel.current_conversation_id
        db.delete_all_conversations()
        _started(panel, first, "a/one", "after")
        assert panel.current_conversation_id not in (None, gone)
        assert [each.title for each in db.list_conversations()] == ["after"]
    finally:
        frame.Destroy()
        app.ProcessPendingEvents()


def test_a_restored_database_starts_the_open_chat_afresh(tmp_path: Path) -> None:
    """Its number can belong to another conversation in the restored database."""
    app = _app()
    frame = wx.Frame(None)
    try:
        db, first, _other = _seeded(tmp_path)
        panel = _panel(frame, db)
        old = _started(panel, first, "a/one", "before the restore")
        panel.message_input.SetValue("not sent yet")
        (tmp_path / "chat.sqlite3").unlink()
        fresh = Database(tmp_path / "chat.sqlite3")
        account = Account(name="Restored", provider="openrouter", base_url="https://r")
        fresh.save_account(account)
        theirs = Conversation(title="Theirs", account_id=account.id)
        assert fresh.create_conversation(theirs) == old
        panel.database_replaced()
        assert panel.current_conversation_id is None
        assert [item.name for item in panel.accounts] == ["Restored"]
        assert panel.message_input.GetValue() == "not sent yet"
        assert _started(panel, account, "a/one", "after") != old
    finally:
        frame.Destroy()
        app.ProcessPendingEvents()


def test_a_once_only_notice_is_given_once_for_each_conversation(frame, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from accessible_ai.models import GenerationSettings, StreamEvent
    from accessible_ai.ui import chat_panel

    db, account, _other = _seeded(tmp_path)
    panel = _panel(frame, db)
    notice = StreamEvent("status", "No thinking.", metadata={"once": "thinking_off"})
    panel.generation_service = SimpleNamespace(generate=lambda *a, **k: iter([notice]))
    given: list[tuple] = []
    monkeypatch.setattr(panel, "_report_generation_status", lambda *args: given.append(args))
    monkeypatch.setattr(panel, "_generation_finished", lambda error: given.append(("end", error)))
    monkeypatch.setattr(chat_panel, "_NOTICES_GIVEN", set())
    monkeypatch.setattr(chat_panel.wx, "CallAfter", lambda call, *args: call(*args))
    # Run the worker in place, so each turn is over before the next.
    monkeypatch.setattr(
        chat_panel.threading,
        "Thread",
        lambda target, daemon: SimpleNamespace(start=target),
    )
    for conversation in (1, 1, 2):
        panel.current_conversation_id = conversation
        panel._start_generation(
            account, "a/one", GenerationSettings("a/one", []), regenerating=False
        )
    shown = ("No thinking.", True, False)
    assert given == [shown, ("end", None), ("end", None), shown, ("end", None)]
