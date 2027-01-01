"""Chat answers: kept when cut short, heard by sentence, with sounds and titles."""

from __future__ import annotations

import pytest
import wx

import conversation_items
from accessible_ai.models import (
    MESSAGE_FAILED,
    MESSAGE_STOPPED,
    Account,
    Message,
    StreamEvent,
)
from accessible_ai.services.generation_service import GenerationService
from accessible_ai.services.model_service import ModelService
from accessible_ai.storage.credentials import CredentialStore
from accessible_ai.storage.database import Database
from accessible_ai.ui import chat_panel
from accessible_ai.ui.chat_panel import ChatPanel, _clean_title
from history_backup import export_interchange, import_interchange
from markdown_rows import split_for_speech, spoken_text


class _Sounds:
    """The calls a turn makes on the window's Earcons."""

    def __init__(self):
        self.calls: list[str] = []

    def play_send(self, backend=""):
        self.calls.append("send")

    def start_progress(self):
        self.calls.append("working")

    def stop_progress(self):
        self.calls.append("quiet")

    def play_received(self):
        self.calls.append("received")

    def play_error(self):
        self.calls.append("error")

    def play(self, cue):
        self.calls.append(cue)


@pytest.fixture
def chat(tmp_path, monkeypatch):
    app = wx.GetApp() or wx.App(False)
    frame = wx.Frame(None)
    db = Database(tmp_path / "chat.sqlite3")
    account = Account(
        name="Work", provider="openrouter", base_url="https://a", default_model="a/one"
    )
    db.save_account(account)
    db.replace_model_cache(int(account.id), ["a/one"])
    credentials = CredentialStore()
    spoken: list[str] = []
    panel = ChatPanel(
        frame,
        db,
        credentials,
        ModelService(db, credentials),
        GenerationService(credentials),
        lambda _text: None,
        spoken.append,
        earcons=_Sounds(),
    )
    panel.spoken = spoken
    monkeypatch.setattr(chat_panel.wx, "MessageBox", lambda *_a, **_k: wx.OK)
    monkeypatch.setattr(panel, "_response_announcements_allowed", lambda: True)
    # The turn is driven by hand, so no worker runs.
    monkeypatch.setattr(chat_panel.threading, "Thread", lambda **_k: _NoThread())
    yield panel
    panel.shutdown()
    frame.Destroy()
    app.ProcessPendingEvents()


class _NoThread:
    def start(self):
        pass


def _ask(panel, text="Question"):
    panel.message_input.SetValue(text)
    panel.on_send(None)
    return panel.current_conversation_id


# ----- a partial answer -----


def test_a_stopped_answer_is_saved_marked_and_sent_back_to_the_model(chat):
    key = _ask(chat)
    chat._append_assistant_text("Half an ans")
    chat.on_stop(None)
    chat._generation_finished(None)

    saved = chat.db.list_messages(key)[-1]
    assert (saved.role, saved.content, saved.status) == (
        "assistant",
        "Half an ans",
        MESSAGE_STOPPED,
    )
    rows = [chat.history_list.GetString(i) for i in range(chat.history_list.GetCount())]
    assert "Assistant, stopped: Half an ans" in rows
    settings = chat._generation_settings(chat.selected_account(), "a/one")
    assert settings.messages[-1] == {"role": "assistant", "content": "Half an ans"}
    chat.open_conversation(key)
    assert chat.history_list.GetString(1) == "Assistant, stopped: Half an ans"


def test_a_failed_answer_is_kept_and_regenerating_it_clears_the_mark(chat):
    key = _ask(chat)
    chat._append_assistant_text("Half")
    chat._generation_finished(RuntimeError("line dropped"))
    assert chat.db.list_messages(key)[-1].status == MESSAGE_FAILED

    chat.on_regenerate(None)
    chat._append_assistant_text("Whole")
    chat._generation_finished(None)
    messages = chat.db.list_messages(key)
    assert [(m.content, m.status) for m in messages] == [("Question", ""), ("Whole", "")]


