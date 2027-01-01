"""Bound work on growing replies without losing full-text review or message identity."""

from __future__ import annotations

import pytest
import wx

import blindpilot_app as app
from accessible_ai.models import Account, Conversation, Message
from accessible_ai.providers.chat_completions import ChatCompletionsProvider
from accessible_ai.providers.factory import create_provider
from accessible_ai.storage.credentials import CredentialStore
from accessible_ai.ui.accounts import BUILTIN_PROVIDER_NOTES, PROVIDER_ORDER
from accessible_ai.ui.chat_panel import _read_attachments
from doubles import panel_stub
from test_chat_conversations import _panel, _seeded
from test_reading_while_streaming import _ListBox, _rows


@pytest.fixture
def chat(tmp_path):
    application = wx.GetApp() or wx.App(False)
    frame = wx.Frame(None)
    db, _, _ = _seeded(tmp_path)
    panel = _panel(frame, db)
    yield panel
    panel.shutdown()
    frame.Destroy()
    application.ProcessPendingEvents()


def test_large_row_has_a_short_name_but_search_and_copy_reach_the_end(monkeypatch):
    monkeypatch.setattr(app.SETTINGS, "text_view", False)
    text = "sample " * 20000 + "unique tail"
    panel = panel_stub(_rows=_rows(text), responses=_ListBox())
    panel._search_term = "unique tail"
    app.SessionPanel._refresh_list(panel)
    assert len(panel.responses.labels[0]) < 1100
    assert "Enter" in panel.responses.labels[0]
    assert panel._displayed[0].payload == text
    copied = []
    monkeypatch.setattr(app, "_copy_to_clipboard", lambda value: copied.append(value) or True)
    panel._copy_message = app.SessionPanel._copy_message
    app.SessionPanel._copy_row(panel, 0)
    assert copied == [text]


def test_streaming_does_not_visit_previous_rows_even_when_searching(monkeypatch):
    monkeypatch.setattr(app.SETTINGS, "text_view", False)
    panel = panel_stub(_rows=_rows("first", "hidden"), responses=_ListBox())
    panel._search_term = "first"
    app.SessionPanel._refresh_list(panel)
    calls = []
    search = app._search_key
    monkeypatch.setattr(app, "_search_key", lambda row: calls.append(row.label) or search(row))
    panel._rows.extend(_rows("first again", "other"))
    app.SessionPanel._refresh_list(panel, append_only=True)
    assert calls == ["first again", "other"]
    assert panel.responses.labels == ["first", "first again"]
    panel._search_term = ""
    app.SessionPanel._refresh_list(panel, append_only=True)
    assert panel.responses.labels == ["first", "hidden", "first again", "other"]


def test_large_unfinished_fence_is_checked_geometrically_and_flushed_whole(monkeypatch):
    panel = panel_stub()
    checked = []
    scan = app._last_block_start
    monkeypatch.setattr(
        app, "_last_block_start", lambda text: checked.append(len(text)) or scan(text)
    )
    panel._stream_answer_rows("```python\n", 1, "Agent")
    for _ in range(500):
        panel._stream_answer_rows("print('hello world')\n", 1, "Agent")
    panel._stream_answer_rows("```\n\nAfter.", 1, "Agent")
    panel._flush_live_answer()
    assert len(checked) < 110
    assert panel._rows[0].payload.count("hello world") == 500
    assert panel._rows[-1].payload == "After."


class _NamedListBox(_ListBox):
    """The responses list stub with the name a screen reader is given."""

    def __init__(self, labels=(), selection=-1):
        super().__init__(labels, selection)
        self._name = "Responses"

    def SetName(self, name):
        self._name = name

    def GetName(self):
        return self._name


def test_switching_message_groups_keeps_the_responses_name(monkeypatch):
    monkeypatch.setattr(app.SETTINGS, "text_view", False)
    panel = panel_stub(responses=_NamedListBox(), _row_view=0)
    app.SessionPanel._switch_row_view(panel, 1)
    # The switch itself announces the group; the control keeps its name,
    # so focus landing on it later announces the same control as always.
    assert panel.announced[-1].startswith("Conversation")
    assert panel.responses.GetName() == "Responses"
    app.SessionPanel._switch_row_view(panel, -1)
    assert panel.responses.GetName() == "Responses"


def test_switching_history_groups_keeps_the_history_name(chat):
    chat._replace_history_entries([Message(role="user", content="Question")])
    assert chat.history_list.GetName() == "History"
    chat._switch_history_view(1)
    assert chat.history_list.GetName() == "History"
    chat._switch_history_view(-1)
    assert chat.history_list.GetName() == "History"


def test_chat_defers_hidden_transcript_and_preserves_filtered_message_indices(chat):
    question = Message(role="user", content="Question")
    answer = Message(role="assistant", content="")
    chat._replace_history_entries([question, answer])
    chat._switch_history_view(2)
    chat._insert_history_entry_before_response(Message(role="status", content="Working"))
    assert chat._selected_history_entry() == (2, answer)
    text = "word " * 8000
    chat._append_assistant_text(text)
    chat._append_assistant_text("end")
    assert chat.transcript.GetLastPosition() == 0
    assert len(chat.history_list.GetString(0)) < 1100
    assert answer.content == text + "end"
    chat._set_history_view("text")
    assert chat.transcript.GetValue() == text + "end"
    chat._set_history_view("list")
    chat._switch_history_view(1)
    assert chat._selected_history_entry() == (0, question)
    chat._switch_history_view(1)
    assert chat._selected_history_entry() is None


