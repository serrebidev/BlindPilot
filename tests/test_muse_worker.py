"""The Muse worker driven against a scripted MSP host, frame by frame.

Muse's host protocol is line-delimited JSON-RPC with server notifications for
everything that streams, so the whole turn lifecycle can be replayed from a
script without a Muse install.

The fake transport here is registered in ``test_transport_contract``: a fake
whose ``receive`` lies about the connection state is precisely the shape that
once hid two cross-platform defects (PR #30), so this one is held to the same
contract the real ``StdioTransport`` answers to.
"""

from __future__ import annotations

import json
import threading

import pytest

import muse_worker
from backend_workers import worker_type
from muse_worker import MuseWorker


class _ScriptedMuseTransport:
    """Replays a canned MSP conversation and records everything sent to it.

    ``receive`` hands the script back one frame at a time and answers ``None``
    once it has run out, with ``connected()`` going False with it -- a finite
    stream, like a real pipe whose child has exited.
    """

    def __init__(self, frames: list[dict] | None = None, stays_open: bool = False) -> None:
        self._frames = list(frames or [])
        # ``stays_open`` models a host that is alive and listening without
        # streaming anything -- the state a live `muse serve` is in while a
        # turn runs. The contract sweep builds the default, finite shape.
        self.stays_open = stays_open
        self.sent: list[dict] = []
        self.closed = False

    def start(self) -> None:
        return None

    def send(self, message: dict) -> bool:
        if self.closed:
            return False
        self.sent.append(message)
        return True

    def receive(self, timeout: float) -> dict | None:  # noqa: ARG002 - interface
        if self._frames:
            return self._frames.pop(0)
        return None

    def connected(self) -> bool:
        return not self.closed and (self.stays_open or bool(self._frames))

    def failure_detail(self) -> str:
        return "scripted transport ended"

    def close(self) -> None:
        self.closed = True

    def sent_with_method(self, method: str) -> list[dict]:
        return [m for m in self.sent if m.get("method") == method]


class _Recorder:
    """One turn's callbacks, the way the window wires them."""

    def __init__(self) -> None:
        self.activity: list[tuple[str, str]] = []
        self.completed: list[str] = []
        self.failures: list[str] = []
        self.sessions: list[str] = []
        self.started = 0
        self.done = 0

    def callbacks(self) -> dict:
        return {
            "on_session": self.sessions.append,
            "on_started": self._started,
            "on_activity": lambda kind, text: self.activity.append((kind, text)),
            "on_complete": self.completed.append,
            "on_failed": self.failures.append,
            "on_done": self._done,
        }

    def _started(self) -> None:
        self.started += 1

    def _done(self) -> None:
        self.done += 1

    def said(self, kind: str) -> list[str]:
        return [text for kind_seen, text in self.activity if kind_seen == kind]


def _init_reply(request_id: int) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "result": {}}


def _run(worker: MuseWorker, timeout: float = 10.0) -> None:
    """Drive the turn on its own thread, as the window does."""
    thread = threading.Thread(target=worker.run, daemon=True)
    thread.start()
    thread.join(timeout)
    assert not thread.is_alive(), "the turn never ended"


def _with_script(monkeypatch, frames: list[dict]) -> _ScriptedMuseTransport:
    """Point the worker at a scripted host and hand the fake back for asserts."""
    transport = _ScriptedMuseTransport(frames)
    monkeypatch.setattr(muse_worker, "_muse_transport", lambda _cwd, **_kw: transport)
    return transport


# --------------------------------------------------------------------------
# The turn lifecycle
# --------------------------------------------------------------------------


def test_a_full_turn_streams_the_answer_and_completes(monkeypatch):
    frames = [
        _init_reply(101),
        {"jsonrpc": "2.0", "id": 102, "result": {"session": {"sessionId": "sess-1"}}},
        {"jsonrpc": "2.0", "id": 103, "result": {"turnId": "turn-1"}},
        {
            "jsonrpc": "2.0",
            "method": "item/delta",
            "params": {"itemId": "a1", "field": "text", "delta": "Hello there."},
        },
        {"jsonrpc": "2.0", "method": "turn/completed", "params": {"terminal": "completed"}},
    ]
    transport = _with_script(monkeypatch, frames)
    recorder = _Recorder()
    worker = MuseWorker("say hello", None, ".", "bypassPermissions", **recorder.callbacks())

    _run(worker)

    assert recorder.completed == ["Hello there."]
    assert recorder.sessions == ["sess-1"]
    assert recorder.started == 1
    assert recorder.failures == []
    assert recorder.done == 1
    assert "Hello there." in recorder.said("assistant")
    started = transport.sent_with_method("turn/start")
    assert started and started[0]["params"]["input"][0]["text"] == "say hello"


def test_provider_402_fails_instead_of_waiting_for_muses_retry_backoff(monkeypatch):
    transport = _with_script(
        monkeypatch,
        [
            _init_reply(101),
            {
                "jsonrpc": "2.0",
                "id": 102,
                "result": {"session": {"sessionId": "sess-1", "path": "/sessions/sess-1.jsonl"}},
            },
            {"jsonrpc": "2.0", "id": 103, "result": {"turnId": "turn-1"}},
        ],
    )
    # The actual MSP host stays open while it retries its provider request.
    # Its session log is the only place the HTTP 402 is published.
    transport.stays_open = True
    monkeypatch.setattr(
        muse_worker,
        "muse_session_access_error",
        lambda path: (
            "Muse Spark cannot answer because Meta refused this account (HTTP 402)."
            if path == "/sessions/sess-1.jsonl"
            else ""
        ),
    )
    recorder = _Recorder()
    worker = MuseWorker("say hello", None, ".", "default", **recorder.callbacks())

    _run(worker)

    assert recorder.failures == [
        "Muse Spark cannot answer because Meta refused this account (HTTP 402)."
    ]
    assert recorder.completed == []


def test_the_client_introduces_itself_with_a_protocol_valid_name(monkeypatch):
    # MSP validates clientInfo.name against ^[a-z0-9_]+$; a mixed-case display
    # name is answered invalidParams and the host never talks to this client.
    transport = _with_script(monkeypatch, [_init_reply(101)])
    recorder = _Recorder()
    worker = MuseWorker("x", None, ".", "default", **recorder.callbacks())

    _run(worker)

    initialize = transport.sent[0]
    assert initialize["method"] == "initialize"
    assert initialize["params"]["clientInfo"]["name"] == "blindpilot"


def test_only_bypass_starts_muse_without_its_shell_sandbox(monkeypatch):
    """The sandbox is fixed when `muse serve` starts, so bypass has to say so on
    its command line. Left on, a bypass turn's shell had no LAN and no Windows
    interop, and "adb connect" to a TV on the network failed every time."""
    monkeypatch.setattr(muse_worker, "muse_command", lambda: ["muse"])
    seen = {}
    monkeypatch.setattr(
        muse_worker,
        "StdioTransport",
        lambda cwd, argv, peer: seen.setdefault("argv", argv),
    )
    muse_worker._muse_transport("/w", unsandboxed=True)
    assert seen.pop("argv") == ["muse", "serve", "--disable-sandbox", "--trust-workspace"]
    muse_worker._muse_transport("/w")
    assert seen.pop("argv") == ["muse", "serve"]


def test_permission_modes_map_onto_the_protocol_vocabulary(monkeypatch):
    # The window's mode names are what the user picked from; what the wire
    # takes is MSP's own closed enum. The host seals its approval ceiling at
    # startup -- allowAll and onRequest are refused on a stock `muse serve`
    # (measured) -- so every asking mode starts promptUnmatched and bypass is
    # honoured by auto-approving client-side. Both sides are pinned here.
    cases = {
        "bypassPermissions": "promptUnmatched",
        "default": "promptUnmatched",
        "acceptEdits": "promptUnmatched",
        "dontAsk": "denyUnmatched",
    }
    for window_mode, protocol_mode in cases.items():
        transport = _with_script(
            monkeypatch,
            [
                _init_reply(101),
                {"jsonrpc": "2.0", "id": 102, "result": {"session": {"sessionId": "s"}}},
            ],
        )
        recorder = _Recorder()
        worker = MuseWorker("x", None, ".", window_mode, **recorder.callbacks())
        worker._transport = transport
        # The handshake hands out request id 101; without it the session/start
        # below would be answered by the wrong frame of the script.
        assert worker._handshake(), window_mode
        assert worker._ensure_session(), window_mode
        sent = transport.sent_with_method("session/start")[0]
        assert sent["params"]["approvalMode"] == protocol_mode, window_mode
        assert recorder.sessions == ["s"]