@pytest.mark.parametrize("stop", [True, False])
def test_a_regeneration_cut_short_keeps_the_old_answer(chat, stop):
    key = _ask(chat)
    chat._append_assistant_text("Old")
    chat._generation_finished(None)
    chat.on_regenerate(None)
    chat._append_assistant_text("Ne")
    if stop:
        chat.on_stop(None)
    chat._generation_finished(None if stop else RuntimeError("no"))
    assert [(m.content, m.status) for m in chat.db.list_messages(key)][1:] == [("Old", "")]


def test_only_thinking_saves_nothing(chat):
    key = _ask(chat)
    chat._append_assistant_reasoning("weighing it")
    chat.on_stop(None)
    chat._generation_finished(None)
    assert [m.role for m in chat.db.list_messages(key)] == ["user"]


def test_closing_the_tab_keeps_what_arrived(chat):
    key = _ask(chat)
    chat._append_assistant_text("Half")
    chat.shutdown()
    chat.shutdown()
    assert [m.status for m in chat.db.list_messages(key)] == ["", MESSAGE_STOPPED]
    assert chat._earcons.calls == ["send", "working", "quiet"]


def test_the_mark_survives_a_branch_a_compaction_and_an_export(chat):
    key = _ask(chat)
    chat._append_assistant_text("Half")
    chat.on_stop(None)
    chat._generation_finished(None)
    last = chat.db.last_message(key).id
    copies = [
        chat.db.branch_conversation(key, last, "b"),
        chat.db.compact_conversation(key, 2, "s", "c"),
        import_interchange(export_interchange(key, chat.db), chat.db).conversation_id,
    ]
    for copy in copies:
        assert chat.db.list_messages(copy)[-1].status == MESSAGE_STOPPED


# ----- sounds -----


@pytest.mark.parametrize(
    "end, heard",
    [
        ("done", ["send", "working", "received"]),
        ("error", ["send", "working", "quiet", "error"]),
        ("stop", ["send", "working", "quiet", "quiet", "stopped"]),
    ],
)
def test_each_end_of_a_turn_has_its_sound(chat, end, heard):
    _ask(chat)
    chat._append_assistant_text("Answer")
    if end == "stop":
        chat.on_stop(None)
    # Breaking off the connection can raise; that is still a stop.
    chat._generation_finished(None if end == "done" else RuntimeError("closed"))
    assert chat._earcons.calls == heard


# ----- code blocks -----


def test_copying_a_code_block_leaves_the_prose_out(chat, monkeypatch):
    copied: list[str] = []
    monkeypatch.setattr(chat, "_copy_text", lambda text: copied.append(text) or True)
    _ask(chat)
    chat._append_assistant_text("Run it:\n```sh\nls -l\n```\nThen stop.")
    chat._generation_finished(None)
    chat.history_list.SetSelection(1)
    chat.on_copy_code_block(None)
    assert copied == ["ls -l\n"]
    assert chat.spoken[-1] == "Code block copied"
    chat.history_list.SetSelection(0)
    chat.on_copy_code_block(None)
    assert copied == ["ls -l\n"]
    assert chat.spoken[-1] == "This message has no code blocks."


def test_several_code_blocks_are_chosen_from(chat, monkeypatch):
    offered: list[list[str]] = []

    class _Pick:
        def __init__(self, _parent, _message, _title, choices):
            offered.append(choices)

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            pass

        def ShowModal(self):
            return wx.ID_OK

        def GetSelection(self):
            return 1

    monkeypatch.setattr(conversation_items.wx, "SingleChoiceDialog", _Pick)
    # The second fence is never closed.
    blocks = conversation_items.collect_items([("", "```\none\n```\n\n```\ntwo")], "code")
    assert conversation_items.choose_code_block(chat, blocks) == "two"
    assert offered == [["1. one", "2. two"]]


# ----- speech -----


def test_live_speech_waits_for_the_end_of_a_sentence(chat):
    chat._append_assistant_text("The **first** one. The sec")
    chat._flush_response_announcement()
    assert chat.spoken == ["The first one."]
    chat._append_assistant_text("ond `one`")
    chat._flush_response_announcement()
    assert chat.spoken == ["The first one."]
    chat._flush_response_announcement(finished=True)
    assert chat.spoken[-1] == "The second one."