def test_pin_and_rename_survive_reopening_without_changing_messages(chat):
    db = chat.db
    first = db.create_conversation(Conversation(title="First"))
    second = db.create_conversation(Conversation(title="Second"))
    db.add_message(Message(conversation_id=first, role="user", content="Original"))
    db.pin_conversation(first, True)
    db.rename_conversation(first, "Renamed")
    assert [(row.title, row.pinned) for row in db.list_conversations()] == [
        ("Renamed", True),
        ("Second", False),
    ]
    assert db.list_messages(first)[0].content == "Original"
    db.pin_conversation(first, False)
    assert db.get_conversation(second).title == "Second"
    with pytest.raises(ValueError):
        db.rename_conversation(first, " ")


def test_attachment_loader_checks_actual_bytes_and_skips_duplicates(tmp_path):
    one = tmp_path / "one.txt"
    two = tmp_path / "two.txt"
    one.write_bytes(b"abc")
    two.write_bytes(b"def")
    entries, errors = _read_attachments([str(one), str(one), str(two)], set(), 5)
    assert [entry.data for entry in entries] == [b"abc"]
    assert len(errors) == 1 and "two.txt" in errors[0]


@pytest.mark.parametrize(
    "provider,host",
    [
        ("groq", "api.groq.com/openai"),
        ("xai", "api.x.ai"),
        ("mistral", "api.mistral.ai"),
        ("ollama_cloud", "ollama.com"),
    ],
)
def test_chat_accounts_use_only_their_builtin_address(provider, host):
    account = Account(id=1, name="Test", provider=provider, base_url="https://old.example")
    assert provider in PROVIDER_ORDER and provider in BUILTIN_PROVIDER_NOTES
    assert isinstance(create_provider(account, CredentialStore()), ChatCompletionsProvider)
    assert account.base_url == f"https://{host}/v1"


def test_quota_only_uses_successful_usage_reports(monkeypatch):
    import google_backend

    monkeypatch.setattr(
        google_backend,
        "_probe",
        lambda *args: (0, '{"status":"SUCCESS","response":"Weekly Limit Remaining 80%"}'),
    )
    assert google_backend.antigravity_quota_lines("agy") == ["Quota: Weekly Limit Remaining 80%"]
    monkeypatch.setattr(google_backend, "_probe", lambda *args: (1, "unavailable"))
    assert google_backend.antigravity_quota_lines("agy") == []


def test_chat_speech_modes_speak_all_of_a_long_answer_or_none_of_it(chat, monkeypatch):
    spoken = []
    monkeypatch.setattr(chat, "_response_announcements_allowed", lambda: True)
    chat._speak = spoken.append
    chat._queue_response_announcement("x" * 50000)
    chat._flush_response_announcement()
    assert spoken == []  # no sentence has ended yet
    chat._flush_response_announcement(finished=True)
    assert spoken == ["x" * 50000 + "."]
    chat._set_speech_mode("Off")
    chat._queue_response_announcement("quiet")
    chat._flush_response_announcement(finished=True)
    assert len(spoken) == 1


def test_chat_followups_keep_order_and_preserve_draft(chat, monkeypatch):
    account = chat.selected_account()
    model = chat.model_combo.GetStringSelection()
    chat._ensure_conversation("question", account, model)
    chat.generating = True
    for text in ("one", "two", "three"):
        chat.message_input.SetValue(text)
        chat.on_send(None)
    chat.message_input.SetValue("draft")
    chat._return_followups(last_only=True)
    sent = []
    monkeypatch.setattr(chat, "_start_generation", lambda *a, **kw: sent.append(True))
    chat.assistant_buffer = "answer"
    chat._generation_finished(None)
    assert sent == [True]
    assert chat.db.last_message(chat.current_conversation_id).content == "one"
    assert chat.message_input.GetValue() == "three\n\ndraft"
    chat.model_combo.SetSelection(1)
    chat._send_next_followup()
    assert chat.message_input.GetValue() == "two\n\nthree\n\ndraft"
    assert sent == [True]


def test_chat_delete_is_scoped_and_removes_attachments(chat):
    from accessible_ai.models import MessageAttachment

    db = chat.db
    first = db.create_conversation(Conversation(title="A"))
    other = db.create_conversation(Conversation(title="B"))
    ids = [
        db.add_message(
            Message(
                conversation_id=c,
                role="user",
                content=str(i),
                attachments=[MessageAttachment(filename="a", data=b"a")],
            )
        )
        for i, c in enumerate((first, first, other, first))
    ]
    with pytest.raises(ValueError):
        db.delete_message(first, ids[2], following=True)
    db.delete_message(first, ids[0], following=False)
    assert [m.id for m in db.list_messages(first)] == [ids[1], ids[3]]
    db.delete_message(first, ids[1], following=True)
    assert not db.list_messages(first)
    assert db.list_messages(other)[0].attachments[0].data == b"a"
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) FROM message_attachments").fetchone()[0] == 1


def test_percentage_compaction_and_list_times(chat, monkeypatch):
    from session_history import message_time

    chat._context_threshold = 100
    chat.history_entries = [Message(content="a" * 49) for _ in range(8)]
    assert not chat._should_compact()
    chat.current_system_prompt = "a" * 8
    assert chat._should_compact()
    chat.history_entries.pop()
    assert not chat._should_compact()
    row = _rows("test")[0]
    assert not message_time(0, "relative")
    monkeypatch.setattr(app.SETTINGS, "message_times", "relative")
    assert app._list_row(row).label.endswith("just now")
    chat.message_times = "absolute"
    assert chat._history_list_label(chat.history_entries[0]).endswith(
        message_time(chat.history_entries[0].timestamp, "absolute")
    )
