"""A Hermes turn's own end must not be re-announced, and work must count as work.

Two measured shapes a screen reader cannot afford to get wrong: a turn whose
answer was delivered but whose completion callback raised was announced as
failed on top of the answer, and a stream carrying only delegate_task child
progress produced no rows the silence clock could see, so a busy delegated
turn was diagnosed as hung and then killed by the idle limit.
"""

from __future__ import annotations

import threading

import hermes_worker
from hermes_worker import HermesWorker


def _callbacks(**overrides):
    callbacks = {
        "on_session": lambda _sid: None,
        "on_started": lambda: None,
        "on_activity": lambda _kind, _text: None,
        "on_complete": lambda _text: None,
        "on_failed": lambda _message: None,
        "on_done": lambda: None,
    }
    callbacks.update(overrides)
    return callbacks


def _event(event: str, payload: dict) -> dict:
    return {
        "jsonrpc": "2.0",
        "method": "event",
        "params": {"type": event, "session_id": "s", "payload": payload},
    }


class _ScriptedTransport:
    """Replays a canned event script; nothing is sent back."""

    def __init__(self, frames: list[dict]) -> None:
        self._frames = list(frames)
        self._closed = False
        self.sent: list[dict] = []

    def send(self, message: dict) -> bool:
        self.sent.append(message)
        return not self._closed

    def receive(self, _timeout: float) -> dict | None:
        if self._closed:
            return None
        return self._frames.pop(0) if self._frames else None

    def connected(self) -> bool:
        return not self._closed and bool(self._frames)

    def failure_detail(self) -> str:
        return "the connection to Hermes was lost"

    def close(self) -> None:
        self._closed = True


def _drive(worker: HermesWorker, timeout: float = 10.0) -> list[BaseException]:
    """Run the turn on its own thread, as the window does."""
    escaped: list[BaseException] = []

    def go() -> None:
        try:
            worker.run()
        except BaseException as exc:  # noqa: BLE001 - the point of the test
            escaped.append(exc)

    thread = threading.Thread(target=go, daemon=True)
    thread.start()
    thread.join(timeout)
    assert not thread.is_alive(), "the turn never ended"
    return escaped


def test_a_completion_callback_that_raises_is_not_announced_as_a_failed_turn():
    """The turn ended cleanly before the callback ran; the crash guard in
    run() reads _clean_end, so the listener's own failure is not the turn's."""
    completed: list[str] = []
    failures: list[str] = []

    def boom(text: str) -> None:
        completed.append(text)
        raise RuntimeError("the listener fell over")

    worker = HermesWorker(
        "hi", None, ".", "default", **_callbacks(on_complete=boom, on_failed=failures.append)
    )
    worker._transport = _ScriptedTransport(
        [_event("message.complete", {"status": "complete", "text": "the answer"})]
    )
    worker._do_run = worker._consume_turn

    escaped = _drive(worker)

    assert not escaped, f"the error escaped the worker: {escaped}"
    assert completed == ["the answer"]
    assert failures == []


class _ProgressThenComplete:
    """Subagent progress frames only, then the answer."""

    def __init__(self, count: int) -> None:
        self._count = count
        self._closed = False
        self.reads = 0

    def send(self, _message: dict) -> bool:
        return not self._closed

    def receive(self, _timeout: float) -> dict | None:
        if self._closed:
            return None
        self.reads += 1
        if self._count:
            self._count -= 1
            return _event(
                "subagent.progress",
                {"subagent_id": "a1", "goal": "dig", "text": "still digging"},
            )
        return _event("message.complete", {"status": "complete", "text": "done"})

    def connected(self) -> bool:
        return not self._closed

    def failure_detail(self) -> str:
        return "the connection to Hermes was lost"

    def close(self) -> None:
        self._closed = True


