# SPDX-License-Identifier: MIT
"""A muse.ai turn opens a side chat once, sends to it, and reports everything
the agent says there: its status updates while it works, then its answer.

The worker drives `muse-cli`; these tests stand in for it at the one place the
worker runs it, so nothing reaches the user's real cloud agent.
"""

from __future__ import annotations

import json
import time
from types import SimpleNamespace

import museai_backend
import museai_worker
from museai_worker import MuseAiWorker


def _event(seq, text, message_id=None, status="completed"):
    return {
        "event_name": "message.assistant",
        "payload": {
            "seq": seq,
            "message_id": message_id or f"m{seq}",
            "content": text,
            "status": status,
        },
    }


def _worker(monkeypatch, send, histories=(), start=None, session_id=None, approvals=()):
    """`histories` are successive answers to `history`; the last one repeats."""
    calls, events = [], []
    pending = list(histories) or [[]]
    monkeypatch.setattr(museai_worker, "find_backend_cli", lambda _backend: "muse-cli")
    monkeypatch.setattr(museai_worker, "STATUS_POLL_SECONDS", 0.01)

    def fake_run(self, binary, args, timeout, track=False):
        calls.append(args)
        if args[0] == "session-start":
            return start
        if args[0] == "history":
            batch = pending.pop(0) if len(pending) > 1 else pending[0]
            return 0, json.dumps({"chat_events": batch}), ""
        if args[:2] == ["raw", "egress.approvals"]:
            return 0, json.dumps({"ok": True, "result": {"pending_approvals": list(approvals)}}), ""
        if args[:2] == ["raw", "egress.approval.decide"]:
            return 0, json.dumps({"ok": True, "result": {"status": "resolved"}}), ""
        return send

    monkeypatch.setattr(MuseAiWorker, "_run", fake_run)
    monkeypatch.setattr(MuseAiWorker, "_start_status", lambda self, binary, session: None)
    worker = MuseAiWorker(
        "Check the weather in Vancouver",
        session_id,
        "C:/work",
        "default",
        on_session=lambda s: events.append(("session", s)),
        on_started=lambda: events.append(("started",)),
        on_activity=lambda kind, text: events.append(("activity", kind, text)),
        on_complete=lambda text: events.append(("complete", text)),
        on_failed=lambda text: events.append(("failed", text)),
        on_done=lambda: events.append(("done",)),
    )
    return worker, calls, events


def test_action_answer_already_arrived_when_follow_starts_is_still_read(monkeypatch):
    monkeypatch.setattr(museai_worker, "REPLY_WAIT_SECONDS", 1)
    worker, calls, events = _worker(
        monkeypatch,
        send=None,
        histories=[[_event(10, "Earlier reply"), _event(11, "Action finished")]],
        session_id="main",
    )
    worker._prompt = None
    worker.follow_after = 10
    worker.run()
    assert ("complete", "Action finished") in events
    assert not any(call[0] in {"send", "session-start"} for call in calls)


def test_sentinel_approvals_ask_even_in_bypass_mode_and_are_answered_only_once(monkeypatch):
    approval = {
        "approval_id": "a1",
        "display": {"summary_title": "Send mail", "purpose_summary": "Reply to Sam"},
    }
    worker, calls, _events = _worker(
        monkeypatch,
        send=(0, json.dumps({"sent": True, "reply": {"text": "Done"}}), ""),
        session_id="main",
        approvals=[approval],
    )
    asked = []
    worker._permission_mode = "bypassPermissions"
    worker._on_permission = lambda tool, payload, rules: (
        asked.append(payload) or {"behavior": "allow"}
    )
    worker.run()
    assert len(asked) == 1 and "Reply to Sam" in asked[0]["Request"]
    decisions = [c for c in calls if c[:2] == ["raw", "egress.approval.decide"]]
    assert len(decisions) == 1
    assert json.loads(decisions[0][-1]) == {"approval_id": "a1", "decision": "allow_once"}


def test_stopping_at_an_approval_does_not_send_a_decision(monkeypatch):
    worker, calls, _events = _worker(
        monkeypatch,
        send=(0, json.dumps({"sent": True, "reply": {"text": "Done"}}), ""),
        session_id="main",
        approvals=[{"approval_id": "a1"}],
    )
    worker._on_permission = lambda *_args: worker.cancel() or {"behavior": "deny"}
    worker.run()
    assert not [c for c in calls if c[:2] == ["raw", "egress.approval.decide"]]
    assert worker._cancelled


def _approvals_only_worker(monkeypatch, run):
    """A worker that never runs a turn: `run` answers every muse-cli call."""
    worker, _calls, events = _worker(monkeypatch, send=None, session_id="main")
    worker._run = run
    return worker, events


def _approval_rows(events):
    return [e[2] for e in events if e[0] == "activity" and "approvals could not be checked" in e[2]]


def test_failed_approvals_checks_are_reported_only_after_the_limit(monkeypatch):
    """One failure is a hiccup; the row used to appear at once, with the
    exit code and stderr thrown away, so the real cause was invisible."""
    worker, events = _approvals_only_worker(
        monkeypatch, lambda *a, **k: (2, "", "auth error: no cookies")
    )
    for _ in range(museai_worker.APPROVAL_FAILURE_LIMIT - 1):
        worker._check_approvals("muse-cli")
    assert _approval_rows(events) == []
    worker._check_approvals("muse-cli")
    rows = _approval_rows(events)
    assert len(rows) == 1
    assert "exit 2" in rows[0] and "auth error: no cookies" in rows[0]
    worker._check_approvals("muse-cli")
    assert len(_approval_rows(events)) == 1


def test_an_ok_false_approvals_reply_counts_toward_the_same_limit(monkeypatch):
    worker, events = _approvals_only_worker(
        monkeypatch,
        lambda *a, **k: (0, json.dumps({"ok": False, "error": "nope"}), ""),
    )
    for _ in range(museai_worker.APPROVAL_FAILURE_LIMIT - 1):
        worker._check_approvals("muse-cli")
    assert _approval_rows(events) == []
    worker._check_approvals("muse-cli")
    rows = _approval_rows(events)
    assert len(rows) == 1
    assert "could not be reached" in rows[0]


def test_a_malformed_pending_list_counts_and_never_escapes_messages(monkeypatch):
    def run(binary, args, timeout, track=False, text=None):
        if args[:2] == ["raw", "egress.approvals"]:
            return 0, json.dumps({"ok": True, "result": {"pending_approvals": "soon"}}), ""
        return 0, json.dumps({"chat_events": []}), ""

    worker, events = _approvals_only_worker(monkeypatch, run)
    for _ in range(museai_worker.APPROVAL_FAILURE_LIMIT):
        worker._approvals_at = 0.0  # the 15s throttle would skip the recheck
        assert worker._messages("muse-cli", "main") == []
    assert len(_approval_rows(events)) == 1


