"""Topics keep separate questions apart, and favorites find a message again."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import blindpilot_app as app
import favorites
import topics
from markdown_rows import parse_response
from task_list import TaskList

wx = pytest.importorskip("wx")


def _panel(**extra):
    panel = SimpleNamespace(
        tab_title="Support mail",
        _rows=[],
        _displayed=[],
        _turns=[],
        _session_id="one",
        _session_backend=app.BACKEND_CLAUDE,
        _pending_messages=[],
        _search_term="",
        task_list=TaskList(),
        decisions=[],
        dropped=[],
        said=[],
        running=False,
    )
    panel._run_in_progress = lambda: panel.running
    panel._drop_held_backends = lambda: panel.dropped.append(panel._session_id)
    panel._forget_subagents = lambda: None
    panel._forget_codex_conversation_account = lambda: None
    panel._refresh_list = lambda: setattr(panel, "_displayed", list(panel._rows))
    panel._announce = lambda text, **_k: panel.said.append(text)
    panel._selected_row = lambda: getattr(panel, "at", 0)
    panel._focus_row = lambda index: setattr(panel, "at", index)
    vars(panel).update(extra)
    return panel


def _exchange(panel, number, prompt, answer):
    panel._turns.append(app.Turn(prompt, answer, response_number=number))
    panel._rows.append(app.Row("you", f"You: {prompt}", prompt, number))
    panel._rows.extend(parse_response(answer, number))
    panel._refresh_list()


def test_a_new_topic_is_a_new_conversation_and_the_old_rows_stay():
    panel = _panel()
    _exchange(panel, 1, "Where is the log?", "In the folder.")
    first_turns = panel._turns
    topic = topics.start(panel, "Billing")
    assert panel._session_id is None and panel._turns == [] and panel.dropped == ["one"]
    assert topic.title == "Topic 2: Billing"
    assert [row.label for row in panel._rows if row.kind == topics.KIND] == [
        "Topic 1: Support mail",
        "Topic 2: Billing",
    ]
    assert any(row.payload == "Where is the log?" for row in panel._rows)
    panel._session_id = "two"
    _exchange(panel, 2, "How much?", "Ten.")
    topics.go_back_to(panel, topics.topics(panel)[0])
    assert panel._session_id == "one" and panel._turns is first_turns
    assert panel._rows[-1].label == "Topic 1: Support mail, continued"
    billing = next(t for t in topics.topics(panel) if t.number == 2)
    assert billing.session_id == "two" and [t.prompt for t in billing.turns] == ["How much?"]
    _exchange(panel, 3, "And now?", "Still there.")
    said = [
        row.payload for row in topics.rows_of(panel, topics.current(panel)) if row.kind == "you"
    ]
    assert said == ["Where is the log?", "And now?"]


def test_a_topic_nothing_was_sent_to_leaves_no_trace():
    panel = _panel()
    _exchange(panel, 1, "Hi", "Hello.")
    topics.start(panel, "Oops")
    topics.go_back_to(panel, topics.topics(panel)[0])
    assert [topic.number for topic in topics.topics(panel)] == [1]
    assert panel._session_id == "one"
    assert [row.label for row in panel._rows if row.kind == topics.KIND] == [
        "Topic 1: Support mail"
    ]


def test_topics_end_with_the_conversation_that_held_them():
    panel = _panel()
    _exchange(panel, 1, "Hi", "Hello.")
    topics.start(panel, "Billing")
    panel._rows = []
    assert topics.topics(panel) == [] and topics.current(panel) is None


def test_a_running_or_queued_message_keeps_its_topic():
    panel = _panel(running=True)
    assert topics.why_not(panel).startswith("Error")
    panel.running = False
    panel._pending_messages = [("later", [], "claude")]
    assert "queued" in topics.why_not(panel)


def test_rename_and_stepping():
    panel = _panel()
    _exchange(panel, 1, "Hi", "Hello.")
    second = topics.start(panel, "Billing")
    topics.rename(panel, second, "Invoices")
    assert panel._rows[-1].label == "Topic 2: Invoices"
    panel.at = 1
    assert topics.step(panel, 1) == len(panel._rows) - 1
    assert topics.step(panel, -1) == 0
    panel.at = 0
    assert topics.step(panel, -1) is None


def test_a_favorite_is_the_whole_message_and_goes_back_to_its_topic():
    panel = _panel()
    _exchange(panel, 1, "Hi", "# Steps\n\nOne.\n\n```sh\nls\n```")
    code = next(row for row in panel._rows if row.kind == "code")
    item = app.SessionPanel._favorite_item(panel, code)
    assert item["text"].startswith("# Steps") and "ls" in item["text"]
    assert item["session"] == "one" and item["who"] == "Claude Code"
    topics.start(panel, "Billing")
    assert app.SessionPanel._favorite_item(panel, code)["session"] == "one"
    kept, added = favorites.toggled([], item)
    assert added and favorites.toggled(kept, item) == ([], False)
    app.SessionPanel.focus_message(panel, item)
    assert panel._rows[panel.at].kind == "header"


def test_damaged_favorites_are_left_out():
    assert favorites.read({}) == [] == favorites.read({favorites.CONFIG_KEY: "x"})
    good = {"text": "a", "session": "s"}
    assert favorites.read({favorites.CONFIG_KEY: [3, {"text": 1}, good]}) == [good]


def test_the_favorites_window_copies_removes_and_chooses(wx_app):
    items = [
        {"text": "Run:\n\n```sh\nls\n```", "session": "s", "title": "T", "who": "Codex", "at": 1},
        {"text": "Plain", "session": "s", "title": "T", "who": "You", "at": 1},
    ]
    copied, saved, said = [], [], []
    dialog = favorites.FavoritesDialog(
        None,
        items,
        save=lambda kept: saved.append(kept) or True,
        copy=lambda text: copied.append(text) or True,
        announce=said.append,
    )
    try:
        assert dialog.text.GetValue().startswith("Run:") and dialog.code.IsEnabled()
        dialog._copy_code()
        assert copied == ["ls\n"]
        dialog._remove()
        assert saved == [[items[1]]] and said[-1] == "Removed from favorites"
        assert dialog.text.GetValue() == "Plain" and not dialog.code.IsEnabled()
        dialog.EndModal = lambda code: setattr(dialog, "ended", code)
        dialog._go()
        assert dialog.chosen is items[1] and dialog.ended == wx.ID_OK
    finally:
        dialog.Destroy()


def test_status_says_how_much_came_from_the_cache():
    panel = _panel(selected_backend=lambda: app.BACKEND_CLAUDE)
    owner = app.SessionPanel._context_owner(panel)
    panel._cache_seen = (owner, (950, 50, 1000))
    assert app.SessionPanel._cache_lines(panel) == [
        "Cache: 95% of the last request was read from the cache, 5% written to it"
    ]
    panel._session_id = "another"
    assert app.SessionPanel._cache_lines(panel) == []
