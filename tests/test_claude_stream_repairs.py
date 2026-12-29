"""A restarted answer is read once, a stray JSON line ends nothing, and a
request Claude Code takes back is neither answered nor left on screen."""

from __future__ import annotations

import threading
import types

import claude_session as cs
import claude_worker
import markdown_rows
from tests.test_claude_session import WANTS, _Proc, _settle
from tests.test_claude_stream_resilience import RESULT, _drive, _FakeProc, _line


def _delta(text):
    return _line(
        {
            "type": "stream_event",
            "event": {
                "type": "content_block_delta",
                "delta": {"type": "text_delta", "text": text},
            },
        }
    )


START = _line({"type": "stream_event", "event": {"type": "message_start"}})


def _answer(text):
    return _line({"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}})


def _heard(lines):
    activity, _completed, failures, raised, finished = _drive(_FakeProc(lines))
    assert finished and not failures and not raised
    return "".join(text for kind, text in activity if kind == "assistant")


def test_an_answer_whose_stream_restarted_is_read_once_and_whole():
    whole = "First sentence here. Second sentence here. Third one."
    lines = [START, _delta("First sentence here. Second sen")]
    lines += [START, _delta("First sentence here. "), _answer(whole), RESULT]
    assert _heard(lines).split() == whole.split()


def test_an_answer_reworded_after_a_restart_is_read_whole():
    lines = [START, _delta("One thing I said. And "), START, _answer("Something else."), RESULT]
    assert "Something else." in _heard(lines)


def test_finish_releases_only_what_was_not_said():
    said: list[str] = []
    streamer = markdown_rows.SentenceStreamer(said.append)
    streamer.feed("One is done. Two is")
    streamer.finish("One is done. Two is done. Three.")
    assert "".join(said) == "One is done. Two is done. Three."


def test_json_that_is_not_an_event_does_not_end_the_stream():
    assert _heard(["null\n", '["a"]\n', "3\n", _answer("Still here."), RESULT]) == "Still here."


def test_the_reader_notes_a_request_the_cli_took_back():
    proc = _Proc()
    session = cs.ClaudeSession(proc, WANTS)
    try:
        proc.stdout.feed({"type": "control_cancel_request", "request_id": "r1"})
        assert _settle(lambda: "r1" in session.withdrawn)
    finally:
        proc.kill()


def _asking(withdrawn_while_open):
    worker = claude_worker.ClaudeWorker.__new__(claude_worker.ClaudeWorker)
    worker._session = types.SimpleNamespace(withdrawn=set())
    worker._asking = ""
    sent: list[dict] = []
    worker._write_json = lambda payload: sent.append(payload) or True

    def ask(*_args):
        if withdrawn_while_open:
            worker._session.withdrawn.add("r1")
        return {"behavior": "allow"}

    worker._on_permission = ask
    worker._on_question = None
    worker._handle_control_request(
        {
            "request_id": "r1",
            "request": {"subtype": "can_use_tool", "tool_name": "Bash", "input": {}},
        }
    )
    return sent


def test_a_request_taken_back_while_open_gets_no_answer():
    assert _asking(True) == []
    assert len(_asking(False)) == 1


def test_a_request_taken_back_closes_its_dialog(frame, monkeypatch):
    import blindpilot_app as app

    spoken: list[str] = []
    ended: list[int] = []
    panel = types.SimpleNamespace(
        _worker=types.SimpleNamespace(prompt_withdrawn=lambda: True),
        _permission_dialog=types.SimpleNamespace(IsModal=lambda: True, EndModal=ended.append),
        _question_dialog=None,
        _prompt_withdrawn=False,
        _announce=spoken.append,
    )
    panel._close_withdrawn_prompt = lambda: app.SessionPanel._close_withdrawn_prompt(panel)
    monkeypatch.setattr(app, "_call_after_alive", lambda call, *args: call(*args))
    assert app.SessionPanel._prompt_taken_back(panel)
    assert panel._prompt_withdrawn and ended == [app.wx.ID_CANCEL]
    panel._worker = types.SimpleNamespace()
    assert not app.SessionPanel._prompt_taken_back(panel)


def test_a_worker_waiting_on_a_withdrawn_dialog_is_released(frame, monkeypatch):
    import blindpilot_app as app

    panel = types.SimpleNamespace(
        _stopping=False, _prompt_taken_back=lambda: True, _show_permission_dialog=None
    )
    monkeypatch.setattr(app.wx, "CallAfter", lambda *_args: None)
    result: list[dict] = []
    thread = threading.Thread(
        target=lambda: result.append(
            app.SessionPanel._ask_permission(panel, "claude", "Bash", {}, [])
        )
    )
    thread.start()
    thread.join(5)
    assert result and result[0]["behavior"] == "deny"
