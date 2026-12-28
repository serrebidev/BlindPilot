# SPDX-License-Identifier: MIT
"""BrynifyHost dispatch against a fake backend and a fake Brynify client."""

from __future__ import annotations

import base64
import threading
import time

import pytest

from brynify import BrynifyResult
from brynify_host import BrynifyHost
from remote_protocol import HostView


class FakeBackend:
    def __init__(self):
        self.messages = [
            {"id": 1, "role": "user", "content": "hello"},
            {"id": 2, "role": "assistant", "content": "hi there"},
        ]
        self.stream = ""
        self.sent = []
        self.answered = []
        self.stopped = []
        self.deleted = []
        self.newed = None

    def conversations(self):
        return [{"id": "c1", "title": "Chat one", "running": bool(self.stream)}]

    def view(self, conversation):
        if conversation != "c1":
            return None, "That conversation is not open here."
        return HostView(
            title="Chat one",
            folder="/work",
            messages=list(self.messages),
            text=self.stream,
            running=bool(self.stream),
        ), None

    def send(self, conversation, text, attachments):
        self.sent.append((conversation, text, attachments))
        return True, False, ""

    def stop(self, conversation):
        self.stopped.append(conversation)
        return True

    def answer(self, conversation, payload):
        self.answered.append((conversation, payload))
        return ""

    def message_text(self, conversation, message_id):
        for message in self.messages:
            if message["id"] == message_id:
                return message["content"]
        return None

    def new_conversation(self, data):
        self.newed = data
        return "c2", ""

    def models(self, data):
        return {"backends": ["claude"]}

    def set_conversation(self, conversation, data):
        return ""

    def edit_conversation(self, conversation, data):
        return ""

    def delete_conversation(self, conversation):
        self.deleted.append(conversation)
        return True

    def account(self, conversation):
        return {"account": "someone@example.com", "credits": "plenty"}

    def assistant_name(self, conversation, message_id):
        return "Claude"


class FakeClient:
    def __init__(self):
        self.queue = []
        self.replies = {}
        self.signed_out_next = False
        self._lock = threading.Lock()

    def push(self, request):
        with self._lock:
            self.queue.append(request)

    def inbox(self, wait, cancel=None):
        if self.signed_out_next:
            return BrynifyResult(status=401, error="expired")
        deadline = time.monotonic() + min(wait, 2)
        while True:
            with self._lock:
                if self.queue:
                    batch, self.queue = self.queue, []
                    return BrynifyResult(ok=True, status=200, data={"requests": batch})
            if cancel is not None and cancel.is_set():
                return BrynifyResult(error="Cancelled")
            if time.monotonic() >= deadline:
                return BrynifyResult(ok=True, status=200, data={"requests": []})
            time.sleep(0.02)

    def reply(self, request_id, data, ok=True, error="", cancel=None):
        with self._lock:
            self.replies[request_id] = (ok, data, error)
        return BrynifyResult(ok=True, status=200, data={})


@pytest.fixture()
def rig(tmp_path):
    backend = FakeBackend()
    client = FakeClient()
    statuses = []
    host = BrynifyHost(
        client,
        backend,
        tmp_path / "uploads",
        on_status=statuses.append,
        device_name="This PC",
    )
    host.start()
    yield backend, client, host, statuses
    host.stop()
    host.join(timeout=10)


