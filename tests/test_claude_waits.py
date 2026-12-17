"""The CLI owns scheduled work. BlindPilot must keep its process and identify its messages."""

import time

import backend_pool
import claude_session
from claude_waits import Waits, peer_message
from tests.test_claude_session import WANTS, _fresh_pool, _Panel, _Proc, _starting
from tests.test_claude_stream_resilience import ANSWER, RESULT, _drive, _FakeProc, _line


def test_peer_replay_is_one_named_message_even_when_replayed_twice():
    peer = {
        "type": "user",
        "uuid": "1",
        "isReplay": True,
        "origin": {"kind": "peer", "name": "Review", "body": "Ready?"},
        "message": {"content": "wrapped"},
    }
    activity, completed, failures, raised, done = _drive(
        _FakeProc(map(_line, [peer, peer, ANSWER, RESULT]))
    )
    assert done and completed and not failures and not raised
    assert [text for kind, text in activity if kind == "peer"] == ["From Review: Ready?"]
    assert not peer_message({"origin": {"kind": "local", "name": "Review", "body": "Ready?"}})


def test_successful_check_is_reported_but_refused_check_is_not():
    tool = {
        "type": "assistant",
        "message": {
            "content": [
                {
                    "type": "tool_use",
                    "name": "ScheduleWakeup",
                    "id": "a",
                    "input": {"delaySeconds": 1800},
                }
            ]
        },
    }
    for failed in (True, False):
        result = {
            "type": "user",
            "message": {
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "a",
                        "is_error": failed,
                        "content": "Done",
                    }
                ]
            },
        }
        activity, completed, failures, raised, done = _drive(
            _FakeProc(map(_line, [tool, result, ANSWER, RESULT]))
        )
        assert done and completed and not failures and not raised
        assert (
            any("Scheduled check at" in text for kind, text in activity if kind == "notice")
            is not failed
        )
        backend_pool.pool().drop_all()


def test_held_tab_survives_normal_idle_sweep_but_expires(monkeypatch, request):
    pool = _fresh_pool(monkeypatch, request)
    _starting(monkeypatch, [_Proc()])
    tab = _Panel()
    session = claude_session.take_or_start(tab, WANTS, "claude")
    held = pool.peek(backend_pool.pool_key("claude", tab))
    session.waits.reserve(True, 3, 20)
    held.keep_until = session.waits.until
    assert "online until" in claude_session.waiting_status(tab)
    assert not pool.reap(time.monotonic() + 901)
    assert pool.reap(held.keep_until + 1)
    assert not claude_session.waiting_status(tab)


def test_slots_refresh_and_cancel(monkeypatch):
    import weakref
    import claude_waits

    monkeypatch.setattr(claude_waits, "_slots", weakref.WeakSet())
    first, second = Waits(), Waits()
    first.record("CronCreate", {"cron": "5 * * * *"}, "Scheduled one-shot task ab12 (later)")
    assert "Scheduled check" in first.reserve(False, 0, 1)
    assert "Scheduled check" in first.reserve(False, 0, 1)
    assert "limit reached" in second.reserve(True, 1, 1) and not second.until
    first.record("CronDelete", {"id": "ab12"}, "")
    assert not first.reserve(False, 0, 1)
    assert "online until" in second.reserve(True, 1, 1)
    assert not second.reserve(True, 0, 1)
    second.record("ScheduleWakeup", {"delaySeconds": 1800}, "")
    second.record("ScheduleWakeup", {"stop": True}, "")
    assert not second.checks


def test_declining_close_keeps_waiting_tabs_alive(monkeypatch):
    import blindpilot_app as app
    import wx

    tab = _Panel()
    tab.tab_title = "Build"
    monkeypatch.setattr(claude_session, "waiting_status", lambda panel: "Watching build")
    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.NO)
    assert not app.MainFrame._confirm_disconnect(None, [tab])
    assert app.MainFrame._confirm_disconnect(None, [])