def test_streaming_frames_that_arrive_early_are_not_lost(monkeypatch):
    # An item streamed while the turn/start ack was still in flight is parked
    # by _request and played by the turn loop afterwards. Dropping it would
    # silently clip the start of the answer.
    frames = [
        _init_reply(101),
        {"jsonrpc": "2.0", "id": 102, "result": {"session": {"sessionId": "sess-1"}}},
        # Ahead of the ack on purpose.
        {
            "jsonrpc": "2.0",
            "method": "item/delta",
            "params": {"itemId": "a1", "field": "text", "delta": "Hello there."},
        },
        {"jsonrpc": "2.0", "id": 103, "result": {"turnId": "turn-1"}},
        {"jsonrpc": "2.0", "method": "turn/completed", "params": {"terminal": "completed"}},
    ]
    _with_script(monkeypatch, frames)
    recorder = _Recorder()
    worker = MuseWorker("go", None, ".", "bypassPermissions", **recorder.callbacks())

    _run(worker)

    assert "Hello there." in recorder.said("assistant")
    assert recorder.completed == ["Hello there."]


def test_a_failed_turn_reports_what_the_server_said(monkeypatch):
    frames = [
        _init_reply(101),
        {"jsonrpc": "2.0", "id": 102, "result": {"session": {"sessionId": "sess-1"}}},
        {"jsonrpc": "2.0", "id": 103, "result": {"turnId": "turn-1"}},
        {
            "jsonrpc": "2.0",
            "method": "turn/completed",
            "params": {"terminal": "failed", "error": {"message": "quota exhausted"}},
        },
    ]
    _with_script(monkeypatch, frames)
    recorder = _Recorder()
    worker = MuseWorker("go", None, ".", "bypassPermissions", **recorder.callbacks())

    _run(worker)

    assert recorder.failures == ["quota exhausted"]
    assert recorder.completed == []


def test_a_cancelled_turn_says_so_instead_of_passing_for_an_answer(monkeypatch):
    frames = [
        _init_reply(101),
        {"jsonrpc": "2.0", "id": 102, "result": {"session": {"sessionId": "sess-1"}}},
        {"jsonrpc": "2.0", "id": 103, "result": {"turnId": "turn-1"}},
        {"jsonrpc": "2.0", "method": "turn/completed", "params": {"terminal": "cancelled"}},
    ]
    _with_script(monkeypatch, frames)
    recorder = _Recorder()
    worker = MuseWorker("go", None, ".", "bypassPermissions", **recorder.callbacks())

    _run(worker)

    assert recorder.completed == ["Stopped"]


def test_an_empty_prompt_is_refused_rather_than_sent():
    recorder = _Recorder()
    worker = MuseWorker("   ", None, ".", "bypassPermissions", **recorder.callbacks())
    worker._live_session = "sess-1"
    worker._transport = _ScriptedMuseTransport(stays_open=True)

    assert worker._start_turn() is False
    assert recorder.failures and "empty" in recorder.failures[0].lower()


def test_a_host_that_refuses_the_session_is_reported(monkeypatch):
    frames = [
        _init_reply(101),
        {"jsonrpc": "2.0", "id": 102, "error": {"code": -32602, "message": "invalid workspace"}},
    ]
    _with_script(monkeypatch, frames)
    recorder = _Recorder()
    worker = MuseWorker("go", None, ".", "bypassPermissions", **recorder.callbacks())

    _run(worker)

    assert recorder.failures == ["invalid workspace"]


# --------------------------------------------------------------------------
# Steering and cancelling
# --------------------------------------------------------------------------


def test_steering_sends_the_guidance_with_the_ids_that_name_the_turn():
    worker = MuseWorker("go", "sess-1", ".", "bypassPermissions", **_Recorder().callbacks())
    transport = _ScriptedMuseTransport(stays_open=True)
    worker._transport = transport
    worker._live_session = "sess-1"
    worker._turn_id = "turn-1"
    worker._accepting_input.set()

    assert worker.steer("also check the tests") is True
    sent = transport.sent_with_method("turn/steer")[0]
    assert sent["params"]["sessionId"] == "sess-1"
    assert sent["params"]["expectedTurnId"] == "turn-1"
    assert sent["params"]["commandId"]
    assert sent["params"]["input"][0]["text"] == "also check the tests"


def test_steering_is_refused_before_a_turn_exists():
    worker = MuseWorker("go", "sess-1", ".", "bypassPermissions", **_Recorder().callbacks())
    worker._transport = _ScriptedMuseTransport(stays_open=True)

    assert worker.steer("too early") is False


def test_cancelling_sends_the_interrupt_with_a_command_id():
    # turn/interrupt is the "user pressed stop" gesture on the priority lane;
    # turn/cancel is the plain lane. Both end the turn as cancelled (measured
    # 1.4.0, mid-stream and before the first token alike).
    worker = MuseWorker("go", "sess-1", ".", "bypassPermissions", **_Recorder().callbacks())
    transport = _ScriptedMuseTransport(stays_open=True)
    worker._transport = transport
    worker._live_session = "sess-1"
    worker._turn_id = "turn-1"
    worker._accepting_input.set()

    worker.cancel()

    sent = transport.sent_with_method("turn/interrupt")
    assert sent and sent[0]["params"]["turnId"] == "turn-1"
    assert sent[0]["params"]["commandId"]
    assert "retract" not in sent[0]["params"]
    assert worker.accepting_input() is False


# --------------------------------------------------------------------------
# Approvals and mid-run questions
# --------------------------------------------------------------------------


def _approval_choices() -> list[dict]:
    """The choices a real request carries: server ids, each naming its decision."""
    return [
        {"choiceId": "c-approve", "decision": "approved", "label": "Approve"},
        {
            "choiceId": "c-session",
            "decision": "approvedForSession",
            "label": "Approve for session",
        },
        {"choiceId": "c-deny", "decision": "denied", "label": "Deny"},
    ]


def _approval_turn(monkeypatch, params_extra: dict) -> _ScriptedMuseTransport:
    """A full turn whose one event is an approval request, wired in."""
    frames = [
        _init_reply(101),
        {"jsonrpc": "2.0", "id": 102, "result": {"session": {"sessionId": "sess-1"}}},
        {"jsonrpc": "2.0", "id": 103, "result": {"turnId": "turn-1"}},
        {
            "jsonrpc": "2.0",
            "method": "approval/requested",
            "params": {
                "approvalId": "ap-1",
                "sessionId": "sess-1",
                "toolName": "shell",
                "subject": {"command": "make all"},
                "currentRequirementId": {"stage": 1, "nonce": "k1"},
                **params_extra,
            },
        },
        {"jsonrpc": "2.0", "method": "turn/completed", "params": {"terminal": "completed"}},
    ]
    return _with_script(monkeypatch, frames)


def test_bypass_auto_approves_without_asking(monkeypatch):
    # The host refuses allowAll outright (the approval ceiling is sealed at
    # startup), so bypass is done here: every request is approved as it
    # arrives, and the question callback is never called.
    transport = _approval_turn(monkeypatch, {"availableChoices": _approval_choices()})
    asked: list = []
    worker = MuseWorker(
        "go",
        None,
        ".",
        "bypassPermissions",
        on_question=lambda questions: asked.append(questions) or [["Deny"]],
        **_Recorder().callbacks(),
    )

    _run(worker)

    decide = transport.sent_with_method("approval/decide")
    assert decide and decide[0]["params"]["choiceId"] == "c-approve"
    assert decide[0]["params"]["approvalId"] == "ap-1"
    assert asked == [], "bypass must never put the request in front of the person"


def test_a_cancel_arriving_during_an_approval_denies_it_rather_than_resuming_work(monkeypatch):
    transport = _approval_turn(monkeypatch, {"availableChoices": _approval_choices()})

    def cancel_then_answer(questions):
        worker.cancel()
        return [["Allow once"]]

    worker = MuseWorker(
        "go",
        None,
        ".",
        "default",
        on_question=cancel_then_answer,
        **_Recorder().callbacks(),
    )

    _run(worker)

    decide = transport.sent_with_method("approval/decide")
    assert decide and decide[0]["params"]["choiceId"] == "c-deny"