def test_a_successful_approvals_check_resets_the_failure_count(monkeypatch):
    state = {"fail": True}

    def run(*a, **k):
        if state["fail"]:
            return 2, "", "auth error: no cookies"
        return 0, json.dumps({"ok": True, "result": {"pending_approvals": []}}), ""

    worker, events = _approvals_only_worker(monkeypatch, run)
    worker._check_approvals("muse-cli")
    worker._check_approvals("muse-cli")
    state["fail"] = False
    worker._check_approvals("muse-cli")
    state["fail"] = True
    worker._check_approvals("muse-cli")
    worker._check_approvals("muse-cli")
    assert _approval_rows(events) == []
    worker._check_approvals("muse-cli")
    assert len(_approval_rows(events)) == 1


def _said(events):
    return [e[2] for e in events if e[0] == "activity" and e[1] == "assistant"]


def test_a_new_conversation_opens_a_side_chat_and_reports_the_reply(monkeypatch):
    worker, calls, events = _worker(
        monkeypatch,
        send=(0, json.dumps({"sent": True, "reply": {"text": "Rain, 12 degrees."}}), ""),
        start=(0, json.dumps({"created": True, "session_id": "chat-1"}), ""),
    )
    worker.run()

    sends = [c for c in calls if c[0] == "send"]
    assert calls[0] == ["session-start", "--title=Check the weather in Vancouver"]
    assert sends[0][:3] == ["send", "--thread", "chat-1"]
    # Never --wait 0: muse-cli drops a message it does not wait for.
    assert int(sends[0][sends[0].index("--wait") + 1]) > 0
    assert ("session", "chat-1") in events
    assert _said(events) == ["Rain, 12 degrees."]
    assert ("complete", "Rain, 12 degrees.") in events
    assert events[-1] == ("done",)


def test_status_updates_go_into_the_conversation_before_the_answer(monkeypatch):
    old = [_event(5, "An answer from an earlier turn")]
    later = old + [
        _event(7, "Connected"),
        _event(8, "## Status\n\nCloning the repository."),
        _event(9, "Half-writ", status=""),
        _event(10, "## Done\n\nAll merged.", message_id="final"),
    ]
    worker, _calls, events = _worker(
        monkeypatch,
        send=(
            0,
            json.dumps(
                {"sent": True, "reply": {"text": "## Done\n\nAll merged.", "message_id": "final"}}
            ),
            "",
        ),
        histories=[old, later],
        session_id="chat-9",
    )
    worker.run()

    # Earlier turns, connection notices and half-written messages stay out;
    # the answer is said once, after the status update.
    assert _said(events) == ["## Status\n\nCloning the repository.", "## Done\n\nAll merged."]
    assert ("complete", "## Done\n\nAll merged.") in events


def test_no_reply_within_the_wait_says_where_the_answer_will_be(monkeypatch):
    worker, _calls, events = _worker(
        monkeypatch,
        send=(0, json.dumps({"sent": True, "note": "no assistant reply within 3600s"}), ""),
        session_id="chat-9",
    )
    worker.run()

    failed = [e for e in events if e[0] == "failed"]
    assert failed and "muse.ai chat" in failed[0][1]


def test_a_signed_out_cli_fails_the_turn_with_its_own_words(monkeypatch):
    worker, _calls, events = _worker(
        monkeypatch, send=(1, "", "gateway error: not signed in"), session_id="chat-9"
    )
    worker.run()

    failed = [e for e in events if e[0] == "failed"]
    assert failed and "not signed in" in failed[0][1]


def test_a_reopened_chat_still_running_is_followed_until_its_answer(monkeypatch):
    """Nothing is sent; updates the agent posts on its own are relayed, and its
    next direct answer ends the turn."""
    old = [_event(5, "Earlier answer")]
    update = _event(6, "## Status\n\nTests running.")
    update["payload"]["reply_to_message_id"] = "root"
    later = old + [update, _event(7, "## Done\n\nReleased v1.2.")]
    worker, calls, events = _worker(
        monkeypatch, send=None, histories=[old, later], session_id="chat-9"
    )
    worker._prompt = None
    worker.run()

    assert not [c for c in calls if c[0] == "send"]
    assert _said(events) == ["## Status\n\nTests running.", "## Done\n\nReleased v1.2."]
    assert ("complete", "## Done\n\nReleased v1.2.") in events


def _step_event(seq):
    """A working step stamped now: the chat is busy, not quiet."""
    event = _event(seq, "")
    event["occurred_at_ms"] = int(time.time() * 1000)
    return event


def test_the_turn_ends_with_the_reply_not_when_the_chat_goes_quiet(monkeypatch):
    """muse.ai often keeps working after it answers (background workers,
    follow-up updates). The reply the send returns is the turn's answer:
    the turn completes with it at once, while the chat is still posting
    steps, instead of staying open until the chat goes quiet. What arrives
    after the answer is the window idle watch's to follow."""
    monkeypatch.setattr(museai_worker, "REPLY_WAIT_SECONDS", 5)
    old = [_event(5, "An answer from an earlier turn")]
    busy = old + [_event(9, "Done."), _step_event(10), _step_event(11)]
    worker, _calls, events = _worker(
        monkeypatch,
        send=(0, json.dumps({"sent": True, "reply": {"text": "Done.", "message_id": "m9"}}), ""),
        histories=[old, busy],
        session_id="chat-9",
    )
    started = time.monotonic()
    worker.run()
    assert time.monotonic() - started < 4
    assert _said(events) == ["Done."]
    assert ("complete", "Done.") in events


def test_a_followed_chat_ends_at_its_answer_not_when_it_goes_quiet(monkeypatch):
    """Following a chat that is still working: its direct answer ends the
    turn as soon as the answer has been relayed, even though the agent
    keeps posting steps afterwards."""
    monkeypatch.setattr(museai_worker, "REPLY_WAIT_SECONDS", 5)
    old = [_event(5, "Earlier answer")]
    answered = old + [_event(7, "## Done\n\nReleased v1.2.")]
    busy = answered + [_step_event(8), _step_event(9)]
    worker, _calls, events = _worker(
        monkeypatch, send=None, histories=[old, answered, busy], session_id="chat-9"
    )
    worker._prompt = None
    started = time.monotonic()
    worker.run()
    assert time.monotonic() - started < 4
    assert _said(events) == ["## Done\n\nReleased v1.2."]
    assert ("complete", "## Done\n\nReleased v1.2.") in events


def test_progress_goes_to_the_status_line_not_the_conversation(monkeypatch):
    """Working steps carry no text; their count is reported as a quiet step."""
    old = [_event(5, "Earlier answer")]
    working = old + [_event(6, ""), _event(7, "")]
    done = working + [_event(8, "All done.")]
    worker, _calls, events = _worker(
        monkeypatch, send=None, histories=[old, working, working, done], session_id="chat-9"
    )
    worker._prompt = None
    worker.run()

    steps = [e[2] for e in events if e[0] == "activity" and e[1] == "step"]
    assert steps and steps[0].startswith("muse.ai is working: 2 steps so far")
    assert _said(events) == ["All done."]


