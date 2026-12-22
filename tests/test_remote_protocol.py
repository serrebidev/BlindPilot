# SPDX-License-Identifier: MIT
"""remote_protocol: watch replies, budgets, questions, whole-message pieces."""

from __future__ import annotations

import json

import questions
from remote_protocol import (
    ACTION_LIST,
    ACTION_SEND,
    HostView,
    WatchFrom,
    allowed,
    build_watch_reply,
    message_from_json,
    message_to_json,
    questions_from_json,
    questions_to_json,
    text_chunk,
)


def _msg(mid, role="assistant", content="hi", **extra):
    return {"id": mid, "role": role, "content": content, **extra}


def test_view_access_is_read_only():
    assert allowed("view", ACTION_LIST)
    assert allowed("view", "blindpilot.watch")
    assert allowed("view", "blindpilot.message")
    assert not allowed("view", ACTION_SEND)
    assert allowed("control", ACTION_SEND)
    assert allowed("owner", ACTION_SEND)


def test_message_json_cuts_to_budget_and_flags_it():
    entry = message_to_json(_msg(1, content="x" * 20000))
    assert len(entry["content"].encode()) == 12 * 1024
    assert entry["cut"] is True


def test_tool_messages_get_the_smaller_cap():
    entry = message_to_json(_msg(1, role="tool", content="y" * 10000))
    assert len(entry["content"].encode()) == 3 * 1024


def test_full_message_is_not_cut():
    entry = message_to_json(_msg(1, content="z" * 50000), full=True)
    assert len(entry["content"]) == 50000
    assert entry["cut"] is False


def test_message_round_trip():
    entry = message_to_json(_msg(3, content="hello", name="Claude", state="done"))
    back = message_from_json(entry)
    assert back["id"] == 3
    assert back["content"] == "hello"
    assert back["name"] == "Claude"
    assert back["state"] == "done"


def test_text_chunk_never_splits_a_character():
    text = "a" * 40959 + "é"  # the é straddles a 40 KiB boundary at CHUNK=40960
    first, offset, more = text_chunk(text, 0)
    assert more
    second, offset2, more2 = text_chunk(text, offset)
    assert not more2
    assert first + second == text
    assert offset2 == len(text.encode())


def test_questions_round_trip():
    items = [
        questions.Question(
            question="Which?",
            header="Pick",
            options=(questions.QuestionOption(label="One", description="d1"),),
            multi_select=True,
            id="q1",
        )
    ]
    back = questions_from_json({"questions": questions_to_json(items)})
    assert back == items


def _view(**overrides):
    view = HostView(
        title="T",
        folder="/work",
        model="m1",
        messages=[_msg(1, role="user", content="hello"), _msg(2, content="answer")],
        text="streaming…",
        running=True,
    )
    for key, value in overrides.items():
        setattr(view, key, value)
    return view.as_of()


def test_first_watch_carries_everything():
    reply = build_watch_reply(_view(), WatchFrom())
    assert reply["title"] == "T"
    assert [m["id"] for m in reply["messages"]] == [1, 2]
    assert reply["messageCount"] == 2
    assert reply["hasMore"] is False


def test_unchanged_watch_is_empty_but_keeps_running_state():
    view = _view()
    first = build_watch_reply(view, WatchFrom())
    again = build_watch_reply(
        view,
        WatchFrom.from_json({"rev": first["rev"], "messages": 2, "stream": 0, "promptRound": 0}),
    )
    assert "messages" not in again
    assert "title" not in again
    assert again["running"] is True


def test_new_message_only_sends_the_new_one():
    view = _view()
    view.messages.append(_msg(3, content="more"))
    view = view.as_of()
    reply = build_watch_reply(view, WatchFrom(messages=2))
    assert [m["id"] for m in reply["messages"]] == [3]


def test_stream_tail_advances_by_bytes():
    # 30,000 é = 60,000 UTF-8 bytes: over the reply budget, so the watch
    # carries a byte-counted tail instead of the whole text.
    view = _view(messages=[], text="é" * 30000, running=True)
    view = view.as_of()
    first = build_watch_reply(view, WatchFrom())
    assert "stream" in first
    assert first["hasMore"] is True
    second = build_watch_reply(view, WatchFrom(rev=first["rev"], stream=first["stream"]))
    joined = first["text"] + second["text"]
    assert joined == "é" * (len(first["text"]) + len(second["text"]))
    assert len(joined.encode()) == first["stream"] + len(second["text"].encode())


def test_prompt_round_names_the_prompt_not_the_watch():
    view = _view(prompt={"kind": "question", "questions": []})
    view = view.as_of()
    first = build_watch_reply(view, WatchFrom())
    assert first["promptRound"] == 1
    second = build_watch_reply(view, WatchFrom(rev=first["rev"], messages=2, prompt_round=1))
    assert second["promptRound"] == 1
    asked_again = _view(prompt={"kind": "question", "questions": []}, prompt_round=2)
    third = build_watch_reply(asked_again, WatchFrom(rev=first["rev"], prompt_round=1))
    assert third["promptRound"] == 2
    assert third["rev"] != first["rev"]


def test_shrunk_conversation_resends_from_the_start():
    view = _view(messages=[_msg(1, role="user", content="only")])
    view = view.as_of()
    reply = build_watch_reply(view, WatchFrom(messages=5))
    assert reply["messageCount"] == 1
    assert [m["id"] for m in reply["messages"]] == [1]


def test_reply_stays_under_the_server_budget():
    view = _view(
        messages=[_msg(i, content="x" * 5000) for i in range(1, 30)],
        text="stream " * 5000,
        running=True,
    )
    view = view.as_of()
    reply = build_watch_reply(view, WatchFrom())
    encoded = json.dumps(reply, ensure_ascii=False).encode()
    assert len(encoded) <= 64 * 1024
    assert reply["hasMore"] is True


def test_only_known_access_may_change_things():
    from remote_protocol import ACTION_LIST, ACTION_SEND, allowed

    assert allowed("owner", ACTION_SEND) and allowed("control", ACTION_SEND)
    assert allowed("view", ACTION_LIST) and not allowed("view", ACTION_SEND)
    assert not allowed("suspended", ACTION_SEND) and not allowed("suspended", ACTION_LIST)