def test_a_stream_of_subagent_progress_does_not_trip_the_idle_path(monkeypatch):
    """A delegate-only turn is work, not silence.

    Subagent frames carry their rows to on_subagent, which the silence clock
    could not see, so a busy delegated turn was diagnosed as silent and given
    up. The clock is scaled down here the same way the other consume-loop
    tests scale it: each read of the clock advances it by _READ_TIMEOUT.
    """
    monkeypatch.setattr(hermes_worker, "_SILENCE_DIAGNOSTIC_SECONDS", 5.0)
    monkeypatch.setattr(hermes_worker, "_PROGRESS_NOTICE_SECONDS", 1000.0)
    monkeypatch.setattr(hermes_worker, "_CONNECTION_CHECK_SECONDS", 1000.0)
    monkeypatch.setattr(hermes_worker, "_IDLE_LIMIT", 1000.0)

    fake_clock = {"t": 0.0}

    def clock() -> float:
        fake_clock["t"] += hermes_worker._READ_TIMEOUT
        return fake_clock["t"]

    monkeypatch.setattr(hermes_worker, "_now", clock)

    rows: list[tuple[str, str]] = []
    failures: list[str] = []
    completed: list[str] = []
    worker = HermesWorker(
        "hi",
        None,
        ".",
        "default",
        **_callbacks(
            on_activity=lambda kind, text: rows.append((kind, text)),
            on_failed=failures.append,
            on_complete=completed.append,
        ),
    )
    # 20 progress frames at half a clock-second each crosses the 5s
    # diagnostic limit unless every one of them counts as activity.
    worker._transport = _ProgressThenComplete(20)
    worker._do_run = worker._consume_turn

    escaped = _drive(worker)

    assert not escaped, f"the error escaped the worker: {escaped}"
    assert completed == ["done"], f"the delegated turn did not finish: {failures}"
    assert failures == []
    silent = [text for _kind, text in rows if "silent" in text.lower()]
    assert not silent, f"a turn reporting subagent progress was diagnosed as silent: {silent}"


# --------------------------------------------------------------------------
# Work that must not start after the turn has already ended
# --------------------------------------------------------------------------


def test_a_prompt_is_not_sent_after_the_turn_has_ended():
    completed: list[str] = []
    failures: list[str] = []
    worker = HermesWorker(
        "hi",
        None,
        ".",
        "default",
        **_callbacks(on_complete=completed.append, on_failed=failures.append),
    )
    worker._ended = True
    calls: list[str] = []
    worker._call = lambda *args, **_kwargs: calls.append(args[0])

    worker._run_turn()

    assert calls == []
    assert completed == []
    assert failures == []


def test_a_slash_check_that_ends_the_turn_does_not_send_the_prompt():
    # The completion can arrive while complete.slash is being answered; the
    # turn is over by the time that check returns, so nothing follows it.
    completed: list[str] = []
    worker = HermesWorker(
        "/compact",
        None,
        ".",
        "default",
        **_callbacks(on_complete=completed.append),
    )
    worker._transport = _ScriptedTransport(
        [_event("message.complete", {"status": "complete", "text": "the answer"})]
    )
    calls: list[str] = []
    worker._call = lambda *args, **_kwargs: calls.append(args[0])

    worker._run_turn()

    assert completed == ["the answer"]
    assert calls == []


def test_compaction_is_not_started_after_the_turn_has_ended():
    completed: list[str] = []
    failures: list[str] = []
    worker = HermesWorker(
        "",
        None,
        ".",
        "default",
        compact=True,
        **_callbacks(on_complete=completed.append, on_failed=failures.append),
    )
    worker._ended = True
    calls: list[str] = []
    worker._call = lambda *args, **_kwargs: calls.append(args[0]) or {}

    worker._run_compaction()

    assert calls == []
    assert completed == []
    assert failures == []


def test_a_completion_after_the_turn_ended_is_not_announced_again():
    for flag in ("_ended", "_clean_end"):
        completed: list[str] = []
        failures: list[str] = []
        worker = HermesWorker(
            "hi",
            None,
            ".",
            "default",
            **_callbacks(on_complete=completed.append, on_failed=failures.append),
        )
        setattr(worker, flag, True)

        ended = worker._turn_complete({"status": "complete", "text": "the answer"})

        assert ended is True, flag
        assert completed == [], f"{flag} allowed the ending to be announced again"
        assert failures == [], f"{flag} allowed a failure on top of the ending"


def test_a_replay_is_not_reopened_after_the_turn_has_ended():
    failures: list[str] = []
    worker = HermesWorker(
        "", "sess-9", ".", "default", resume_only=True, **_callbacks(on_failed=failures.append)
    )
    worker._ended = True
    calls: list[str] = []
    worker._call = lambda *args, **_kwargs: calls.append(args[0]) or {}

    worker._run_replay()

    assert calls == []
    assert failures == []


def test_a_session_is_not_created_after_the_turn_has_ended():
    failures: list[str] = []
    worker = HermesWorker("hi", None, ".", "default", **_callbacks(on_failed=failures.append))
    worker._ended = True
    calls: list[str] = []
    worker._call = lambda *args, **_kwargs: calls.append(args[0]) or {}

    created = worker._ensure_session()

    assert created is False
    assert calls == []
    assert failures == []


# --------------------------------------------------------------------------
# Work that must not start after a Stop pressed inside an awaited reply
# --------------------------------------------------------------------------