def _status(code, text, session="chat-9", ts_ms=None, reply=None):
    payload = {"activity_code": code, "activity_text": text, "session_id": session}
    if reply:
        payload["message_id"] = reply
    return json.dumps({"event": "agent.status", "payload": payload, "ts_ms": ts_ms}) + "\n"


def _sent(text, seq, ts_ms=None):
    event = {"event": "message.user", "payload": {"content": text}, "seq": seq, "ts_ms": ts_ms}
    return json.dumps(event) + "\n"


def test_live_activity_goes_to_the_status_line_in_the_web_clients_words(monkeypatch):
    """What muse.ai says it is doing ("Fetching release") replaces the step
    count on the status line, and this turn's real work is also spoken, as a
    notice, never a row in the conversation; "is working"/"is responding"
    stay on the status line, and going back to the same work after one of
    them is not said a second time.

    The spoken lines belong to the sent message's reply only: the
    message is recognised when it comes through the stream past the chat as
    read before sending (a replayed copy of the same words from a quick retry
    does not count), and a reply already being written before it (a job left
    running after Stop) reaches the status line only. The stream is not in
    order: the reply's first steps can arrive before the message's own echo,
    and they are spoken once it does. Coming online, other chats, statuses
    replayed from long before, and anything after the turn has settled say
    nothing."""
    worker, _calls, events = _worker(monkeypatch, send=None, session_id="chat-9")
    now = time.time() * 1000
    lines = [
        _status("online", "online", ts_ms=now - 30_000),
        _sent("Check the weather in Vancouver", seq=90, ts_ms=now - 20_000),
        _status("working", "Old job", reply="old", ts_ms=now - 10_000),
        _sent("Something said earlier", seq=101, ts_ms=now - 5_000),
        # The reply starts before the sent message's echo arrives.
        _status("working", "is working", reply="new", ts_ms=now + 100),
        _status("working", "Fetching release", reply="new", ts_ms=now + 200),
        _sent("Check the weather in   Vancouver", seq=102, ts_ms=now),
        json.dumps({"event": "task.status", "payload": {"session_id": "chat-9"}}) + "\n",
        _status("working", "Fetching release", reply="new", ts_ms=now + 300),
        _status("working", "Reading mail", session="other-chat", reply="new", ts_ms=now + 400),
        _status("working", "Yesterday's work", ts_ms=1_000, reply="new"),
        _status("working", "Old job still going", reply="old", ts_ms=now + 500),
        _status("working", "Just now", reply="new", ts_ms=now + 600),
        _status("responding", "is responding", reply="new", ts_ms=now + 700),
        _status("working", "Just now", reply="new", ts_ms=now + 800),
    ]
    seen = []

    def on_activity(kind, text):
        seen.append((kind, text))
        assert worker._live_status

    worker._on_activity = on_activity
    # A history poll during the turn already sees the sent message; the
    # boundary taken when the watcher started is what counts.
    worker._chat_seq = 102
    worker._read_status(SimpleNamespace(stdout=iter(lines)), "chat-9", 100)
    assert seen == [
        ("step", "muse.ai: Old job"),
        ("step", "muse.ai is working"),
        ("step", "muse.ai: Fetching release"),
        ("notice", "muse.ai: Fetching release"),
        ("step", "muse.ai: Old job still going"),
        ("step", "muse.ai: Just now"),
        ("notice", "muse.ai: Just now"),
        ("step", "muse.ai is responding"),
        ("step", "muse.ai: Just now"),
    ]
    assert not worker._live_status

    worker._settled.set()
    worker._read_status(SimpleNamespace(stdout=iter([_status("working", "Late")])), "chat-9")
    assert len(seen) == 9


def test_following_a_running_chat_speaks_its_work_without_a_sent_message(monkeypatch):
    """Following sends nothing, so the work under way is the work followed."""
    worker, _calls, events = _worker(monkeypatch, send=None, session_id="chat-9")
    worker._prompt = None
    seen = []
    worker._on_activity = lambda kind, text: seen.append((kind, text))
    worker._read_status(SimpleNamespace(stdout=iter([_status("working", "Searching")])), "chat-9")
    assert seen == [("step", "muse.ai: Searching"), ("notice", "muse.ai: Searching")]


def test_without_a_history_boundary_no_status_becomes_a_row(monkeypatch):
    """If the chat could not be read before sending, a replayed copy of the
    prompt is indistinguishable from the sent one: the status line still
    follows the work, but nothing is recorded in the conversation."""
    worker, _calls, events = _worker(monkeypatch, send=None, session_id="chat-9")
    seen = []
    worker._on_activity = lambda kind, text: seen.append((kind, text))
    lines = [_sent("Check the weather in Vancouver", seq=5), _status("working", "Searching")]
    worker._read_status(SimpleNamespace(stdout=iter(lines)), "chat-9")
    assert seen == [("step", "muse.ai: Searching")]


def test_unreadable_history_sets_no_boundary(monkeypatch):
    """A history read that exits cleanly but prints no readable chat is no boundary."""
    worker, _calls, _events = _worker(monkeypatch, send=None, session_id="chat-9")
    monkeypatch.setattr(MuseAiWorker, "_run", lambda self, *a, **k: (0, "truncated {", ""))
    worker._messages("muse-cli", "chat-9")
    assert worker._chat_seq == -1
    monkeypatch.setattr(
        MuseAiWorker, "_run", lambda self, *a, **k: (0, json.dumps({"chat_events": []}), "")
    )
    worker._messages("muse-cli", "chat-9")
    assert worker._chat_seq == 0


def _activity_event(agent, actions, subtitle="Running uname", status_title="Running commands"):
    """An `activity.updated` line shaped like the live ones (2026-10-09)."""
    payload = {
        "message_id": "activity_thread:t1",
        "status_title": status_title,
        "subtitle": subtitle,
        "timestamp": "2099-01-01T00:00:00Z",
        "title": "Run system check",
        "details": {
            "activity_thread_agent_id": agent,
            "goal": {"id": "activity_thread:t1", "name": "Run system check"},
            "goal_actions": actions,
        },
    }
    return json.dumps({"event": "activity.updated", "payload": payload}) + "\n"


def _action(status, report, title="Deleted /w/bp-test.txt"):
    return {"id": "call-1", "kind": "tool_call", "status": status, "report": report, "title": title}