def test_command_ids_are_uuidv7():
    # Measured: session/start answers invalidParams for a v4 commandId
    # ("expected UUIDv7"), so a valid-looking id that is not v7 breaks every
    # session. The version nibble is what the host checks.
    import uuid as _uuid

    value = muse_worker._uuid()
    parsed = _uuid.UUID(value)
    assert parsed.version == 7, value


def test_an_approval_is_answered_with_the_choice_and_the_requirement_carried_through(monkeypatch):
    # currentRequirementId is the multi-stage race guard: a decision aimed at
    # one stage must never satisfy another, so it is passed through verbatim.
    # The choiceId is the server's own id (c-approve), not the decision string
    # -- the schema answers -32052 for an id that is not one of the current
    # availableChoices.
    requirement = {"stage": 2, "nonce": "abc"}
    transport = _approval_turn(
        monkeypatch,
        {
            "availableChoices": _approval_choices(),
            "currentRequirementId": requirement,
        },
    )
    worker = MuseWorker(
        "go",
        None,
        ".",
        "default",
        on_question=lambda questions: [["Approve"]],
        **_Recorder().callbacks(),
    )

    _run(worker)

    decide = transport.sent_with_method("approval/decide")
    assert decide and decide[0]["params"]["choiceId"] == "c-approve"
    assert decide[0]["params"]["approvalId"] == "ap-1"
    assert decide[0]["params"]["requirementId"] == requirement


def test_an_approval_nobody_is_here_to_answer_is_denied(monkeypatch):
    # Leaving the run wedged on an approval nobody can see is the one outcome
    # worse than refusing it.
    transport = _approval_turn(monkeypatch, {"availableChoices": _approval_choices()})
    worker = MuseWorker("go", None, ".", "default", **_Recorder().callbacks())

    _run(worker)

    decide = transport.sent_with_method("approval/decide")
    assert decide and decide[0]["params"]["choiceId"] == "c-deny"


def test_an_approval_for_the_session_maps_to_the_session_choice(monkeypatch):
    transport = _approval_turn(monkeypatch, {"availableChoices": _approval_choices()})
    worker = MuseWorker(
        "go",
        None,
        ".",
        "default",
        on_question=lambda questions: [["Approve for session"]],
        **_Recorder().callbacks(),
    )

    _run(worker)

    decide = transport.sent_with_method("approval/decide")
    assert decide and decide[0]["params"]["choiceId"] == "c-session"


def test_the_menu_is_the_servers_own_choices_and_reject_is_the_refusal(monkeypatch):
    # Measured on 1.3.0: a shell approval offers allow once, always allow in
    # this workspace, and reject ("abort") -- no session scope, no "denied".
    # A fixed menu sent choice ids the host does not have (-32052), so the
    # person picks from the server's labels, and a refusal falls to abort.
    choices = [
        {"choiceId": "allow_once", "decision": "approved", "label": "Allow once", "scope": "once"},
        {
            "choiceId": "allow_local_prefix",
            "decision": "approvedPolicyAmendment",
            "label": "Always allow in this workspace: make ...",
            "scope": "localPersistent",
        },
        {"choiceId": "abort", "decision": "abort", "label": "Reject", "scope": "once"},
    ]
    transport = _approval_turn(monkeypatch, {"availableChoices": choices})
    asked: list = []
    worker = MuseWorker(
        "go",
        None,
        ".",
        "default",
        on_question=lambda questions: asked.append(questions) or [["Something else"]],
        **_Recorder().callbacks(),
    )

    _run(worker)

    labels = [option.label for option in asked[0][0].options]
    assert labels == ["Allow once", "Always allow in this workspace: make ...", "Reject"]
    decide = transport.sent_with_method("approval/decide")
    assert decide and decide[0]["params"]["choiceId"] == "abort"


def test_fired_commands_carry_an_id_but_initialized_does_not(monkeypatch):
    # Measured on 1.3.0: an id-less approval/decide or turn/cancel is dropped
    # silently and the turn hangs; an initialized WITH an id is answered "Not
    # initialized" and every later request is refused.
    transport = _approval_turn(monkeypatch, {"availableChoices": _approval_choices()})
    worker = MuseWorker("go", None, ".", "bypassPermissions", **_Recorder().callbacks())

    _run(worker)

    assert "id" not in transport.sent_with_method("initialized")[0]
    assert "id" in transport.sent_with_method("approval/decide")[0]


def test_a_refused_fired_command_is_said_not_swallowed(monkeypatch):
    frames = [
        _init_reply(101),
        {"jsonrpc": "2.0", "id": 102, "result": {"session": {"sessionId": "sess-1"}}},
        {"jsonrpc": "2.0", "id": 103, "result": {"turnId": "turn-1"}},
        {"jsonrpc": "2.0", "id": 104, "error": {"code": -32052, "message": "bad choice"}},
        {"jsonrpc": "2.0", "method": "turn/completed", "params": {"terminal": "completed"}},
    ]
    _with_script(monkeypatch, frames)
    recorder = _Recorder()
    worker = MuseWorker("go", None, ".", "default", **recorder.callbacks())

    _run(worker)

    assert any("bad choice" in line for line in recorder.said("tool"))


def test_fired_commands_are_capped_when_the_server_never_answers():
    """A reply pops its own entry; an unanswered command never did.

    Every steer, approval and answer fired in one turn added an entry that
    only a reply could remove, so a host that stopped answering left one per
    command for the life of the turn.
    """
    transport = _ScriptedMuseTransport(stays_open=True)
    worker = MuseWorker("go", None, ".", "default", **_Recorder().callbacks())
    worker._transport = transport

    for _ in range(muse_worker._FIRED_KEEP + 5):
        assert worker._fire("turn/steer", {"commandId": "c"})

    assert len(worker._fired) == muse_worker._FIRED_KEEP


def test_an_internal_decide_failure_is_resent_once_with_the_same_command(monkeypatch):
    # Measured on 1.3.0 under load: approval/decide answered an internal
    # "durability fence" error though the decision was saved. A resend with
    # the same commandId gets the first result back, so it is retried, not said.
    transport = _approval_turn(monkeypatch, {"availableChoices": _approval_choices()})
    internal = {"code": -32603, "message": "fence", "data": {"kind": "internal"}}
    transport._frames[4:4] = [
        {"jsonrpc": "2.0", "id": 104, "error": internal},
        {"jsonrpc": "2.0", "id": 105, "error": internal},
    ]
    recorder = _Recorder()
    worker = MuseWorker("go", None, ".", "bypassPermissions", **recorder.callbacks())

    _run(worker)

    decides = transport.sent_with_method("approval/decide")
    assert len(decides) == 2
    assert decides[0]["params"] == decides[1]["params"]
    # The retry failed too, so that one is said.
    assert recorder.said("tool").count("Muse Code refused: fence (internal)") == 1


def test_the_reasoning_summary_is_thinking_not_the_answer(monkeypatch):
    # Measured on 1.3.0: a reasoning item streams on field "summary.0".
    # The deltas are held, and the whole reasoning is ONE thinking row when
    # the item completes: a row per delta was torn speech, and the
    # completing item then spoke the whole reasoning again.
    frames = [
        _init_reply(101),
        {"jsonrpc": "2.0", "id": 102, "result": {"session": {"sessionId": "sess-1"}}},
        {"jsonrpc": "2.0", "id": 103, "result": {"turnId": "turn-1"}},
        {
            "jsonrpc": "2.0",
            "method": "item/delta",
            "params": {"itemId": "r1", "field": "summary.0", "delta": "Checking "},
        },
        {
            "jsonrpc": "2.0",
            "method": "item/delta",
            "params": {"itemId": "r1", "field": "summary.1", "delta": "the maths."},
        },
        {
            "jsonrpc": "2.0",
            "method": "item/completed",
            "params": {
                "item": {"itemId": "r1", "kind": "reasoning", "text": "Checking the maths."}
            },
        },
        {
            "jsonrpc": "2.0",
            "method": "item/delta",
            "params": {"itemId": "a1", "field": "text", "delta": "No."},
        },
        {"jsonrpc": "2.0", "method": "turn/completed", "params": {"terminal": "completed"}},
    ]
    _with_script(monkeypatch, frames)
    recorder = _Recorder()
    worker = MuseWorker("go", None, ".", "bypassPermissions", **recorder.callbacks())

    _run(worker)

    # One row, the full text: none per delta, and the completion did not
    # speak it a second time.
    assert recorder.said("thinking") == ["Checking the maths."]
    assert recorder.completed == ["No."]