def test_a_long_answer_is_spoken_whole(chat):
    text = " ".join(f"This is sentence number {n}." for n in range(500))
    chat._append_assistant_text(text)
    chat._flush_response_announcement(finished=True)
    assert " ".join(chat.spoken) == text


def test_speech_that_comes_back_starts_at_a_sentence(chat, monkeypatch):
    monkeypatch.setattr(chat, "_response_announcements_allowed", lambda: False)
    chat._append_assistant_text("Unheard. Half a ")
    chat._flush_response_announcement()
    monkeypatch.setattr(chat, "_response_announcements_allowed", lambda: True)
    chat._append_assistant_text("sentence. ")
    chat._flush_response_announcement()
    assert chat.spoken == ["Half a sentence."]


SAMPLE = """# Plan

Use **bold words. Even two** and `a.b c`. See [the page. It helps](https://a.b/c) now.
Version 1.5 works, e.g. here, and snake_case stays.

1. First item. With more.
2. Second item
    - nested one
    - nested two

```py
x = 1.
# not a heading. Really

y = 2
```

| a | b |
|---|---|
| One. Two | 3 |

Last words"""


@pytest.mark.parametrize("step", [1, 3, 7, 50])
def test_streamed_speech_says_what_the_whole_answer_would(chat, step):
    for start in range(0, len(SAMPLE), step):
        chat._append_assistant_text(SAMPLE[start : start + step])
        chat._flush_response_announcement()
    chat._flush_response_announcement(finished=True)
    assert " ".join(chat.spoken) == spoken_text(SAMPLE)


def test_an_open_code_block_waits_to_its_end():
    text = "Look.\n```\na. b\n\nc"
    assert split_for_speech(text) == ("Look.\n", "```\na. b\n\nc")
    assert split_for_speech(text + "\n```\n")[1] == ""


# ----- titles -----


@pytest.mark.parametrize(
    "said, title",
    [
        ('"Title: Baking bread."', "Baking bread"),
        ("**Baking\nbread**", "Baking bread"),
        ("x" * 200, ""),
        ("", ""),
    ],
)
def test_a_title_is_cleaned(said, title):
    assert _clean_title(said) == title


@pytest.fixture
def titles(chat, monkeypatch):
    """Run the title request in line, answering with `reply`."""
    asked: list = []
    state = {"reply": "Baking bread."}

    def generate(_self, _account, settings, _cancel, tool_executor=None):
        asked.append(settings)
        if isinstance(state["reply"], Exception):
            raise state["reply"]
        yield StreamEvent("text", state["reply"])

    monkeypatch.setattr(GenerationService, "generate", generate)
    chat._title_tasks._dispatch = lambda run, *args: run(*args)
    chat._title_tasks._start_worker = lambda work: work()
    chat.auto_title = lambda: True
    return asked, state


def _answered(chat):
    key = _ask(chat, "How do I bake bread at home?")
    chat._append_assistant_text("Mix flour.")
    return key


def test_the_first_good_reply_gives_a_title_once(chat, titles):
    asked, _state = titles
    key = _answered(chat)
    said = list(chat.spoken)
    chat._generation_finished(None)
    assert chat.db.get_conversation(key).title == chat.tab_title == "Baking bread"
    assert [line for line in chat.spoken if line not in said] == ["Mix flour."]
    assert asked[0].tools_disabled
    _ask(chat, "More")
    chat._append_assistant_text("Sure")
    chat._generation_finished(None)
    assert len(asked) == 1


def test_no_title_is_asked_for_by_default(chat, titles):
    asked, _state = titles
    chat.auto_title = lambda: False
    key = _answered(chat)
    chat._generation_finished(None)
    assert not asked
    assert chat.db.get_conversation(key).title == "How do I bake bread at home?"


def test_a_name_given_by_hand_stays(chat, titles):
    key = _answered(chat)
    chat.db.rename_conversation(key, "Mine")
    chat._generation_finished(None)
    assert chat.db.get_conversation(key).title == "Mine"