def test_live_activity_says_the_task_and_each_command_as_it_happens(monkeypatch):
    """The Activity feed repeats the whole task on every change; each task,
    step and command is said once, as it starts and as it finishes. Another
    chat's agent's work stays out."""
    worker, _calls, _events = _worker(monkeypatch, send=None, session_id="chat-9")
    worker._prompt = None
    seen = []
    worker._on_activity = lambda kind, text: seen.append((kind, text))
    agent_line = json.dumps(
        {"event": "task.status", "payload": {"session_id": "chat-9", "agent_id": "a9"}}
    )
    lines = [
        agent_line + "\n",
        _activity_event("other-agent", [_action("RUNNING", "Running `rm -rf /elsewhere`")]),
        _activity_event("a9", []),
        _activity_event("a9", [_action("RUNNING", "Running `rm -f /w/bp-test.txt`")]),
        _activity_event("a9", [_action("RUNNING", "Running `rm -f /w/bp-test.txt`")]),
        _activity_event(
            "a9",
            [_action("SUCCESS", "Executed `rm -f /w/bp-test.txt` in `/home`.")],
            status_title="Finished activity",
        ),
        _activity_event("a9", [_action("SUCCESS", "Executed it.")]),
        # A call first seen finished names its command once, then stays quiet.
        _activity_event(
            "a9", [{**_action("SUCCESS", "Executed `df -h /`.", "Checked disk"), "id": "call-2"}]
        ),
        _activity_event(
            "a9", [{**_action("SUCCESS", "Executed it.", "Checked disk"), "id": "call-2"}]
        ),
    ]
    worker._read_status(SimpleNamespace(stdout=iter(lines)), "chat-9")
    assert [text for kind, text in seen if kind == "notice"] == [
        "muse.ai started a task: Run system check",
        "muse.ai: Running uname",
        "muse.ai is running rm -f /w/bp-test.txt",
        "muse.ai: Deleted /w/bp-test.txt",
        "muse.ai: Checked disk. Ran df -h /",
    ]


def test_a_web_search_status_is_spoken_as_a_notice_never_a_row(monkeypatch):
    """Brandon, 2026-12-23: under an answer sat a row reading "muse.ai:
    Found 19 web results for Source Canada phone number". A backend
    activity line is BlindPilot speaking for the work, like the connection
    and progress lines: spoken as a notice, never a row in the list,
    whether it arrives as an agent status or as the activity feed's step."""
    worker, _calls, _events = _worker(monkeypatch, send=None, session_id="chat-9")
    worker._prompt = None
    seen = []
    worker._on_activity = lambda kind, text: seen.append((kind, text))
    lines = [_status("working", "Found 19 web results for Source Canada phone number")]
    worker._read_status(SimpleNamespace(stdout=iter(lines)), "chat-9")
    assert seen == [
        ("step", "muse.ai: Found 19 web results for Source Canada phone number"),
        ("notice", "muse.ai: Found 19 web results for Source Canada phone number"),
    ]

    seen.clear()
    agent_line = json.dumps(
        {"event": "task.status", "payload": {"session_id": "chat-9", "agent_id": "a9"}}
    )
    lines = [
        agent_line + "\n",
        _activity_event("a9", [], subtitle="Found 19 web results for Source Canada phone number"),
    ]
    worker._read_status(SimpleNamespace(stdout=iter(lines)), "chat-9")
    assert ("notice", "muse.ai: Found 19 web results for Source Canada phone number") in seen
    assert not [text for kind, text in seen if kind == "tool"]


def test_a_finished_message_arrives_at_once_and_only_once(monkeypatch):
    """A status message the agent finishes goes into the conversation from the
    live stream, without waiting for a history read; the history read that
    sees it later does not say it again, and nothing from before the turn is
    said at all."""
    worker, _calls, _events = _worker(monkeypatch, send=None, session_id="chat-9")
    worker._prompt = None
    worker._baseline = 50
    said = []
    worker._on_activity = lambda kind, text: said.append((kind, text))

    def done(seq, text):
        transcript = {"messages": [{"content": [{"type": "text", "text": text}]}]}
        body = {
            "message_id": f"m{seq}",
            "message_seq": seq,
            "session_id": "chat-9",
            "status": "completed",
            "transcript": transcript,
        }
        return json.dumps({"event": "delta.message_done", "payload": body}) + "\n"

    lines = [
        done(40, "Old answer"),
        done(51, "## Status\n\nChecking ports."),
        done(52, "Connected"),
    ]
    worker._read_status(SimpleNamespace(stdout=iter(lines)), "chat-9")
    assert said == [("assistant", "## Status\n\nChecking ports.")]
    assert not worker._relay(51, "m51", "## Status\n\nChecking ports.")


def test_a_turn_says_connecting_and_connected_before_it_sends(monkeypatch):
    worker, _calls, events = _worker(
        monkeypatch,
        send=(0, json.dumps({"sent": True, "reply": {"text": "Done", "message_id": "m9"}}), ""),
        histories=[[], [_event(9, "Done")]],
        session_id="chat-9",
    )
    worker.run()
    # Connection and progress lines are notices: spoken, and never rows in
    # the list, where they sat between the user's message and the answer.
    rows = [e[2] for e in events if e[0] == "activity" and e[1] == "notice"]
    assert rows[:3] == [
        "Connecting to muse.ai.",
        "Connected to muse.ai.",
        "Sent to muse.ai. Waiting for its reply.",
    ]
    assert not [e for e in events if e[0] == "activity" and e[1] == "tool"]
    assert _said(events) == ["Done"]


def test_the_history_poll_stays_fast_enough_for_live_content():
    # What muse.ai has already posted must not sit unread for seconds: the
    # poll interval, doubled by the two-read rule in `_steady`, is the wait
    # between a status update existing and it reaching the conversation.
    assert museai_worker.STATUS_POLL_SECONDS <= 2


def test_approval_checks_do_not_ride_on_every_history_read(monkeypatch):
    worker, calls, _events = _worker(
        monkeypatch,
        send=None,
        histories=[[_event(5, "An answer from an earlier turn")]],
        session_id="chat-9",
    )
    for _ in range(4):
        worker._messages("muse-cli", "chat-9")
    history = [c for c in calls if c[0] == "history"]
    approvals = [c for c in calls if c[:2] == ["raw", "egress.approvals"]]
    assert len(history) == 4
    # The first read of a turn checks; later reads do not wait on the
    # approvals call, which is throttled by APPROVAL_CHECK_SECONDS.
    assert len(approvals) == 1


def test_a_follow_shows_a_message_still_growing_and_completes_it_once(monkeypatch):
    monkeypatch.setattr(museai_worker, "REPLY_WAIT_SECONDS", 5)
    old = [_event(5, "An answer from an earlier turn")]
    growing = old + [_event(9, "Draft", message_id="a")]
    grown = old + [_event(9, "Draft, complete", message_id="a")]
    worker, _calls, events = _worker(
        monkeypatch, send=None, histories=[old, growing, grown], session_id="chat-9"
    )
    worker._prompt = None
    worker.follow_after = 5
    worker.run()
    # A follow shows a message as it grows, a piece at a time, so it is in
    # the list while it is being spoken; the pieces join into the finished
    # text exactly, and the finished text is what completes the turn, once.
    assert _said(events) == ["Draft", ", complete"]
    assert "".join(_said(events)) == "Draft, complete"
    assert ("complete", "Draft, complete") in events


def _decision_event(seq, text, options, selected=None, message_id=None):
    """An assistant message carrying a decision: an option widget in its
    payload (the message text holds the placeholder token), with the pick
    recorded in the widget's state once it has been answered."""
    event = _event(seq, text, message_id=message_id)
    widget = {"kind": "option", "widget_id": f"w{seq}", "data": {"options": list(options)}}
    if selected is not None:
        widget["state"] = {"data": {"selectedText": selected}}
    event["payload"]["widgets"] = [widget]
    return event