class _CancelOnEmptyRead(_ScriptedTransport):
    """Cancels the worker on the first read that has no frame left to give.

    The Stop lands while an awaited reply is outstanding, which is when the
    wait itself -- not the code before it -- decides what gets sent next.
    """

    def __init__(self, frames: list[dict], worker: HermesWorker | None = None) -> None:
        super().__init__(frames)
        self._worker = worker
        self._fired = False

    def receive(self, timeout: float) -> dict | None:
        frame = super().receive(timeout)
        if frame is None and not self._fired:
            self._fired = True
            if self._worker is not None:
                self._worker._cancelled = True
        return frame


def test_a_turn_cancelled_during_the_capability_wait_sends_no_session():
    """`client.capabilities` is awaited before any session work.

    A Stop pressed inside that wait must end the turn there; falling through
    would hand the gateway a `session.create` for a conversation nobody is
    going to talk to.
    """
    failures: list[str] = []
    worker = HermesWorker("hi", None, ".", "default", **_callbacks(on_failed=failures.append))
    transport = _CancelOnEmptyRead([_event("gateway.ready", {})], worker)
    worker._transport = transport
    worker._open_transport = lambda: True

    worker._do_run()

    assert [m.get("method") for m in transport.sent] == ["client.capabilities"]
    assert failures == []


def test_a_turn_cancelled_during_the_model_switch_sends_no_prompt():
    """The reused connection's `/model` wait is the same hole.

    Without the guard the fall-through pushes config.set and then the user's
    prompt onto the connection after Stop, and the prompt turns the cancelled
    message into a live turn nobody reads.
    """
    from hermes_worker import HeldConnection

    failures: list[str] = []
    worker = HermesWorker(
        "hi", None, ".", "default", model="picked-model", **_callbacks(on_failed=failures.append)
    )
    transport = _CancelOnEmptyRead(
        [{"jsonrpc": "2.0", "id": 999, "result": {}}],  # keeps the held connection "connected"
        worker,
    )
    held = HeldConnection()
    held.keep(transport, "live-1", "session-model")
    worker._held = held

    worker._do_run()

    assert [m.get("method") for m in transport.sent] == ["slash.exec"]
    assert failures == []


def test_a_turn_cancelled_during_the_slash_check_sends_no_prompt():
    """`complete.slash` is awaited to tell a command from an ordinary message.

    A Stop pressed inside that wait must end the turn there; falling through
    would push the user's prompt onto the connection after Stop, turning the
    cancelled message into a live turn nobody reads.
    """
    failures: list[str] = []
    worker = HermesWorker("/compact", None, ".", "default", **_callbacks(on_failed=failures.append))
    transport = _CancelOnEmptyRead([], worker)
    worker._transport = transport
    calls: list[str] = []
    worker._call = lambda *args, **_kwargs: calls.append(args[0])

    worker._run_turn()

    assert [m.get("method") for m in transport.sent] == ["complete.slash"]
    assert calls == []
    assert failures == []


# --------------------------------------------------------------------------
# The live edge
# --------------------------------------------------------------------------


def test_a_stop_inside_a_token_at_the_buffer_edge_waits_for_the_next_delta():
    """`v0.22.` at the end of a fragment is not a finished sentence.

    The next fragment carries the token on. With the live-edge rule the
    worker releases one intact chunk; the end-tolerant rule would release
    `v0.22.` and `6, done.` as two, tearing the version in half and letting
    the row builder split it across two rows.
    """
    rows: list[tuple[str, str]] = []
    completed: list[str] = []

    worker = HermesWorker(
        "hi",
        None,
        ".",
        "default",
        **_callbacks(
            on_activity=lambda kind, text: rows.append((kind, text)),
            on_complete=completed.append,
        ),
    )
    worker._transport = _ScriptedTransport(
        [
            _event("message.delta", {"text": "v0.22."}),
            _event("message.delta", {"text": "6, done."}),
            _event("message.complete", {"status": "complete", "text": "v0.22.6, done."}),
        ]
    )
    worker._do_run = worker._consume_turn

    escaped = _drive(worker)

    assert not escaped, f"the error escaped the worker: {escaped}"
    assert completed == ["v0.22.6, done."]
    assert [text for kind, text in rows if kind == "assistant"] == ["v0.22.6, done."], (
        f"the token was torn across fragments: {rows}"
    )