def test_a_completion_callback_that_raises_is_not_announced_as_a_failed_turn(monkeypatch):
    """_turn_completed settles the turn before on_complete, so a listener
    that raises on the finished answer is not the turn's failure."""
    frames = [
        _init_reply(101),
        {"jsonrpc": "2.0", "id": 102, "result": {"session": {"sessionId": "sess-1"}}},
        {"jsonrpc": "2.0", "id": 103, "result": {"turnId": "turn-1"}},
        {"jsonrpc": "2.0", "method": "turn/completed", "params": {"terminal": "completed"}},
    ]
    _with_script(monkeypatch, frames)
    completed: list[str] = []
    failures: list[str] = []

    def boom(text: str) -> None:
        completed.append(text)
        raise RuntimeError("the listener fell over")

    worker = MuseWorker(
        "go",
        None,
        ".",
        "bypassPermissions",
        on_session=lambda _sid: None,
        on_started=lambda: None,
        on_activity=lambda _kind, _text: None,
        on_complete=boom,
        on_failed=failures.append,
        on_done=lambda: None,
    )

    _run(worker)

    assert completed == ["Finished with nothing to say."]
    assert failures == []


def test_a_completed_message_is_not_spoken_twice_and_earlier_ones_are_kept(monkeypatch):
    # item/completed carries the whole message its deltas already streamed.
    # Resetting to it spoke every sentence again and dropped the turn's
    # earlier messages from the final answer.
    def message(item_id: str, text: str) -> list[dict]:
        return [
            {
                "jsonrpc": "2.0",
                "method": "item/started",
                "params": {"item": {"itemId": item_id, "kind": "agentMessage", "text": ""}},
            },
            {
                "jsonrpc": "2.0",
                "method": "item/delta",
                "params": {"itemId": item_id, "field": "text", "delta": text},
            },
            {
                "jsonrpc": "2.0",
                "method": "item/completed",
                "params": {
                    "item": {"itemId": item_id, "kind": "agentMessage", "text": text + "\n"}
                },
            },
        ]

    frames = [
        _init_reply(101),
        {"jsonrpc": "2.0", "id": 102, "result": {"session": {"sessionId": "sess-1"}}},
        {"jsonrpc": "2.0", "id": 103, "result": {"turnId": "turn-1"}},
        *message("a1", "Looking now."),
        *message("a2", "Found it."),
        {"jsonrpc": "2.0", "method": "turn/completed", "params": {"terminal": "completed"}},
    ]
    _with_script(monkeypatch, frames)
    recorder = _Recorder()
    worker = MuseWorker("go", None, ".", "bypassPermissions", **recorder.callbacks())

    _run(worker)

    spoken = [text.strip() for text in recorder.said("assistant") if text.strip()]
    assert spoken == ["Looking now.", "Found it."]
    assert recorder.completed == ["Looking now.\n\nFound it."]
    assert not any("agentMessage" in line for line in recorder.said("tool"))


def test_a_mid_run_question_is_answered_with_the_picked_label(monkeypatch):
    frames = [
        _init_reply(101),
        {"jsonrpc": "2.0", "id": 102, "result": {"session": {"sessionId": "sess-1"}}},
        {"jsonrpc": "2.0", "id": 103, "result": {"turnId": "turn-1"}},
        {
            "jsonrpc": "2.0",
            "method": "userInput/requested",
            "params": {
                "userInputId": "ui-1",
                "sessionId": "sess-1",
                "questions": [
                    {
                        "id": "q1",
                        "question": "Which database?",
                        "options": [{"label": "Postgres"}, {"label": "SQLite"}],
                        "selection": {"mode": "single"},
                    }
                ],
            },
        },
        {"jsonrpc": "2.0", "method": "turn/completed", "params": {"terminal": "completed"}},
    ]
    transport = _with_script(monkeypatch, frames)
    worker = MuseWorker(
        "go",
        None,
        ".",
        "bypassPermissions",
        on_question=lambda questions: [["SQLite"]],
        **_Recorder().callbacks(),
    )

    _run(worker)

    answer = transport.sent_with_method("userInput/answer")
    assert answer and answer[0]["params"]["answers"] == [
        {"questionId": "q1", "selectedLabel": "SQLite"}
    ]


def _question_turn(monkeypatch) -> _ScriptedMuseTransport:
    return _with_script(
        monkeypatch,
        [
            _init_reply(101),
            {"jsonrpc": "2.0", "id": 102, "result": {"session": {"sessionId": "sess-1"}}},
            {"jsonrpc": "2.0", "id": 103, "result": {"turnId": "turn-1"}},
            {
                "jsonrpc": "2.0",
                "method": "userInput/requested",
                "params": {
                    "userInputId": "ui-3",
                    "sessionId": "sess-1",
                    "questions": [
                        {
                            "id": "q1",
                            "question": "Which database?",
                            "options": [{"label": "Postgres"}, {"label": "SQLite"}],
                            "selection": {"mode": "single"},
                        }
                    ],
                },
            },
            {"jsonrpc": "2.0", "method": "turn/completed", "params": {"terminal": "completed"}},
        ],
    )


def test_a_request_from_the_host_gets_its_presentation_receipt(monkeypatch):
    # MSP: userInput/request is a must-answer request whose reply is an
    # empty receipt; the answer itself still goes as userInput/answer.
    transport = _question_turn(monkeypatch)
    request = {"jsonrpc": "2.0", "id": 1, "method": "userInput/request", "params": {}}
    transport._frames.insert(3, request)
    worker = MuseWorker(
        "go",
        None,
        ".",
        "bypassPermissions",
        on_question=lambda questions: [["SQLite"]],
        **_Recorder().callbacks(),
    )

    _run(worker)

    assert {"jsonrpc": "2.0", "id": 1, "result": {}} in transport.sent
    assert len(transport.sent_with_method("userInput/answer")) == 1


def test_a_typed_answer_goes_as_free_text_not_as_a_label(monkeypatch):
    # MSP rejects a selectedLabel that is not one of the options (-32057) and
    # keeps the prompt open, so a typed "Other" answer wedged the turn.
    transport = _question_turn(monkeypatch)
    worker = MuseWorker(
        "go",
        None,
        ".",
        "bypassPermissions",
        on_question=lambda questions: [["DuckDB, please"]],
        **_Recorder().callbacks(),
    )

    _run(worker)

    answer = transport.sent_with_method("userInput/answer")
    assert answer[0]["params"]["answers"] == [{"questionId": "q1", "freeText": "DuckDB, please"}]


def test_a_closed_question_dialog_cancels_rather_than_sending_a_blank(monkeypatch):
    # A blank answer is invalid to MSP and the prompt stays open, so closing
    # the dialog used to leave the turn waiting forever.
    transport = _question_turn(monkeypatch)
    worker = MuseWorker(
        "go",
        None,
        ".",
        "bypassPermissions",
        on_question=lambda questions: None,
        **_Recorder().callbacks(),
    )

    _run(worker)

    assert not transport.sent_with_method("userInput/answer")
    assert transport.sent_with_method("userInput/cancel")


def test_a_question_nobody_is_here_to_answer_is_cancelled_not_dropped(monkeypatch):
    frames = [
        _init_reply(101),
        {"jsonrpc": "2.0", "id": 102, "result": {"session": {"sessionId": "sess-1"}}},
        {"jsonrpc": "2.0", "id": 103, "result": {"turnId": "turn-1"}},
        {
            "jsonrpc": "2.0",
            "method": "userInput/requested",
            "params": {
                "userInputId": "ui-2",
                "sessionId": "sess-1",
                "questions": [{"id": "q1", "question": "Which?", "options": [{"label": "A"}]}],
            },
        },
        {"jsonrpc": "2.0", "method": "turn/completed", "params": {"terminal": "completed"}},
    ]
    transport = _with_script(monkeypatch, frames)
    worker = MuseWorker("go", None, ".", "bypassPermissions", **_Recorder().callbacks())

    _run(worker)

    assert transport.sent_with_method("userInput/cancel")


# --------------------------------------------------------------------------
# Compaction and replay
# --------------------------------------------------------------------------