def _decisions(events):
    return [json.loads(e[2]) for e in events if e[0] == "activity" and e[1] == "decision"]


def test_message_choices_reads_only_option_widgets_with_options():
    payload = {
        "widgets": [
            {"kind": "option", "widget_id": "w1", "data": {"options": ["A", "B"]}},
            {"kind": "option", "widget_id": "w2", "data": {"options": []}},
            {"kind": "link", "widget_id": "w3", "data": {"options": ["X"]}},
            {
                "kind": "option",
                "data": {"options": ["C"]},
                "state": {"data": {"selectedText": "C"}},
            },
            "junk",
        ]
    }
    assert museai_worker.message_choices(payload) == [
        {"id": "w1", "options": ["A", "B"], "selected": None},
        {"id": "", "options": ["C"], "selected": "C"},
    ]
    assert museai_worker.message_choices({}) == []


def test_a_decision_is_shown_once_and_again_when_its_pick_arrives(monkeypatch):
    worker, _calls, events = _worker(monkeypatch, send=None, session_id="chat-9")
    worker._setup()
    choice = {"id": "w1", "options": ["Red", "Blue"], "selected": None}
    worker._relay_choices([choice])
    worker._relay_choices([choice])
    worker._relay_choices([{**choice, "selected": "Red"}])
    worker._relay_choices([{**choice, "selected": "Red"}])
    assert _decisions(events) == [
        {"id": "w1", "options": ["Red", "Blue"], "selected": None},
        {"id": "w1", "options": ["Red", "Blue"], "selected": "Red"},
    ]


def test_a_decision_on_the_reply_is_shown_after_the_answer(monkeypatch):
    old = [_event(5, "An answer from an earlier turn")]
    final = _decision_event(
        9, "Which colour? [[hatch_widget:widget-9]]", ["Red", "Blue"], message_id="final"
    )
    worker, _calls, events = _worker(
        monkeypatch,
        send=(
            0,
            json.dumps(
                {
                    "sent": True,
                    "reply": {
                        "text": "Which colour? [[hatch_widget:widget-9]]",
                        "message_id": "final",
                    },
                }
            ),
            "",
        ),
        histories=[old, old + [final]],
        session_id="chat-9",
    )
    worker.run()

    # The placeholder token is not part of the answer, and the choices ride
    # after the answer as a decision, still unanswered.
    assert _said(events) == ["Which colour?"]
    assert _decisions(events) == [{"id": "w9", "options": ["Red", "Blue"], "selected": None}]
    answer_at = events.index(("activity", "assistant", "Which colour?"))
    decision_at = next(i for i, e in enumerate(events) if e[0] == "activity" and e[1] == "decision")
    assert decision_at > answer_at
    assert ("complete", "Which colour?") in events


def test_a_waiting_decision_is_shown_when_the_chat_is_reopened(monkeypatch):
    old = [_event(5, "An answer from an earlier turn")]
    asked = _decision_event(6, "[[hatch_widget:widget-6]]", ["Yes", "No"])
    worker, calls, events = _worker(
        monkeypatch, send=None, histories=[old + [asked]], session_id="chat-9"
    )
    worker._prompt = None
    worker.run()

    # Nothing is sent and nothing is relayed as text: the message is only
    # its placeholder. The decision is the whole point of opening the chat,
    # and the turn ends with it — the agent is waiting on the user.
    assert not [c for c in calls if c[0] == "send"]
    assert _said(events) == []
    assert _decisions(events) == [{"id": "w6", "options": ["Yes", "No"], "selected": None}]
    assert ("complete", "") in events
    assert not [e for e in events if e[0] == "failed"]


def test_a_decision_arriving_while_following_ends_the_turn(monkeypatch):
    old = [_event(5, "An answer from an earlier turn")]
    asked = _decision_event(7, "Pick a size. [[hatch_widget:widget-7]]", ["Small", "Large"])
    worker, _calls, events = _worker(
        monkeypatch, send=None, histories=[old, old + [asked]], session_id="chat-9"
    )
    worker._prompt = None
    worker.run()

    assert _said(events) == ["Pick a size."]
    assert _decisions(events) == [{"id": "w7", "options": ["Small", "Large"], "selected": None}]
    assert ("complete", "Pick a size.") in events


def test_a_follow_takes_a_finished_answer_on_its_first_read(monkeypatch):
    """The follow's opening read already holds the finished answer (that is
    why the tab noticed new work at all), so it is the two-read rule's
    first look: the first `_steady` agrees with it and the answer lands at
    once instead of a poll cycle later."""
    monkeypatch.setattr(museai_worker, "REPLY_WAIT_SECONDS", 5)
    old = _event(5, "Earlier answer")
    answer = _event(7, "## Done\n\nReleased v1.2.")
    worker, calls, events = _worker(
        monkeypatch, send=None, histories=[[old, answer]], session_id="chat-9"
    )
    worker._prompt = None
    worker.follow_after = 5
    worker.run()
    assert _said(events) == ["## Done\n\nReleased v1.2."]
    assert ("complete", "## Done\n\nReleased v1.2.") in events
    history = [c for c in calls if c[0] == "history"]
    assert len(history) == 2


def test_a_follow_holds_an_answer_still_growing_past_its_first_read(monkeypatch):
    """Priming the two-read rule with the follow's opening read does not
    weaken it: an answer whose text changed after that read is held until
    two later reads agree, and only its final text is said."""
    monkeypatch.setattr(museai_worker, "REPLY_WAIT_SECONDS", 5)
    old = _event(5, "Earlier answer")
    draft = [old, _event(7, "Draft", message_id="a")]
    final = [old, _event(7, "Draft, complete", message_id="a")]
    worker, calls, events = _worker(
        monkeypatch, send=None, histories=[draft, final], session_id="chat-9"
    )
    worker._prompt = None
    worker.follow_after = 5
    worker.run()
    assert _said(events) == ["Draft, complete"]
    assert ("complete", "Draft, complete") in events
    history = [c for c in calls if c[0] == "history"]
    assert len(history) == 3


def test_a_follow_shows_the_users_first_message_of_a_call(monkeypatch):
    """A call opens with what the user said, and that message is the
    chat's first event: it reaches the list, ahead of the answer, even
    though no turn in this window ever sent it."""
    opening = [_user(1, "What is the weather in Vancouver?")]
    answered = opening + [_event(2, "Rain, 12 degrees.", message_id="a2")]
    _worker_, _calls, events = _followed(monkeypatch, [opening, answered], after=None)

    you = [e for e in events if e[0] == "activity" and e[1] == "you"]
    assert you == [("activity", "you", "What is the weather in Vancouver?")]
    assert events.index(you[0]) < events.index(("activity", "assistant", "Rain, 12 degrees."))
    assert ("complete", "Rain, 12 degrees.") in events