def _wait_reply(client, request_id, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if request_id in client.replies:
            return client.replies[request_id]
        time.sleep(0.02)
    raise AssertionError(f"no reply for {request_id}")


def test_list_replies_with_conversations(rig):
    _backend, client, _host, _statuses = rig
    client.push({"id": "r1", "action": "blindpilot.list", "data": {}})
    ok, data, _error = _wait_reply(client, "r1")
    assert ok
    assert data["conversations"][0]["id"] == "c1"


def test_view_access_cannot_send(rig):
    backend, client, _host, _st = rig
    client.push(
        {
            "id": "r1",
            "action": "blindpilot.send",
            "access": "view",
            "data": {"conversation": "c1", "text": "sneaky"},
        }
    )
    ok, _data, error = _wait_reply(client, "r1")
    assert not ok
    assert "Control" in error
    assert backend.sent == []


def test_unknown_action_is_refused(rig):
    _backend, client, _host, _st = rig
    client.push({"id": "r1", "action": "blindpilot.explode", "data": {}})
    ok, _data, error = _wait_reply(client, "r1")
    assert not ok
    assert "does not know" in error


def test_watch_replies_immediately_when_changed(rig):
    _backend, client, _host, _st = rig
    client.push(
        {
            "id": "r1",
            "action": "blindpilot.watch",
            "data": {
                "conversation": "c1",
                "from": {"rev": "", "messages": 0, "stream": 0},
                "wait": 5,
            },
        }
    )
    ok, data, _error = _wait_reply(client, "r1")
    assert ok
    assert data["messageCount"] == 2


def test_quiet_watch_is_held_then_released_on_change(rig):
    backend, client, _host, _st = rig
    # Learn the current rev with a plain watch first.
    client.push(
        {
            "id": "seed",
            "action": "blindpilot.watch",
            "data": {"conversation": "c1", "from": {}, "wait": 0},
        }
    )
    _ok, seed, _e = _wait_reply(client, "seed")
    client.push(
        {
            "id": "held",
            "action": "blindpilot.watch",
            "data": {
                "conversation": "c1",
                "from": {"rev": seed["rev"], "messages": 2, "stream": 0},
                "wait": 20,
            },
        }
    )
    time.sleep(0.4)
    assert "held" not in client.replies  # still held, nothing changed
    backend.stream = "arriving"
    ok, data, _error = _wait_reply(client, "held")
    assert ok
    assert data.get("text") == "arriving"


def test_send_with_uploaded_attachment(rig):
    backend, client, _host, _st = rig
    upload_id = "a1b2c3d4e5f6a7b8"
    blob = base64.b64encode(b"piece-one-").decode()
    blob2 = base64.b64encode(b"piece-two").decode()
    client.push(
        {
            "id": "u1",
            "action": "blindpilot.upload",
            "data": {"upload": upload_id, "offset": 0, "size": 19, "data": blob},
        }
    )
    _wait_reply(client, "u1")
    client.push(
        {
            "id": "u2",
            "action": "blindpilot.upload",
            "data": {"upload": upload_id, "offset": 10, "size": 19, "data": blob2},
        }
    )
    _wait_reply(client, "u2")
    client.push(
        {
            "id": "s1",
            "action": "blindpilot.send",
            "data": {
                "conversation": "c1",
                "text": "see attached",
                "attachments": [{"upload": upload_id, "name": "note.txt"}],
            },
        }
    )
    ok, data, _error = _wait_reply(client, "s1")
    assert ok and data["sent"] is True
    assert backend.sent == [("c1", "see attached", [("note.txt", b"piece-one-piece-two")])]


def test_message_pieces_round_trip(rig):
    backend, client, _host, _st = rig
    backend.messages.append({"id": 3, "role": "assistant", "content": "z" * 90000})
    client.push(
        {
            "id": "m1",
            "action": "blindpilot.message",
            "data": {"conversation": "c1", "id": 3, "offset": 0},
        }
    )
    ok, data, _error = _wait_reply(client, "m1")
    assert ok and data["more"] is True
    client.push(
        {
            "id": "m2",
            "action": "blindpilot.message",
            "data": {"conversation": "c1", "id": 3, "offset": data["offset"]},
        }
    )
    ok2, data2, _e2 = _wait_reply(client, "m2")
    assert ok2 and data2["more"] is True
    assert len(data["text"].encode()) + len(data2["text"].encode()) == 81920


def test_stop_answer_new_delete_account(rig):
    backend, client, _host, _st = rig
    client.push({"id": "a", "action": "blindpilot.stop", "data": {"conversation": "c1"}})
    client.push(
        {
            "id": "b",
            "action": "blindpilot.answer",
            "data": {"conversation": "c1", "answers": [["x"]]},
        }
    )
    client.push({"id": "c", "action": "blindpilot.new", "data": {"title": "Fresh"}})
    client.push({"id": "d", "action": "blindpilot.delete", "data": {"conversation": "c1"}})
    client.push({"id": "e", "action": "blindpilot.account", "data": {"conversation": "c1"}})
    assert _wait_reply(client, "a")[1]["stopped"] is True
    assert _wait_reply(client, "b")[1]["answered"] is True
    assert _wait_reply(client, "c")[1]["conversation"] == "c2"
    assert _wait_reply(client, "d")[1]["deleted"] is True
    assert _wait_reply(client, "e")[1]["credits"] == "plenty"
    assert backend.answered[0][1]["answers"] == [["x"]]


def test_signed_out_inbox_stops_listening(rig):
    _backend, client, host, statuses = rig
    client.signed_out_next = True
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and host.is_alive():
        time.sleep(0.02)
    assert not host.is_alive()
    assert any("expired" in s for s in statuses)


def test_a_held_watch_that_fails_does_not_stop_the_listening(rig):
    """The error ended the thread: nothing reached this computer until a restart."""
    backend, client, host, _statuses = rig
    watch = {"conversation": "c1", "from": {}, "wait": 0}
    client.push({"id": "seed", "action": "blindpilot.watch", "data": watch})
    _ok, seed, _error = _wait_reply(client, "seed")
    frm = {"rev": seed["rev"], "messages": 2, "stream": 0}
    client.push(
        {"id": "held", "action": "blindpilot.watch", "data": {**watch, "from": frm, "wait": 20}}
    )
    time.sleep(0.4)
    works = backend.view

    def broken(_conversation):
        raise RuntimeError("the tab closed")

    backend.view = broken
    ok, _data, error = _wait_reply(client, "held")
    assert not ok and "the tab closed" in error
    backend.view = works
    client.push({"id": "again", "action": "blindpilot.watch", "data": watch})
    assert _wait_reply(client, "again")[0]
    assert host.is_alive()


def test_reject_oversized_upload_before_writing(rig):
    _backend, client, _host, _st = rig
    client.push(
        {
            "id": "large",
            "action": "blindpilot.upload",
            "data": {"upload": "a1b2c3d4e5f6a7b8", "size": 21 * 1024 * 1024, "data": "YQ=="},
        }
    )
    ok, _, error = _wait_reply(client, "large")
    assert not ok and "20 MB" in error