def test_compaction_waits_for_the_summary_item(monkeypatch):
    # The ack is admission only; the summary lands as a compaction item on the
    # view stream afterwards.
    frames = [
        _init_reply(101),
        {"jsonrpc": "2.0", "id": 102, "result": {"session": {"sessionId": "sess-1"}}},
        {"jsonrpc": "2.0", "id": 103, "result": {}},
        {
            "jsonrpc": "2.0",
            "method": "item/completed",
            "params": {"item": {"kind": "compaction", "summary": "The conversation so far"}},
        },
    ]
    transport = _with_script(monkeypatch, frames)
    recorder = _Recorder()
    worker = MuseWorker("", None, ".", "bypassPermissions", compact=True, **recorder.callbacks())

    _run(worker)

    assert recorder.completed == ["Conversation compacted"]
    assert transport.sent_with_method("session/compact")


def test_a_resume_only_turn_replays_the_stored_transcript(monkeypatch):
    frames = [
        _init_reply(101),
        {
            "jsonrpc": "2.0",
            "id": 102,
            "result": {
                "session": {"sessionId": "sess-9"},
                "history": {
                    "items": [
                        {"kind": "userMessage", "text": "fix the bug"},
                        {"kind": "agentMessage", "text": "Fixed."},
                    ]
                },
            },
        },
    ]
    _with_script(monkeypatch, frames)
    recorder = _Recorder()
    worker = MuseWorker(
        "", "sess-9", ".", "bypassPermissions", resume_only=True, **recorder.callbacks()
    )

    _run(worker)

    assert ("you", "fix the bug") in recorder.activity
    assert ("assistant", "Fixed.") in recorder.activity
    assert recorder.completed == [""]
    assert recorder.sessions == ["sess-9"]


def _boom_worker(monkeypatch, frames, session=None, **kwargs):
    """Run a turn whose answer listener raises; return what the listeners saw."""
    _with_script(monkeypatch, frames)
    completed: list[str] = []
    failures: list[str] = []

    def boom(text: str) -> None:
        completed.append(text)
        raise RuntimeError("the listener fell over")

    worker = MuseWorker(
        "",
        session,
        ".",
        "bypassPermissions",
        on_session=lambda _sid: None,
        on_started=lambda: None,
        on_activity=lambda _k, _t: None,
        on_complete=boom,
        on_failed=failures.append,
        on_done=lambda: None,
        **kwargs,
    )
    _run(worker)
    return completed, failures


def test_a_compaction_summary_listener_that_raises_is_not_a_failed_turn(monkeypatch):
    """The summary settles compaction before it is announced; a listener that
    cannot take it is not the turn's failure."""
    frames = [
        _init_reply(101),
        {"jsonrpc": "2.0", "id": 102, "result": {"session": {"sessionId": "sess-1"}}},
        {"jsonrpc": "2.0", "id": 103, "result": {}},
        {
            "jsonrpc": "2.0",
            "method": "item/completed",
            "params": {"item": {"kind": "compaction", "summary": "The conversation so far"}},
        },
    ]

    completed, failures = _boom_worker(monkeypatch, frames, compact=True)

    assert completed == ["Conversation compacted"]
    assert failures == []


def test_a_compaction_turn_end_listener_that_raises_is_not_a_failed_turn(monkeypatch):
    frames = [
        _init_reply(101),
        {"jsonrpc": "2.0", "id": 102, "result": {"session": {"sessionId": "sess-1"}}},
        {"jsonrpc": "2.0", "id": 103, "result": {}},
        {"jsonrpc": "2.0", "method": "turn/completed", "params": {"terminal": "completed"}},
    ]

    completed, failures = _boom_worker(monkeypatch, frames, compact=True)

    assert completed == ["Conversation compacted"]
    assert failures == []


def test_a_compaction_that_ends_without_a_summary_still_settles_before_saying(monkeypatch):
    # The wait gives up when the host's stream ends; what it says then is
    # still a finished answer, not a turn whose failure the listener caused.
    frames = [
        _init_reply(101),
        {"jsonrpc": "2.0", "id": 102, "result": {"session": {"sessionId": "sess-1"}}},
        {"jsonrpc": "2.0", "id": 103, "result": {}},
    ]

    completed, failures = _boom_worker(monkeypatch, frames, compact=True)

    assert completed == ["Compaction accepted; the summary arrives with the next message."]
    assert failures == []


def test_a_replay_listener_that_raises_is_not_a_failed_turn(monkeypatch):
    frames = [
        _init_reply(101),
        {
            "jsonrpc": "2.0",
            "id": 102,
            "result": {
                "session": {"sessionId": "sess-9"},
                "history": {
                    "items": [
                        {"kind": "userMessage", "text": "fix the bug"},
                        {"kind": "agentMessage", "text": "Fixed."},
                    ]
                },
            },
        },
    ]

    completed, failures = _boom_worker(monkeypatch, frames, session="sess-9", resume_only=True)

    assert completed == [""]
    assert failures == []


def test_the_window_can_hold_the_muse_worker_like_any_other():
    assert worker_type("muse") is MuseWorker


# The contract harness sweeps this module for transport-shaped fakes; this one
# is registered in test_transport_contract.py with stream_ends=True.
def test_the_scripted_transport_ends_like_a_pipe():
    transport = _ScriptedMuseTransport([])
    transport.receive(0.001)
    assert transport.connected() is False


@pytest.mark.parametrize(
    ("worker_args", "expected"),
    [
        ({"compact": True}, True),
        ({"resume_only": True}, True),
        ({}, False),
    ],
    ids=["compact", "resume", "plain-turn"],
)
def test_turn_kinds_are_declared_up_front(worker_args, expected):
    """The flags the window passes reach the turn loop as its own vocabulary."""
    recorder = _Recorder()
    worker = MuseWorker("", None, ".", "bypassPermissions", **worker_args, **recorder.callbacks())
    if "compact" in worker_args:
        assert worker._compact is expected
    elif "resume_only" in worker_args:
        assert worker._resume_only is expected
    else:
        assert worker._compact is False and worker._resume_only is False


def test_each_stage_of_a_piped_command_is_answered_once(monkeypatch):
    # Measured on 1.3.0: `git status | head` is approved per stage. The
    # decide for stage 0 is not terminal; stage 1 arrives as approval/updated
    # with a new currentRequirementId. Ignoring it stalled the turn.
    def stage(method: str, index: int) -> dict:
        return {
            "jsonrpc": "2.0",
            "method": method,
            "params": {
                "approvalId": "ap-1",
                "sessionId": "sess-1",
                "subject": {"command": "git status | head"},
                "availableChoices": _approval_choices(),
                "currentRequirementId": {"approvalId": "ap-1", "sourceIndex": index},
            },
        }

    frames = [
        _init_reply(101),
        {"jsonrpc": "2.0", "id": 102, "result": {"session": {"sessionId": "sess-1"}}},
        {"jsonrpc": "2.0", "id": 103, "result": {"turnId": "turn-1"}},
        stage("approval/requested", 0),
        stage("approval/updated", 1),
        stage("approval/updated", 1),
        {"jsonrpc": "2.0", "method": "turn/completed", "params": {"terminal": "completed"}},
    ]
    transport = _with_script(monkeypatch, frames)
    worker = MuseWorker("go", None, ".", "bypassPermissions", **_Recorder().callbacks())

    _run(worker)

    decide = transport.sent_with_method("approval/decide")
    assert [d["params"]["requirementId"]["sourceIndex"] for d in decide] == [0, 1]
    assert all(d["params"]["choiceId"] == "c-approve" for d in decide)


def test_a_model_picked_for_a_reopened_conversation_is_applied(monkeypatch):
    # session/start is the only other place a model is sent; a resumed
    # conversation kept its old model whatever the picker said.
    frames = [
        _init_reply(101),
        {
            "jsonrpc": "2.0",
            "id": 102,
            "result": {"session": {"sessionId": "sess-1", "modelId": "muse-spark-1.3-contributor"}},
        },
        {"jsonrpc": "2.0", "id": 103, "result": {"status": "accepted"}},
        # The resume drains whatever the conversation was parked on before the
        # new turn starts; here nothing is pending.
        {"jsonrpc": "2.0", "id": 104, "result": {"approvals": [], "userInputs": []}},
        {"jsonrpc": "2.0", "id": 105, "result": {"turnId": "turn-1"}},
        {"jsonrpc": "2.0", "method": "turn/completed", "params": {"terminal": "completed"}},
    ]
    transport = _with_script(monkeypatch, frames)
    worker = MuseWorker(
        "go", "sess-1", ".", "default", model="muse-spark-1.3", **_Recorder().callbacks()
    )

    _run(worker)

    sent = transport.sent_with_method("session/setModel")
    assert sent and sent[0]["params"]["model"] == {"modelId": "muse-spark-1.3"}