def test_a_follow_shows_a_spoken_turn_between_answers(monkeypatch):
    """A message spoken mid-call lands in the list as the user's own,
    between the answer before it and the answer it draws."""
    old = [_event(5, "Earlier answer")]
    chat = old + [_user(6, "And tomorrow?"), _event(7, "Sun again.", message_id="a7")]
    _worker_, _calls, events = _followed(monkeypatch, [chat], after=5)

    you = [e for e in events if e[0] == "activity" and e[1] == "you"]
    assert you == [("activity", "you", "And tomorrow?")]
    assert events.index(you[0]) < events.index(("activity", "assistant", "Sun again."))
    assert _said(events) == ["Sun again."]
    assert ("complete", "Sun again.") in events


def test_a_follow_shows_an_answer_as_it_is_written(monkeypatch):
    """An answer being spoken reaches the list as it arrives, a piece at
    a time, instead of only once it is finished; the pieces join into the
    finished text exactly, with nothing repeated when it settles."""
    old = [_event(5, "Earlier answer")]
    part = old + [_event(7, "Hel", message_id="a", status="")]
    more = old + [_event(7, "Hello, how are", message_id="a", status="")]
    full = old + [_event(7, "Hello, how are you", message_id="a")]
    _worker_, _calls, events = _followed(monkeypatch, [part, more, full], after=5)

    assert _said(events) == ["Hello, how are", " you"]
    assert "".join(_said(events)) == "Hello, how are you"
    assert ("complete", "Hello, how are you") in events


def test_a_typed_turn_does_not_show_user_messages_from_the_chat(monkeypatch):
    """Showing the user's messages is the follow's job alone: a typed
    turn's history reads never turn another client's message, or one
    typed on the phone mid-turn, into a row here."""
    old = [_event(5, "An earlier answer")]
    later = old + [
        _user(6, "Typed on the phone mid-turn"),
        _event(7, "The new answer.", message_id="n7"),
    ]
    worker, _calls, events = _worker(
        monkeypatch,
        send=(
            0,
            json.dumps({"sent": True, "reply": {"text": "The new answer.", "message_id": "n7"}}),
            "",
        ),
        histories=[old, later],
        session_id="chat-9",
    )
    worker.run()

    assert [e for e in events if e[0] == "activity" and e[1] == "you"] == []
    assert _said(events) == ["The new answer."]


def test_a_follow_ends_when_the_stream_relayed_the_answer(monkeypatch):
    """The live stream relays a message only once it is complete, so when
    it has already put the followed chat's answer in the conversation, the
    follow ends with it instead of waiting for the history poll's two
    reads to agree."""
    monkeypatch.setattr(museai_worker, "REPLY_WAIT_SECONDS", 5)
    old = _event(5, "Earlier answer")
    answer = _event(7, "## Done\n\nReleased v1.2.")
    worker, calls, events = _worker(
        monkeypatch, send=None, histories=[[old], [old, answer]], session_id="chat-9"
    )
    worker._prompt = None
    worker.follow_after = 5

    def start_status(self, binary, session):
        transcript = {
            "messages": [{"content": [{"type": "text", "text": "## Done\n\nReleased v1.2."}]}]
        }
        self._relay_done(
            {
                "message_id": "m7",
                "message_seq": 7,
                "session_id": "chat-9",
                "status": "completed",
                "transcript": transcript,
            }
        )

    monkeypatch.setattr(MuseAiWorker, "_start_status", start_status)
    worker.run()
    assert _said(events) == ["## Done\n\nReleased v1.2."]
    assert ("complete", "## Done\n\nReleased v1.2.") in events
    history = [c for c in calls if c[0] == "history"]
    assert len(history) == 2


def _user(seq, text="Hi"):
    return {"event_name": "message.user", "seq": seq, "payload": {"seq": seq, "content": text}}


def _quoting(event):
    event["payload"]["reply_to_message_id"] = "some-other-message"
    return event


def _commentary(event):
    event["payload"]["metadata"] = {"message_kind": "commentary"}
    return event


def _followed(monkeypatch, histories, after=None):
    monkeypatch.setattr(museai_worker, "REPLY_WAIT_SECONDS", 3)
    worker, calls, events = _worker(
        monkeypatch, send=None, histories=histories, session_id="chat-9"
    )
    worker._prompt = None
    worker.follow_after = after
    worker.run()
    return worker, calls, events


# ----- a voice call -----


def _spoken_call(monkeypatch, stream, histories, user_after=None, calling=2):
    """Follow a call: `stream` is what the live stream prints, and the call is
    on for the first `calling` reads."""
    monkeypatch.setattr(museai_worker, "REPLY_WAIT_SECONDS", 3)
    worker, _calls, events = _worker(
        monkeypatch, send=None, histories=histories, session_id="chat-9"
    )
    left = [True] * calling
    worker._prompt = None
    worker.follow_after = 5
    worker.user_after = user_after
    worker._call = True
    worker._on_call = lambda: bool(left and left.pop())

    def start_status(self, binary, session):
        lines = [json.dumps({"ts_ms": time.time() * 1000, **event}) for event in stream]
        self._read_status(SimpleNamespace(stdout=lines), session)

    monkeypatch.setattr(MuseAiWorker, "_start_status", start_status)
    worker.run()
    return worker, events


def _heard(seq, text):
    return {"event": "message.user", "payload": {"seq": seq, "display_text": text}}


def _words(seq, text, message_id="a"):
    return {
        "event": "delta.text_append",
        "payload": {"message_id": message_id, "message_seq": seq, "text": text},
    }


def _spoken(seq, text, message_id="a"):
    transcript = {"messages": [{"content": [{"type": "text", "text": text}]}]}
    return {
        "event": "delta.message_done",
        "payload": {
            "message_id": message_id,
            "message_seq": seq,
            "status": "completed",
            "transcript": transcript,
        },
    }


def _rows_of(events):
    return [e[1:] for e in events if e[0] == "activity" and e[1] in ("you", "assistant")]


def test_a_call_shows_both_sides_from_the_stream_while_they_speak(monkeypatch):
    """Measured on a real call: the chat's history held nothing of an answer
    until it had been spoken, while the stream carried it phrase by phrase."""
    old = [_event(5, "Earlier")]
    stream = [
        _heard(6, "Why is the sky blue?"),
        _heard(6, "Why is the sky blue?"),
        _words(7, "## Sky\n\nSunlight"),
        _words(7, " scatters."),
    ]
    _worker_, events = _spoken_call(monkeypatch, stream, [old], calling=1)

    assert _rows_of(events) == [
        ("you", "Why is the sky blue?"),
        ("assistant", "## Sky\n\nSunlight"),
        ("assistant", " scatters."),
    ]