class _Gateway(_ScriptedTransport):
    """Answers each request by method; events queued for a method go out around its reply."""

    def __init__(self, waiting: list[dict], results: dict, before: dict, after: dict) -> None:
        super().__init__(waiting)
        self._results, self._before, self._after = results, before, after

    def send(self, message: dict) -> bool:
        if self._closed:
            return False
        self.sent.append(message)
        method = str(message.get("method"))
        self._frames += self._before.get(method, [])
        self._frames.append({"id": message.get("id"), "result": self._results.get(method, {})})
        self._frames += self._after.get(method, [])
        return True

    def connected(self) -> bool:
        return not self._closed


def _says(text: str, status: str = "complete") -> list[dict]:
    return [
        _event("message.start", {}),
        _event("message.delta", {"text": f"{text} "}),
        _event("message.complete", {"status": status, "text": text}),
    ]


def _send_through(gateway: _Gateway, session: str | None = None, **options):
    """One message on a held connection, or on a new one when a session is reopened."""
    seen: dict[str, list] = {"rows": [], "complete": [], "failed": [], "session": []}
    worker = HermesWorker(
        "my question",
        session,
        ".",
        "default",
        **options,
        **_callbacks(
            on_activity=lambda kind, text: seen["rows"].append((kind, text)),
            on_complete=seen["complete"].append,
            on_failed=seen["failed"].append,
            on_session=seen["session"].append,
        ),
    )
    if session is None:
        worker._held = hermes_worker.HeldConnection()
        worker._held.keep(gateway, "live-1")
    else:
        worker._open_transport = lambda: setattr(worker, "_transport", gateway) or True
    _drive(worker)
    return seen, [frame.get("method") for frame in gateway.sent]


def test_background_work_that_reported_between_messages_is_not_the_next_answer():
    """Hermes takes a turn of its own when a background process ends. Its
    ending waited on the held connection and ended the next message's turn."""
    gateway = _Gateway(
        _says("the build finished"),
        {"prompt.submit": {"status": "streaming"}},
        {},
        {"prompt.submit": _says("your answer")},
    )

    seen, methods = _send_through(gateway)

    assert "prompt.submit" in methods
    assert (seen["complete"], seen["failed"]) == (["your answer"], [])
    assert ("result", "Hermes, about earlier work: the build finished") in seen["rows"]
    assert not any(kind == "assistant" and "build" in text for kind, text in seen["rows"])


def test_a_message_queued_behind_another_turn_waits_for_its_own_answer():
    ended = _says("stopped halfway", "interrupted")
    for before, after in ((ended, []), ([], ended)):
        gateway = _Gateway(
            [],
            {"prompt.submit": {"status": "queued"}},
            {"prompt.submit": before},
            {"prompt.submit": after + _says("your answer")},
        )
        seen, _methods = _send_through(gateway)
        assert (seen["complete"], seen["failed"]) == (["your answer"], [])


def test_a_message_steered_into_a_running_turn_is_answered_by_it():
    gateway = _Gateway(
        [_event("message.start", {})],
        {"prompt.submit": {"status": "redirected"}},
        {},
        {"prompt.submit": [_event("message.complete", {"text": "both answered"})]},
    )
    seen, _methods = _send_through(gateway)
    assert seen["complete"] == ["both answered"]


def test_a_reopened_conversation_keeps_its_durable_id_and_takes_the_picked_model():
    """session.resume has no stored_session_id. Its per-process session_id was
    kept instead, and reopening by that later failed with "session not found"."""
    gateway = _Gateway(
        [_event("gateway.ready", {})],
        {
            "session.resume": {"session_id": "11e5ff25", "session_key": "20261119_153919_700d00"},
            "prompt.submit": {"status": "streaming"},
        },
        {},
        {"prompt.submit": _says("your answer")},
    )
    seen, methods = _send_through(gateway, "20261119_153919_700d00", model="nous · hermes-5")
    assert seen["session"] == ["20261119_153919_700d00"]
    assert seen["complete"] == ["your answer"]
    assert methods.index("slash.exec") < methods.index("prompt.submit")


def test_a_gateway_that_dies_after_ready_ends_the_list_at_once(monkeypatch):
    """It was waited on for a minute, then reported as "no conversations"."""
    import hermes_backend

    gone = _ScriptedTransport([_event("gateway.ready", {})])
    gone.start = lambda: None  # type: ignore[attr-defined]
    monkeypatch.setattr(hermes_backend, "hermes_installed", lambda: True)
    monkeypatch.setattr(hermes_backend, "local_transport", lambda _cwd: gone)
    monkeypatch.setattr(hermes_worker, "hermes_installed", lambda: True)
    monkeypatch.setattr(hermes_worker, "local_transport", lambda _cwd: gone)

    assert hermes_backend.hermes_session_catalog(".") == (
        [],
        set(),
        "the connection to Hermes was lost",
    )
