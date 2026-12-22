# SPDX-License-Identifier: MIT
"""RemoteConversation: watch replies merged into a local model."""

from __future__ import annotations

import pytest

from brynify_controller import RemoteConversation, parse_conversations, parse_devices
from remote_protocol import HostView, WatchFrom, build_watch_reply


def _msg(mid, role="assistant", content="hi"):
    return {"id": mid, "role": role, "content": content}


def _view(messages, **overrides):
    view = HostView(title="T", folder="/w", messages=messages, text="", running=False)
    for key, value in overrides.items():
        setattr(view, key, value)
    return view.as_of()


def test_first_watch_fills_the_model():
    remote = RemoteConversation("c1")
    reply = build_watch_reply(
        _view([_msg(1, "user", "hello"), _msg(2, content="answer")]), WatchFrom()
    )
    remote.apply_watch(reply)
    assert remote.title == "T"
    assert [m["content"] for m in remote.messages] == ["hello", "answer"]
    assert remote.next_from().messages == 2
    assert remote.next_from().rev == reply["rev"]


def test_appended_messages_stitch_without_duplication():
    remote = RemoteConversation("c1")
    v1 = _view([_msg(1, "user", "one")])
    remote.apply_watch(build_watch_reply(v1, WatchFrom()))
    v2 = _view([_msg(1, "user", "one"), _msg(2, content="two")])
    remote.apply_watch(build_watch_reply(v2, remote.next_from()))
    assert [m["content"] for m in remote.messages] == ["one", "two"]


def test_shrunk_conversation_replaces_the_model():
    remote = RemoteConversation("c1")
    remote.apply_watch(build_watch_reply(_view([_msg(1), _msg(2), _msg(3)]), WatchFrom()))
    assert len(remote.messages) == 3
    remote.apply_watch(build_watch_reply(_view([_msg(1, content="only")]), remote.next_from()))
    assert [m["content"] for m in remote.messages] == ["only"]


def test_full_stream_replaces_and_tail_appends_by_bytes():
    remote = RemoteConversation("c1")
    big = "é" * 30000
    view = _view([], text=big, running=True)
    first = build_watch_reply(view, WatchFrom())
    remote.apply_watch(first)
    assert remote.stream_text == first["text"]
    reply = first
    for _ in range(10):
        if not reply.get("hasMore"):
            break
        reply = build_watch_reply(view, remote.next_from())
        remote.apply_watch(reply)
    assert not reply.get("hasMore")
    assert remote.stream_text == big


def test_landed_message_clears_the_stream():
    remote = RemoteConversation("c1")
    remote.apply_watch(build_watch_reply(_view([], text="partial", running=True), WatchFrom()))
    assert remote.stream_text == "partial"
    done = _view([_msg(1, content="partial")], text="", running=False)
    remote.apply_watch(build_watch_reply(done, remote.next_from()))
    assert remote.stream_text == ""
    assert remote.messages[0]["content"] == "partial"


def test_prompt_round_and_clearing():
    remote = RemoteConversation("c1")
    waiting = _view([], prompt={"kind": "question", "questions": []})
    remote.apply_watch(build_watch_reply(waiting, WatchFrom()))
    assert remote.prompt is not None
    assert remote.prompt_round == 1
    answered = _view([])
    remote.apply_watch(build_watch_reply(answered, remote.next_from()))
    assert remote.prompt is None


def test_parse_helpers_tolerate_bad_shapes():
    assert parse_conversations(None) == []
    assert parse_conversations({"conversations": [{"id": 3, "title": "x"}, "junk"]}) == [
        {"id": "3", "title": "x", "folder": "", "running": False}
    ]
    assert parse_devices({"devices": [{"device_id": "d", "name": "PC", "online": True}]}) == [
        {
            "id": "d",
            "name": "PC",
            "platform": "",
            "online": True,
            "this_device": False,
            "shared": False,
            "owner": "",
            "access": "",
        }
    ]
    assert parse_devices({}) == []


@pytest.mark.parametrize("reply", [None, {}, {"messages": "nope"}, []])
def test_apply_watch_tolerates_junk(reply):
    remote = RemoteConversation("c1")
    remote.apply_watch(reply)  # must not raise
    assert remote.messages == []