def test_a_call_is_one_follow_and_repeats_nothing_from_the_history(monkeypatch):
    old = [_event(5, "Earlier")]
    whole = old + [
        _user(6, "One"),
        _event(8, "First answer.", message_id="a"),
        _user(9, "Two"),
        _event(11, "Second answer.", message_id="b"),
    ]
    stream = [
        _heard(6, "One"),
        _words(7, "First"),
        _spoken(8, "First answer."),
        _heard(9, "Two"),
        _words(10, "Second answer.", "b"),
        _spoken(11, "Second answer.", "b"),
    ]
    worker, events = _spoken_call(monkeypatch, stream, [old, whole], calling=4)

    assert _rows_of(events) == [
        ("you", "One"),
        ("assistant", "First"),
        ("assistant", " answer."),
        ("you", "Two"),
        ("assistant", "Second answer."),
    ]
    assert [e[0] for e in events].count("complete") == 1
    assert (worker.last_seq, worker.last_user) == (11, 9)


def test_an_answer_the_user_cut_short_is_not_shown_twice(monkeypatch):
    old = [_event(5, "Earlier")]
    cut = old + [_user(6, "One"), _event(8, "The first", message_id="a", status="interrupted")]
    stream = [_heard(6, "One"), _words(7, "The first two words")]
    _worker_, events = _spoken_call(monkeypatch, stream, [old, cut], calling=3)

    assert _rows_of(events) == [("you", "One"), ("assistant", "The first two words")]


def test_a_follow_does_not_repeat_a_message_already_in_the_list(monkeypatch):
    """A reopened chat shows its unanswered message, then follows the chat."""
    monkeypatch.setattr(museai_worker, "REPLY_WAIT_SECONDS", 3)
    chat = [_event(5, "Earlier"), _user(6, "Unanswered"), _event(7, "Answer.", message_id="a")]
    worker, _calls, events = _worker(monkeypatch, send=None, histories=[chat], session_id="chat-9")
    worker._prompt = None
    worker.follow_after = 5
    worker.user_after = 6
    worker.run()

    assert _rows_of(events) == [("assistant", "Answer.")]


def test_an_answer_that_quotes_a_message_ends_a_follow(monkeypatch):
    chat = [_event(5, "Earlier"), _user(6), _quoting(_event(7, "The report is done."))]
    _worker_, _calls, events = _followed(monkeypatch, [chat], after=5)
    assert ("complete", "The report is done.") in events


def test_an_old_question_the_user_wrote_past_does_not_hide_new_messages(monkeypatch):
    asked = _decision_event(5, "[[hatch_widget:widget-5]]", ["Yes", "No"])
    chat = [asked, _user(6), _event(7, "Sure."), _quoting(_event(8, "All finished."))]
    worker, _calls, events = _followed(monkeypatch, [chat], after=7)
    assert _said(events) == ["All finished."]
    assert [(d["earlier"], d["replaced"]) for d in _decisions(events)] == [(True, True)]
    assert worker.last_seq == 8


def test_commentary_is_shown_but_is_not_the_answer(monkeypatch):
    """muse-cli returns the first thing the agent says, which is often what it
    is about to do."""
    first = _commentary(_event(7, "Let me look.", message_id="c"))
    asked = [_event(5, "Earlier"), _user(6), first]
    worker, _calls, events = _worker(
        monkeypatch,
        send=(
            0,
            json.dumps({"sent": True, "reply": {"text": "Let me look.", "message_id": "c"}}),
            "",
        ),
        histories=[[_event(5, "Earlier")], asked, asked, [*asked, _event(8, "It is 12 degrees.")]],
        session_id="chat-9",
    )
    worker.run()
    assert _said(events) == ["Let me look.", "It is 12 degrees."]
    assert [e for e in events if e[0] == "complete"] == [("complete", "It is 12 degrees.")]


def test_commentary_with_nothing_after_it_ends_when_the_agent_is_idle(monkeypatch):
    chat = [_event(5, "Earlier"), _user(6), _commentary(_event(7, "On it."))]
    monkeypatch.setattr(museai_worker, "REPLY_WAIT_SECONDS", 3)
    worker, _calls, events = _worker(monkeypatch, send=None, histories=[chat], session_id="chat-9")
    worker._prompt = None
    worker.follow_after = 5
    status = {"event": "agent.status", "payload": {"activity_code": "online"}}
    monkeypatch.setattr(
        MuseAiWorker,
        "_start_status",
        lambda self, _binary, session: setattr(
            self,
            "_idle",
            self._read_status(SimpleNamespace(stdout=[json.dumps(status)]), session) is None,
        ),
    )
    worker.run()
    assert ("complete", "On it.") in events


def test_messages_after_the_reply_keep_their_order(monkeypatch):
    chat = [_event(5, "Earlier"), _user(6), _event(7, "I will run date."), _event(8, "Wednesday.")]
    worker, _calls, events = _worker(
        monkeypatch,
        send=(
            0,
            json.dumps({"sent": True, "reply": {"text": "I will run date.", "message_id": "m7"}}),
            "",
        ),
        histories=[chat[:1], chat],
        session_id="chat-9",
    )
    worker.run()
    assert _said(events) == ["I will run date.", "Wednesday."]
    assert ("complete", "Wednesday.") in events


def test_sending_does_not_ask_the_chats_old_questions_again(monkeypatch):
    old = _decision_event(4, "Which? [[hatch_widget:widget-4]]", ["A", "B"])
    chat = [old, _event(5, "Earlier")]
    worker, _calls, events = _worker(
        monkeypatch,
        send=(0, json.dumps({"sent": True, "reply": {"text": "Ok", "message_id": "m7"}}), ""),
        histories=[chat, [*chat, _user(6), _event(7, "Ok")]],
        session_id="chat-9",
    )
    worker.run()
    assert all(d["earlier"] for d in _decisions(events))


def test_a_message_that_arrived_is_not_reported_as_refused(monkeypatch):
    chat = [_event(5, "Earlier"), _user(6), _event(7, "Done.")]
    worker, _calls, events = _worker(
        monkeypatch,
        send=(3, "", "gateway error: connection closed"),
        histories=[chat[:1], chat],
        session_id="chat-9",
    )
    worker.run()
    assert ("complete", "Done.") in events
    assert not [e for e in events if e[0] == "failed"]


def test_nothing_is_sent_when_the_chat_cannot_be_read(monkeypatch):
    worker, calls, events = _worker(monkeypatch, send=None, session_id="chat-9")
    monkeypatch.setattr(
        worker,
        "_run",
        lambda _binary, args, _timeout, **_k: calls.append(args) or (2, "", "auth error: expired"),
    )
    worker.run()
    assert not [c for c in calls if c[0] == "send"]
    assert "auth error: expired" in next(e[1] for e in events if e[0] == "failed")


def test_a_message_starting_with_a_dash_and_a_long_one_both_reach_muse(monkeypatch):
    reply = (0, json.dumps({"sent": True, "reply": {"text": "Ok"}}), "")
    worker, calls, _events = _worker(monkeypatch, send=reply, session_id="chat-9")
    worker._prompt = "--help"
    worker.run()
    assert next(c for c in calls if c[0] == "send")[-2:] == ["--", "--help"]

    worker, calls, _events = _worker(monkeypatch, send=reply, session_id="chat-9")
    worker._prompt = "x" * 40_000
    plain, typed = MuseAiWorker._run, []
    monkeypatch.setattr(
        MuseAiWorker,
        "_run",
        lambda self, *args, text=None, **k: typed.append(text) or plain(self, *args, **k),
    )
    worker.run()
    assert "x" * 40_000 in typed
    assert max(len(arg) for call in calls for arg in call) < 100

    worker, calls, events = _worker(monkeypatch, send=reply, session_id="chat-9")
    worker._prompt = "x" * 70_000
    worker.run()
    assert calls == [] and "too long" in next(e[1] for e in events if e[0] == "failed")


