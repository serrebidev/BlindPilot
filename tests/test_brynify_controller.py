# SPDX-License-Identifier: MIT
"""RemoteConversation: watch replies merged into a local model."""

from __future__ import annotations

import json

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


def test_a_turn_that_ends_without_a_message_still_stops_and_clears():
    remote = RemoteConversation("c1")
    asked = _msg(1, "user", "go")
    for text, running in (("", True), ("partial", True), ("", False)):
        reply = build_watch_reply(_view([asked], text=text, running=running), remote.next_from())
        remote.apply_watch(reply)
        assert (remote.stream_text, remote.running) == (text, running)


def test_a_waiting_prompt_is_quiet_until_another_is_asked():
    from brynify_host import BrynifyHost

    remote = RemoteConversation("c1")
    prompt = {"kind": "question", "questions": []}
    waiting = _view([], prompt=prompt)
    remote.apply_watch(build_watch_reply(waiting, WatchFrom()))
    again = build_watch_reply(waiting, remote.next_from())
    assert BrynifyHost._is_quiet(again, remote.next_from())
    next_one = _view([], prompt=prompt, prompt_round=2)
    assert not BrynifyHost._is_quiet(
        build_watch_reply(next_one, remote.next_from()), remote.next_from()
    )


def test_long_reasoning_still_fits_the_servers_limit():
    view = _view([_msg(1, "user", "hello")], reasoning="r" * 200_000, text="answer", running=True)
    reply = build_watch_reply(view, WatchFrom(messages=1))
    assert len(json.dumps(reply)) < 64 * 1024
    assert reply["text"] == "answer"


def test_an_answer_regenerated_in_place_replaces_the_old_one():
    # The count stays the same, so only the content says it changed.
    remote = RemoteConversation("c1")
    old = [_msg(1, "user", "question"), _msg(2, content="old answer")]
    remote.apply_watch(build_watch_reply(_view(old), WatchFrom()))
    streaming = _view(old, text="new answer", running=True)
    remote.apply_watch(build_watch_reply(streaming, remote.next_from()))
    assert remote.stream_text == "new answer"

    new = [_msg(1, "user", "question"), _msg(2, content="new answer")]
    remote.apply_watch(build_watch_reply(_view(new), remote.next_from()))
    assert [m["content"] for m in remote.messages] == ["question", "new answer"]
    assert remote.stream_text == ""


def test_an_edit_early_in_a_long_conversation_arrives_in_pages():
    remote = RemoteConversation("c1")
    messages = [_msg(i, content=f"{i} " + "x" * 9000) for i in range(1, 13)]

    def catch_up(view):
        for _ in range(10):
            reply = build_watch_reply(view, WatchFrom.from_json(remote.next_from().to_json()))
            remote.apply_watch(reply)
            if not reply["hasMore"]:
                return
        raise AssertionError("never caught up")

    catch_up(_view(messages))
    messages[0] = _msg(1, content="edited")
    catch_up(_view(messages))
    assert [m["content"] for m in remote.messages] == [m["content"] for m in messages]
    quiet = build_watch_reply(_view(messages), remote.next_from())
    assert "messages" not in quiet


def test_an_older_controller_is_not_sent_everything_again():
    view = _view([_msg(1), _msg(2)])
    assert "messages" not in build_watch_reply(view, WatchFrom(messages=2))