def test_a_title_that_fails_says_nothing(chat, titles):
    _asked, state = titles
    state["reply"] = RuntimeError("no credit")
    key = _answered(chat)
    chat._generation_finished(None)
    assert chat.db.get_conversation(key).title == "How do I bake bread at home?"
    assert chat.spoken == ["Mix flour."]


def test_an_old_database_gains_the_status_column(tmp_path):
    db = Database(tmp_path / "old.sqlite3")
    with db.connect() as conn:
        conn.execute("ALTER TABLE messages DROP COLUMN status")
        conn.execute("INSERT INTO conversations (title) VALUES ('old')")
        conn.execute(
            "INSERT INTO messages (conversation_id, role, content) VALUES (1, 'user', 'x')"
        )
    assert Database(db.path).list_messages(1)[0].status == ""
    assert Message().status == ""


def test_usage_describes_the_answer_even_when_the_selected_model_changes(chat):
    key = _ask(chat)
    chat._append_assistant_text("Answer")
    chat._keep_usage(
        {
            "context_tokens": 123,
            "context_window": 1000,
            "input_tokens": 100,
            "output_tokens": 23,
            "cost_usd": 0.003,
            "elapsed_seconds": 1.4,
        }
    )
    chat._generation_finished(None)
    chat.open_conversation(key)
    event = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
    event.SetKeyCode(ord("I"))
    event.SetControlDown(True)
    chat.on_char_hook(event)
    assert "123 of 1000 tokens, 12 percent" in chat.spoken[-1]
    assert "Cost in USD: 0.003" in chat.spoken[-1]
    assert "Input tokens: 100" in chat.spoken[-1]
    assert chat_panel._usage_text({}) == ""
    assert "USD" not in chat_panel._usage_text({"output_tokens": 0})


def test_compaction_uses_cached_size_and_survives_reopening(chat, monkeypatch):
    answers = iter([80, 12000, 50])
    monkeypatch.setattr(wx, "GetNumberFromUser", lambda *_: next(answers))
    chat._ask_threshold(10000)
    assert chat._context_threshold == 8000
    key = _ask(chat)
    chat._append_assistant_text("Answer")
    chat._generation_finished(None)
    chat._forget_conversation()
    chat.open_conversation(key)
    assert chat._context_threshold == 8000
    monkeypatch.setattr(chat._compaction_tasks, "start", lambda work, done: done(work(), ""))
    chat._ask_threshold(None)
    chat.open_conversation(key)
    assert chat._context_threshold == 6000
    chat._save_compaction(0, True)
    chat.open_conversation(key)
    assert chat._auto_compact and chat._context_threshold == 0


def test_search_matches_details_and_preserves_model_id(chat):
    account = chat.selected_account()
    model = "vendor/model"
    label = chat_panel.describe_model(
        account,
        model,
        {
            "vision": True,
            "tools": False,
            "context_window": 200000,
            "prompt_per_million": 0,
            "efforts": ["low"],
        },
    )
    assert "USD per million input tokens: 0" in label and "No tools" in label
    with chat_panel.ModelPicker(chat, [("a", "a"), (model, label)], "a") as picker:
        assert picker.selected_model() == "a"
        picker.query.SetValue("IMAGES 200000")
        assert picker.selected_model() == model
        picker.query.SetValue("missing")
        assert picker.selected_model() == "" and not picker.FindWindow(wx.ID_OK).IsEnabled()


def test_effort_controls_next_request_without_modifying_profile(chat, monkeypatch):
    account = chat.selected_account()
    details = {"efforts": ["low", "high"]}
    assert chat_panel.available_efforts(account, "a/one", details) == ("low", "high")
    assert not chat_panel.available_efforts(account, "a/one", {})
    chat.db.replace_model_cache(account.id, ["a/one"], details={"a/one": details})

    def pick(dialog):
        dialog.SetSelection(2)
        return wx.ID_OK

    monkeypatch.setattr(wx.SingleChoiceDialog, "ShowModal", pick)
    chat._pick_effort(account, "a/one", details)
    assert "High" in chat.spoken[-1]
    _ask(chat)
    assert chat._generation_settings(account, "a/one").reasoning["effort"] == "high"
    chat._forget_conversation()
    assert not chat._efforts