def test_a_sent_file_is_named(monkeypatch):
    posted = {
        "event_name": "delta.presentation",
        "payload": {"seq": 6, "message_id": "f", "kind": "image", "display_text": "cat.webp"},
    }
    worker, _calls, events = _followed(monkeypatch, [[_event(5, "Here."), posted]], after=5)
    assert _said(events) == ["muse.ai sent an image: cat.webp"]
    assert worker.last_seq == 6


def test_a_message_still_being_written_is_not_counted_as_seen(monkeypatch):
    writing = _event(8, "Half of", status=None)
    writing["occurred_at_ms"] = int(time.time() * 1000)
    assert museai_worker.seen_seq([_event(7, "Done."), writing]) == 7
    writing["occurred_at_ms"] = 1
    assert museai_worker.seen_seq([_event(7, "Done."), writing]) == 8
    late = [_event(7, "Done."), _event(8, "And more.")]
    worker, _calls, events = _followed(monkeypatch, [[_event(7, "Done.")], late], after=6)
    assert _said(events) == ["Done."] and worker.last_seq == 7


EXPIRED = (2, "", "auth error: api/session -> 401 (cookies expired? re-export)")
SENT = (0, json.dumps({"sent": True, "reply": {"text": "Done", "message_id": "a9"}}), "")


def _typed(seq, text, **metadata):
    return {
        "event_name": "message.user",
        "payload": {"seq": seq, "message_id": f"u{seq}", "content": text, "metadata": metadata},
    }


def _run_turn(monkeypatch, sends, history, session="side", **options):
    calls, events = [], []
    sends = list(sends)
    monkeypatch.setattr(museai_worker, "find_backend_cli", lambda _backend: "muse-cli")
    monkeypatch.setattr(museai_worker, "STATUS_POLL_SECONDS", 0.01)
    monkeypatch.setattr(
        museai_backend, "maybe_refresh_museai_cookies", lambda binary=None: (True, "Renewed.")
    )

    def run(self, binary, args, timeout, track=False, **extra):
        calls.append((args, extra))
        if args[0] == "history":
            return 0, json.dumps({"chat_events": history(calls)}), ""
        if args[0] == "raw":
            return 0, json.dumps({"ok": True, "result": {"pending_approvals": []}}), ""
        return sends.pop(0)

    monkeypatch.setattr(MuseAiWorker, "_run", run)
    monkeypatch.setattr(MuseAiWorker, "_start_status", lambda *_args: None)
    worker = MuseAiWorker(
        options.pop("prompt", "Hello"),
        session,
        "",
        "default",
        on_session=lambda _s: None,
        on_started=lambda: None,
        on_activity=lambda *a: events.append(a),
        on_complete=lambda text: events.append(("complete", text)),
        on_failed=lambda text: events.append(("failed", text)),
        on_done=lambda: None,
        **options,
    )
    worker.run()
    return [c for c in calls if c[0][0] == "send"], events


def test_a_message_that_never_arrived_is_sent_again_after_signing_in(monkeypatch):
    sends, events = _run_turn(monkeypatch, [EXPIRED, SENT], lambda _calls: [_typed(1, "Earlier")])
    assert len(sends) == 2
    assert ("complete", "Done") in events


def test_a_message_that_arrived_before_the_sign_in_ran_out_is_not_sent_twice(monkeypatch):
    monkeypatch.setattr(museai_worker, "REPLY_WAIT_SECONDS", 0.3)

    def history(calls):
        sent = any(c[0][0] == "send" for c in calls)
        return [_typed(1, "Earlier")] + ([_typed(2, "Hello")] if sent else [])

    sends, _events = _run_turn(monkeypatch, [EXPIRED], history)
    assert len(sends) == 1


def test_files_and_the_quoted_message_go_with_the_text(monkeypatch, tmp_path):
    path = tmp_path / "a.txt"
    path.write_text("hi", encoding="utf-8")
    sends, _events = _run_turn(
        monkeypatch, [SENT], lambda _calls: [], prompt="", attachments=[str(path)], reply_to="m1"
    )
    args, extra = sends[0]
    assert args[-1] == "Please look at what I attached."
    assert json.loads(extra["with_message"]) == {"files": [str(path)], "in_reply_to": "m1"}


def test_a_file_that_cannot_go_stops_the_message(monkeypatch, tmp_path):
    big = tmp_path / "big.bin"
    big.write_bytes(b"123456")
    monkeypatch.setattr(museai_worker, "MAX_FILE_BYTES", 5)
    for path, said in ((big, "too large"), (tmp_path / "gone", "could not be read")):
        sends, events = _run_turn(monkeypatch, [], lambda _calls: [], attachments=[str(path)])
        assert not sends
        assert said in events[-1][1] and "not sent" in events[-1][1]


def test_a_message_is_recognised_without_the_lines_muse_adds_for_files():
    body = {
        "content": "Look\n[image:image/png workspace/user/files/p_1.png]",
        "metadata": {"attachments": [{"filename": "p.png"}]},
    }
    assert museai_worker.typed_text(body) == "Look"
    assert museai_worker.user_text(body) == "Look\nAttached: p.png"
    assert museai_worker.user_text({"content": "[file:x y]"}) == "[file:x y]"


def _stopping(monkeypatch, session, code=0, on_call=False):
    calls = []
    monkeypatch.setattr(museai_worker, "find_backend_cli", lambda _backend: "muse-cli")
    monkeypatch.setattr(museai_backend, "_MAIN_SESSION", "main")
    monkeypatch.setattr(
        MuseAiWorker, "_run", lambda self, _b, args, _t: calls.append(args) or (code, "{}", "")
    )
    nothing = dict.fromkeys(
        ("on_session", "on_started", "on_activity", "on_complete", "on_failed", "on_done"),
        lambda *_a: None,
    )
    worker = MuseAiWorker("Hi", session, "", "default", on_call=lambda: on_call, **nothing)
    return worker.stop_work(), worker, calls


def test_stop_tells_muse_to_stop_the_chat_being_worked_in(monkeypatch):
    told, worker, calls = _stopping(monkeypatch, "side")
    assert told and worker._cancelled
    assert calls == [["raw", "chat.cancel", "--body", '{"session_id": "side"}']]
    assert _stopping(monkeypatch, "main")[2] == [["raw", "chat.cancel", "--body", "{}"]]
    assert _stopping(monkeypatch, "side", code=3)[0] is False
    # Stop during a voice call leaves what is being said alone.
    assert _stopping(monkeypatch, "main", on_call=True)[2] == []