def test_tool_rows_name_what_search_and_todos_are_about(monkeypatch):
    # Measured 1.3.0: search sends its query as "pattern", write_todos a list
    # of todos, and write_todos answers bookkeeping JSON nobody needs read.
    def tool(item_id: str, name: str, args: dict, output: str) -> list[dict]:
        item = {"itemId": item_id, "kind": "toolCall", "tool": name, "args": json.dumps(args)}
        return [
            {"jsonrpc": "2.0", "method": "item/started", "params": {"item": item}},
            {
                "jsonrpc": "2.0",
                "method": "item/completed",
                "params": {"item": {**item, "visibleOutput": output}},
            },
        ]

    frames = [
        _init_reply(101),
        {"jsonrpc": "2.0", "id": 102, "result": {"session": {"sessionId": "sess-1"}}},
        {"jsonrpc": "2.0", "id": 103, "result": {"turnId": "turn-1"}},
        *tool("t1", "search", {"output_mode": "text", "pattern": "def _uuid"}, "a.py:1:def _uuid"),
        *tool("t2", "write_todos", {"todos": [{"text": "Audit", "status": "done"}]}, '{"ok":true}'),
        {"jsonrpc": "2.0", "method": "turn/completed", "params": {"terminal": "completed"}},
    ]
    _with_script(monkeypatch, frames)
    recorder = _Recorder()
    worker = MuseWorker("go", None, ".", "bypassPermissions", **recorder.callbacks())

    _run(worker)

    assert recorder.said("tool") == ["search: def _uuid", "write_todos: Audit"]
    assert recorder.said("result") == ["search: a.py:1:def _uuid"]


# --------------------------------------------------------------------------
# Resumed conversations: mode sync and parked prompts
# --------------------------------------------------------------------------


def _resumed_turn(monkeypatch, session_extra: dict, pending: dict) -> _ScriptedMuseTransport:
    """A turn on a reopened conversation, with the resume-time requests wired."""
    frames = [
        _init_reply(101),
        {
            "jsonrpc": "2.0",
            "id": 102,
            "result": {"session": {"sessionId": "sess-1", **session_extra}},
        },
        {"jsonrpc": "2.0", "id": 103, "result": {"status": "accepted"}},
        {"jsonrpc": "2.0", "id": 104, "result": pending},
        {"jsonrpc": "2.0", "id": 105, "result": {"turnId": "turn-1"}},
        {"jsonrpc": "2.0", "method": "turn/completed", "params": {"terminal": "completed"}},
    ]
    return _with_script(monkeypatch, frames)


def test_a_mode_picked_mid_conversation_reaches_the_resumed_session(monkeypatch):
    # The mode used to be sent at session/start only, so a mode picked after
    # the first turn never reached the host: every later turn ran under the
    # old one.
    transport = _resumed_turn(
        monkeypatch,
        {"approvalMode": {"mode": "denyUnmatched"}},
        {"approvals": [], "userInputs": []},
    )
    worker = MuseWorker("go", "sess-1", ".", "default", **_Recorder().callbacks())

    _run(worker)

    sent = transport.sent_with_method("session/setApprovalMode")
    assert sent and sent[0]["params"]["mode"] == "promptUnmatched"
    assert sent[0]["params"]["sessionId"] == "sess-1"


def test_a_session_already_on_the_picked_mode_is_left_alone(monkeypatch):
    # No switch is sent, so the pending drain is request 103 here rather than
    # the 104 it is when a switch goes out first.
    frames = [
        _init_reply(101),
        {
            "jsonrpc": "2.0",
            "id": 102,
            "result": {
                "session": {"sessionId": "sess-1", "approvalMode": {"mode": "promptUnmatched"}}
            },
        },
        {"jsonrpc": "2.0", "id": 103, "result": {"approvals": [], "userInputs": []}},
        {"jsonrpc": "2.0", "id": 104, "result": {"turnId": "turn-1"}},
        {"jsonrpc": "2.0", "method": "turn/completed", "params": {"terminal": "completed"}},
    ]
    transport = _with_script(monkeypatch, frames)
    worker = MuseWorker("go", "sess-1", ".", "default", **_Recorder().callbacks())

    _run(worker)

    assert transport.sent_with_method("session/setApprovalMode") == []


def test_a_refused_mode_switch_is_said_not_fatal(monkeypatch):
    frames = [
        _init_reply(101),
        {
            "jsonrpc": "2.0",
            "id": 102,
            "result": {
                "session": {"sessionId": "sess-1", "approvalMode": {"mode": "denyUnmatched"}}
            },
        },
        {"jsonrpc": "2.0", "id": 103, "error": {"code": -32000, "message": "sealed"}},
        {"jsonrpc": "2.0", "id": 104, "result": {"approvals": [], "userInputs": []}},
        {"jsonrpc": "2.0", "id": 105, "result": {"turnId": "turn-1"}},
        {"jsonrpc": "2.0", "method": "turn/completed", "params": {"terminal": "completed"}},
    ]
    _with_script(monkeypatch, frames)
    recorder = _Recorder()
    worker = MuseWorker("go", "sess-1", ".", "default", **recorder.callbacks())

    _run(worker)

    assert recorder.completed == ["Finished with nothing to say."]
    assert any("kept its approval mode" in line for line in recorder.said("tool"))


def test_a_parked_approval_is_answered_when_the_conversation_reopens(monkeypatch):
    transport = _resumed_turn(
        monkeypatch,
        {"approvalMode": {"mode": "denyUnmatched"}},
        {
            "approvals": [
                {
                    "approvalId": "ap-parked",
                    "sessionId": "sess-1",
                    "toolName": "shell",
                    "subject": {"command": "make all"},
                    "availableChoices": _approval_choices(),
                    "currentRequirementId": {"stage": 1},
                }
            ],
            "userInputs": [],
        },
    )
    worker = MuseWorker(
        "go",
        "sess-1",
        ".",
        "default",
        on_question=lambda questions: [["Approve"]],
        **_Recorder().callbacks(),
    )

    _run(worker)

    decide = transport.sent_with_method("approval/decide")
    assert decide and decide[0]["params"]["approvalId"] == "ap-parked"
    assert decide[0]["params"]["choiceId"] == "c-approve"


def test_a_parked_question_is_answered_when_the_conversation_reopens(monkeypatch):
    transport = _resumed_turn(
        monkeypatch,
        {"approvalMode": {"mode": "denyUnmatched"}},
        {
            "approvals": [],
            "userInputs": [
                {
                    "userInputId": "ui-parked",
                    "sessionId": "sess-1",
                    "questions": [
                        {
                            "id": "q1",
                            "question": "Which database?",
                            "options": [{"label": "Postgres"}, {"label": "SQLite"}],
                            "selection": {"mode": "single"},
                        }
                    ],
                }
            ],
        },
    )
    worker = MuseWorker(
        "go",
        "sess-1",
        ".",
        "default",
        on_question=lambda questions: [["SQLite"]],
        **_Recorder().callbacks(),
    )

    _run(worker)

    answer = transport.sent_with_method("userInput/answer")
    assert answer and answer[0]["params"]["answers"] == [
        {"questionId": "q1", "selectedLabel": "SQLite"}
    ]


def test_a_request_and_its_notification_twin_ask_only_once(monkeypatch):
    # approval/request and approval/requested carry the same full params; so
    # do the userInput twins. Answering both would ask the person twice.
    frames = [
        _init_reply(101),
        {"jsonrpc": "2.0", "id": 102, "result": {"session": {"sessionId": "sess-1"}}},
        {"jsonrpc": "2.0", "id": 103, "result": {"turnId": "turn-1"}},
        {
            "jsonrpc": "2.0",
            "id": 7,
            "method": "approval/request",
            "params": {
                "approvalId": "ap-1",
                "sessionId": "sess-1",
                "toolName": "shell",
                "subject": {"command": "make all"},
                "availableChoices": _approval_choices(),
                "currentRequirementId": {"stage": 1},
            },
        },
        {
            "jsonrpc": "2.0",
            "method": "approval/requested",
            "params": {
                "approvalId": "ap-1",
                "sessionId": "sess-1",
                "toolName": "shell",
                "subject": {"command": "make all"},
                "availableChoices": _approval_choices(),
                "currentRequirementId": {"stage": 1},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 8,
            "method": "userInput/request",
            "params": {
                "userInputId": "ui-1",
                "sessionId": "sess-1",
                "questions": [
                    {
                        "id": "q1",
                        "question": "Which?",
                        "options": [{"label": "A"}, {"label": "B"}],
                    }
                ],
            },
        },
        {
            "jsonrpc": "2.0",
            "method": "userInput/requested",
            "params": {
                "userInputId": "ui-1",
                "sessionId": "sess-1",
                "questions": [
                    {
                        "id": "q1",
                        "question": "Which?",
                        "options": [{"label": "A"}, {"label": "B"}],
                    }
                ],
            },
        },
        {"jsonrpc": "2.0", "method": "turn/completed", "params": {"terminal": "completed"}},
    ]
    transport = _with_script(monkeypatch, frames)
    asked: list = []
    worker = MuseWorker(
        "go",
        None,
        ".",
        "default",
        on_question=lambda questions: asked.append(questions) or [[questions[0].options[0].label]],
        **_Recorder().callbacks(),
    )

    _run(worker)

    assert len(transport.sent_with_method("approval/decide")) == 1
    assert len(transport.sent_with_method("userInput/answer")) == 1
    assert len(asked) == 2
    assert {"jsonrpc": "2.0", "id": 7, "result": {}} in transport.sent
    assert {"jsonrpc": "2.0", "id": 8, "result": {}} in transport.sent


# --------------------------------------------------------------------------
# Attachments and skills
# --------------------------------------------------------------------------


def test_an_attached_image_travels_as_a_part_the_model_sees(monkeypatch, tmp_path):
    picture = tmp_path / "shot.png"
    picture.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
    frames = [
        _init_reply(101),
        {"jsonrpc": "2.0", "id": 102, "result": {"session": {"sessionId": "sess-1"}}},
        {"jsonrpc": "2.0", "id": 103, "result": {"turnId": "turn-1"}},
        {"jsonrpc": "2.0", "method": "turn/completed", "params": {"terminal": "completed"}},
    ]
    transport = _with_script(monkeypatch, frames)
    worker = MuseWorker(
        "what is this",
        None,
        ".",
        "bypassPermissions",
        attachments=[str(picture)],
        **_Recorder().callbacks(),
    )

    _run(worker)

    started = transport.sent_with_method("turn/start")
    assert started
    parts = started[0]["params"]["input"]
    assert parts[0] == {"type": "text", "text": "what is this"}
    assert parts[1]["type"] == "image"
    assert parts[1]["mediaType"] == "image/png"
    assert parts[1]["base64Data"]
    assert "shot.png" in started[0]["params"]["displayText"]


def test_an_attached_document_is_named_in_the_text(monkeypatch, tmp_path):
    note = tmp_path / "notes.txt"
    note.write_text("read me", encoding="utf-8")
    frames = [
        _init_reply(101),
        {"jsonrpc": "2.0", "id": 102, "result": {"session": {"sessionId": "sess-1"}}},
        {"jsonrpc": "2.0", "id": 103, "result": {"turnId": "turn-1"}},
        {"jsonrpc": "2.0", "method": "turn/completed", "params": {"terminal": "completed"}},
    ]
    transport = _with_script(monkeypatch, frames)
    worker = MuseWorker(
        "summarise",
        None,
        ".",
        "bypassPermissions",
        attachments=[str(note)],
        **_Recorder().callbacks(),
    )

    _run(worker)

    started = transport.sent_with_method("turn/start")
    assert started
    parts = started[0]["params"]["input"]
    assert len(parts) == 1
    assert "summarise" in parts[0]["text"]
    # The host runs natively and is given the path as it is.
    assert str(note) in parts[0]["text"]
    assert "notes.txt" in started[0]["params"]["displayText"]


def test_a_skill_the_cli_knows_is_invoked_as_a_skill_part(monkeypatch):
    monkeypatch.setattr(muse_worker, "muse_skills", lambda _cwd: [("doctor", "Diagnose")])
    frames = [
        _init_reply(101),
        {"jsonrpc": "2.0", "id": 102, "result": {"session": {"sessionId": "sess-1"}}},
        {"jsonrpc": "2.0", "id": 103, "result": {"turnId": "turn-1"}},
        {"jsonrpc": "2.0", "method": "turn/completed", "params": {"terminal": "completed"}},
    ]
    transport = _with_script(monkeypatch, frames)
    worker = MuseWorker(
        "/doctor what is slow", None, ".", "bypassPermissions", **_Recorder().callbacks()
    )

    _run(worker)

    started = transport.sent_with_method("turn/start")
    assert started
    assert started[0]["params"]["input"] == [
        {"type": "skill", "selector": "doctor", "arguments": "what is slow"}
    ]
    assert started[0]["params"]["displayText"] == "/doctor what is slow"


def test_a_slash_that_is_not_a_skill_stays_plain_text(monkeypatch):
    monkeypatch.setattr(muse_worker, "muse_skills", lambda _cwd: [("doctor", "Diagnose")])
    frames = [
        _init_reply(101),
        {"jsonrpc": "2.0", "id": 102, "result": {"session": {"sessionId": "sess-1"}}},
        {"jsonrpc": "2.0", "id": 103, "result": {"turnId": "turn-1"}},
        {"jsonrpc": "2.0", "method": "turn/completed", "params": {"terminal": "completed"}},
    ]
    transport = _with_script(monkeypatch, frames)
    worker = MuseWorker(
        "/tmp/notes say hi", None, ".", "bypassPermissions", **_Recorder().callbacks()
    )

    _run(worker)

    started = transport.sent_with_method("turn/start")
    assert started
    assert started[0]["params"]["input"] == [{"type": "text", "text": "/tmp/notes say hi"}]


# --------------------------------------------------------------------------
# The rest of the view stream
# --------------------------------------------------------------------------


def test_backgrounded_and_delegated_work_is_said(monkeypatch):
    frames = [
        _init_reply(101),
        {"jsonrpc": "2.0", "id": 102, "result": {"session": {"sessionId": "sess-1"}}},
        {"jsonrpc": "2.0", "id": 103, "result": {"turnId": "turn-1"}},
        {
            "jsonrpc": "2.0",
            "method": "item/updated",
            "params": {"item": {"kind": "toolCall", "tool": "shell", "background": True}},
        },
        {
            "jsonrpc": "2.0",
            "method": "item/updated",
            "params": {"item": {"kind": "subagent", "controlStatus": "running"}},
        },
        {
            "jsonrpc": "2.0",
            "method": "item/completed",
            "params": {"item": {"kind": "subagent", "status": "completed", "text": "All green."}},
        },
        {"jsonrpc": "2.0", "method": "turn/completed", "params": {"terminal": "completed"}},
    ]
    _with_script(monkeypatch, frames)
    recorder = _Recorder()
    worker = MuseWorker("go", None, ".", "bypassPermissions", **recorder.callbacks())

    _run(worker)

    assert "shell: running in the background" in recorder.said("tool")
    assert "Subagent running" in recorder.said("tool")
    assert "subagent: All green." in recorder.said("tool")


def test_retries_and_mode_changes_are_said(monkeypatch):
    frames = [
        _init_reply(101),
        {"jsonrpc": "2.0", "id": 102, "result": {"session": {"sessionId": "sess-1"}}},
        {"jsonrpc": "2.0", "id": 103, "result": {"turnId": "turn-1"}},
        {"jsonrpc": "2.0", "method": "turn/retryScheduled", "params": {}},
        {
            "jsonrpc": "2.0",
            "method": "session/approvalModeChanged",
            "params": {"mode": "denyUnmatched"},
        },
        {"jsonrpc": "2.0", "method": "turn/completed", "params": {"terminal": "completed"}},
    ]
    _with_script(monkeypatch, frames)
    recorder = _Recorder()
    worker = MuseWorker("go", None, ".", "bypassPermissions", **recorder.callbacks())

    _run(worker)

    assert "Muse Code is retrying the turn" in recorder.said("tool")
    assert "Approval mode is now denyUnmatched" in recorder.said("tool")


def test_the_turn_stashes_what_the_host_observed_of_the_subscription(monkeypatch):
    import muse_backend

    usage = {
        "tier": "pro",
        "observedAtMs": 1_800_000_000_000,
        "window": {"usedPercent": 12, "resetsAtMs": 9_999_999_999_999, "windowDurationMins": 300},
        "weekly": {"usedPercent": 3, "resetsAtMs": 9_999_999_999_999},
    }
    frames = [
        _init_reply(101),
        {"jsonrpc": "2.0", "id": 102, "result": {"session": {"sessionId": "sess-1"}}},
        {"jsonrpc": "2.0", "id": 103, "result": {"turnId": "turn-1"}},
        {"jsonrpc": "2.0", "method": "turn/completed", "params": {"terminal": "completed"}},
        {"jsonrpc": "2.0", "id": 104, "result": {"usage": usage}},
    ]
    _with_script(monkeypatch, frames)
    monkeypatch.setattr(muse_backend, "_usage_payload", None)
    worker = MuseWorker("go", None, ".", "bypassPermissions", **_Recorder().callbacks())

    _run(worker)

    assert muse_backend.muse_usage_payload() == usage


def test_a_truncated_tool_result_is_fetched_back_whole(monkeypatch):
    # Measured 1.4.0: a 268KB shell output arrived as 65534 chars with
    # truncated set and an outputRef; item/readOutput serves the full bytes.
    frames = [
        _init_reply(101),
        {"jsonrpc": "2.0", "id": 102, "result": {"session": {"sessionId": "sess-1"}}},
        {"jsonrpc": "2.0", "id": 103, "result": {"turnId": "turn-1"}},
        {
            "jsonrpc": "2.0",
            "method": "item/completed",
            "params": {
                "item": {
                    "itemId": "t1",
                    "kind": "toolCall",
                    "tool": "shell",
                    "visibleOutput": "line one\nline two",
                    "truncated": True,
                    "outputRef": {"availability": "available", "byteLen": 28, "id": "out-1"},
                }
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 104,
            "result": {
                "content": "line one\nline two\nline three",
                "encoding": "utf8",
                "eof": True,
                "byteLen": 28,
            },
        },
        {"jsonrpc": "2.0", "method": "turn/completed", "params": {"terminal": "completed"}},
    ]
    transport = _with_script(monkeypatch, frames)
    recorder = _Recorder()
    worker = MuseWorker("go", None, ".", "bypassPermissions", **recorder.callbacks())

    _run(worker)

    fetched = transport.sent_with_method("item/readOutput")
    assert fetched and fetched[0]["params"]["outputRef"] == "out-1"
    assert fetched[0]["params"]["itemId"] == "t1"
    assert recorder.said("result") == ["shell: line one\nline two\nline three"]


def test_a_binary_tool_result_is_decoded_from_base64(monkeypatch):
    import base64 as _base64

    frames = [
        _init_reply(101),
        {"jsonrpc": "2.0", "id": 102, "result": {"session": {"sessionId": "sess-1"}}},
        {"jsonrpc": "2.0", "id": 103, "result": {"turnId": "turn-1"}},
        {
            "jsonrpc": "2.0",
            "method": "item/completed",
            "params": {
                "item": {
                    "itemId": "t1",
                    "kind": "toolCall",
                    "tool": "shell",
                    "visibleOutput": "binary…",
                    "truncated": True,
                    "outputRef": {"availability": "available", "byteLen": 4, "id": "out-2"},
                }
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 104,
            "result": {
                "content": _base64.b64encode("café".encode("utf-8")).decode("ascii"),
                "encoding": "base64",
                "eof": True,
                "byteLen": 5,
            },
        },
        {"jsonrpc": "2.0", "method": "turn/completed", "params": {"terminal": "completed"}},
    ]
    _with_script(monkeypatch, frames)
    recorder = _Recorder()
    worker = MuseWorker("go", None, ".", "bypassPermissions", **recorder.callbacks())

    _run(worker)

    assert recorder.said("result") == ["shell: café"]


def test_an_untruncated_or_unservable_result_keeps_its_text(monkeypatch):
    # No truncated flag, or bytes the host cannot serve: no second request
    # goes out, and the visible text stands.
    frames = [
        _init_reply(101),
        {"jsonrpc": "2.0", "id": 102, "result": {"session": {"sessionId": "sess-1"}}},
        {"jsonrpc": "2.0", "id": 103, "result": {"turnId": "turn-1"}},
        {
            "jsonrpc": "2.0",
            "method": "item/completed",
            "params": {
                "item": {
                    "itemId": "t1",
                    "kind": "toolCall",
                    "tool": "shell",
                    "visibleOutput": "short",
                }
            },
        },
        {
            "jsonrpc": "2.0",
            "method": "item/completed",
            "params": {
                "item": {
                    "itemId": "t2",
                    "kind": "toolCall",
                    "tool": "shell",
                    "visibleOutput": "gone",
                    "truncated": True,
                    "outputRef": {"availability": "missing", "byteLen": 0, "id": "out-3"},
                }
            },
        },
        {"jsonrpc": "2.0", "method": "turn/completed", "params": {"terminal": "completed"}},
    ]
    transport = _with_script(monkeypatch, frames)
    recorder = _Recorder()
    worker = MuseWorker("go", None, ".", "bypassPermissions", **recorder.callbacks())

    _run(worker)

    assert transport.sent_with_method("item/readOutput") == []
    assert recorder.said("result") == ["shell: short", "shell: gone"]


def test_a_truncated_answer_is_completed_from_the_session_log(monkeypatch):
    # An agentMessage has no item/readOutput twin; the durable log is the
    # only place the clipped tail survives.
    frames = [
        _init_reply(101),
        {
            "jsonrpc": "2.0",
            "id": 102,
            "result": {"session": {"sessionId": "sess-1", "path": "/sessions/sess-1.jsonl"}},
        },
        {"jsonrpc": "2.0", "id": 103, "result": {"turnId": "turn-1"}},
        {
            "jsonrpc": "2.0",
            "method": "item/delta",
            "params": {"itemId": "a1", "field": "text", "delta": "Hello there."},
        },
        {
            "jsonrpc": "2.0",
            "method": "item/completed",
            "params": {
                "item": {
                    "itemId": "a1",
                    "kind": "agentMessage",
                    "text": "Hello there.",
                    "truncated": True,
                }
            },
        },
        {"jsonrpc": "2.0", "method": "turn/completed", "params": {"terminal": "completed"}},
    ]
    _with_script(monkeypatch, frames)
    monkeypatch.setattr(muse_worker, "muse_session_access_error", lambda _path: "")
    monkeypatch.setattr(muse_worker, "muse_session_log_text", lambda _path: "log")
    monkeypatch.setattr(
        muse_worker,
        "parse_muse_transcript",
        lambda _text: [("go", "Hello there. And then some more.")],
    )
    recorder = _Recorder()
    worker = MuseWorker("go", None, ".", "bypassPermissions", **recorder.callbacks())

    _run(worker)

    assert recorder.completed == ["Hello there. And then some more."]


def test_a_replay_pages_the_view_when_history_is_not_inline(monkeypatch):
    # Long or compacted conversations are served as a snapshot or not at
    # all; without the fallback the replay came back empty.
    frames = [
        _init_reply(101),
        {
            "jsonrpc": "2.0",
            "id": 102,
            "result": {
                "session": {"sessionId": "sess-9"},
                "history": {"mode": "none", "items": None, "snapshot": None},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 103,
            "result": {
                "events": [
                    {
                        "method": "item/completed",
                        "params": {"item": {"kind": "userMessage", "text": "paged back"}},
                    },
                    {
                        "method": "item/completed",
                        "params": {"item": {"kind": "agentMessage", "text": "still here"}},
                    },
                ],
                "nextCursor": None,
            },
        },
    ]
    transport = _with_script(monkeypatch, frames)
    recorder = _Recorder()
    worker = MuseWorker(
        "", "sess-9", ".", "bypassPermissions", resume_only=True, **recorder.callbacks()
    )

    _run(worker)

    assert ("you", "paged back") in recorder.activity
    assert ("assistant", "still here") in recorder.activity
    assert recorder.completed == [""]
    assert transport.sent_with_method("view/page")


def test_a_compaction_done_before_its_reply_is_still_heard(monkeypatch):
    frames = [
        _init_reply(101),
        {"jsonrpc": "2.0", "id": 102, "result": {"session": {"sessionId": "sess-1"}}},
        {"jsonrpc": "2.0", "method": "item/completed", "params": {"item": {"kind": "compaction"}}},
        {"jsonrpc": "2.0", "id": 103, "result": {}},
    ]
    _with_script(monkeypatch, frames)
    recorder = _Recorder()
    _run(MuseWorker("", None, ".", "bypassPermissions", compact=True, **recorder.callbacks()))
    assert recorder.completed == ["Conversation compacted"]
