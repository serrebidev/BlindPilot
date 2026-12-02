"""Codex's goals, reviews, speed, skills, side chats and background terminals."""

from __future__ import annotations

import json
import queue

import pytest

import agent_backends
import backend_pool
import blindpilot_app as app
from backend_workers.codex_worker import CodexWorker
from test_codex_pool import _ScriptedProc
from test_commandcode_input import panel
from test_tab_strip_focus import _frame, _running_app


def _event(method, **params):
    return json.dumps({"method": method, "params": {"threadId": "t", **params}})


def _turn_done(turn, status="completed"):
    return _event("turn/completed", turn={"id": turn, "status": status})


class _Proc(_ScriptedProc):
    def __init__(self, play):
        self._play = play
        super().__init__()

    def _script(self):
        return self._play(self)

    def sent(self, method):
        lines = [json.loads(line) for line in self.stdin.written]
        return [m for m in lines if m.get("method") == method]


def _run(monkeypatch, play, *, session="t", **options):
    proc = _Proc(play)
    server = agent_backends.CodexServer(proc)
    server.start_readers()
    said, complete, failed = [], [], []
    worker = CodexWorker(
        "hello",
        session,
        ".",
        "plan",
        on_session=lambda _s: None,
        on_started=lambda: None,
        on_activity=lambda kind, text: said.append((kind, text)),
        on_complete=complete.append,
        on_failed=failed.append,
        on_done=lambda: None,
        **options,
    )

    def borrow():
        worker._server = server
        worker._inbox = queue.Queue()
        return backend_pool.HeldProcess(server, agent_backends.codex_adapter())

    monkeypatch.setattr(worker, "_borrow_server", borrow)
    worker._do_run()
    return proc, said, complete, failed


def _open(proc):
    resume = proc._asked("thread/resume")
    yield json.dumps({"id": resume["id"], "result": {"thread": {"id": "t"}}})
    settings = proc._asked("thread/settings/update")
    yield json.dumps({"id": settings["id"], "result": {}})


def test_a_goal_is_followed_through_every_turn_codex_starts(monkeypatch):
    def play(proc):
        yield from _open(proc)
        asked = proc._asked("thread/goal/set")
        goal = {"objective": "o", "status": "active"}
        yield json.dumps({"id": asked["id"], "result": {"goal": goal}})
        yield _event("thread/goal/updated", goal=goal)
        for turn, text in (("one", "first"), ("two", "second")):
            yield _event("turn/started", turn={"id": turn})
            yield _event("item/agentMessage/delta", turnId=turn, itemId=turn, delta=text)
            if turn == "two":
                yield _event("thread/goal/updated", turnId=turn, goal={"status": "complete"})
            yield _turn_done(turn)

    proc, said, complete, failed = _run(
        monkeypatch, play, request=("thread/goal/set", {"objective": "o", "status": "active"})
    )
    assert not failed and complete == ["first\n\nsecond"]
    assert [text for kind, text in said if kind == "notice"][-1] == "Goal complete"
    assert not proc.sent("turn/start")
    # The tab's mode reaches a conversation the server may hold with a wider one.
    settings = proc.sent("thread/settings/update")[0]["params"]
    assert settings["sandboxPolicy"]["type"] == "readOnly"


def test_a_goal_whose_next_turn_never_comes_ends_the_turn(monkeypatch):
    monkeypatch.setattr("backend_workers.codex_worker.GOAL_NEXT_TURN_SECONDS", 0.0)

    def play(proc):
        yield from _open(proc)
        asked = proc._asked("thread/goal/set")
        yield json.dumps({"id": asked["id"], "result": {"goal": {"status": "active"}}})

    _proc, _said, complete, failed = _run(
        monkeypatch, play, request=("thread/goal/set", {"objective": "o", "status": "active"})
    )
    # Either ending is a report; hanging here is the failure.
    assert complete or failed


def test_refused_permissions_start_nothing(monkeypatch):
    def play(proc):
        resume = proc._asked("thread/resume")
        yield json.dumps({"id": resume["id"], "result": {"thread": {"id": "t"}}})
        settings = proc._asked("thread/settings/update")
        yield json.dumps({"id": settings["id"], "error": {"message": "no"}})

    proc, _said, _complete, failed = _run(
        monkeypatch, play, request=("review/start", {"target": {"type": "uncommittedChanges"}})
    )
    assert failed == ["no"]
    assert not proc.sent("review/start")


def test_a_review_answers_even_when_only_the_review_item_carries_it(monkeypatch):
    def play(proc):
        yield from _open(proc)
        asked = proc._asked("review/start")
        assert asked["params"] == {"threadId": "t", "target": {"type": "uncommittedChanges"}}
        yield json.dumps({"id": asked["id"], "result": {"turn": {"id": "r"}}})
        # The reviewer's own turn, which is not the one this worker waits on.
        yield _event("turn/started", turn={"id": "inner"})
        item = {"type": "exitedReviewMode", "id": "r", "review": "Looks solid"}
        yield _event("item/completed", turnId="r", item=item)
        yield _turn_done("r")

    _proc, _said, complete, failed = _run(
        monkeypatch, play, request=("review/start", {"target": {"type": "uncommittedChanges"}})
    )
    assert not failed and complete == ["Looks solid"]


def test_a_stopped_goal_is_paused_before_its_turn_is_interrupted():
    proc = _Proc(lambda _proc: iter(()))
    server = agent_backends.CodexServer(proc)
    server.confirm_interrupt = lambda *_args: True
    worker = CodexWorker(
        "", "t", ".", "default",
        on_session=lambda _s: None, on_started=lambda: None, on_activity=lambda *_: None,
        on_complete=lambda _t: None, on_failed=lambda _m: None, on_done=lambda: None,
    )  # fmt: skip
    worker._server, worker._thread_id = server, "t"
    worker._turn_id, worker._turn_requested, worker._goal = "turn", True, "active"
    worker.cancel()
    methods = [json.loads(line)["method"] for line in proc.stdin.written]
    assert methods == ["thread/goal/set", "turn/interrupt"]
    assert proc.sent("thread/goal/set")[0]["params"] == {"threadId": "t", "status": "paused"}


def test_speed_and_skills_travel_with_the_message(monkeypatch):
    def play(proc):
        resume = proc._asked("thread/resume")
        yield json.dumps({"id": resume["id"], "result": {"thread": {"id": "t"}}})
        turn = proc._asked("turn/start")
        assert turn["params"]["serviceTier"] == "priority"
        assert turn["params"]["input"][1:] == [{"type": "skill", "name": "s", "path": "p"}]
        yield json.dumps({"id": turn["id"], "result": {"turn": {"id": "a"}}})
        yield _turn_done("a")

    _proc, _said, complete, failed = _run(
        monkeypatch, play, service_tier="priority", skills=(("s", "p"),)
    )
    assert complete == [""] and not failed


def test_a_side_chat_copies_the_whole_conversation(monkeypatch):
    def play(proc):
        fork = proc._asked("thread/fork")
        assert fork["params"] == {"threadId": "source", "excludeTurns": True}
        yield json.dumps({"id": fork["id"], "result": {"thread": {"id": "t"}}})
        turn = proc._asked("turn/start")
        yield json.dumps({"id": turn["id"], "result": {"turn": {"id": "a"}}})
        yield _turn_done("a")

    _proc, _said, complete, failed = _run(monkeypatch, play, session=None, fork_source="source")
    assert complete and not failed


def test_mentioned_skills_come_from_the_enabled_ones(monkeypatch):
    row = {"name": "fix", "path": "p", "description": "Fix things", "enabled": True}
    off = {"name": "off", "path": "q", "description": "", "enabled": False}
    found = agent_backends._codex_skill_rows({"data": [{"skills": [row, off]}]})
    assert found == {"fix": ("Fix things", "p")}
    monkeypatch.setitem(agent_backends._codex_skill_lists, "folder", found)
    assert agent_backends.codex_mentioned_skills("$fix and $off, not a$fix", "folder") == (
        ("fix", "p"),
    )


@pytest.mark.parametrize(
    "model,expected", [("m", {"fast": "priority"}), ("other", {}), ("", {"fast": "priority"})]
)
def test_speeds_are_the_ones_the_model_offers(model, expected):
    rows = [
        {"id": "m", "isDefault": True, "serviceTiers": [{"id": "priority", "name": "Fast"}]},
        {"id": "other", "serviceTiers": []},
    ]
    assert agent_backends._codex_speed_rows({"data": rows}, model) == expected


def _codex_panel():
    tab = panel(app.BACKEND_CODEX)
    tab._worker = None
    for name in ("_codex_task_command", "_codex_goal", "_start_codex_request", "open_codex_review",
                 "_codex_only"):  # fmt: skip
        setattr(tab, name, getattr(app.SessionPanel, name).__get__(tab))
    return tab


def test_goal_and_review_commands_start_their_own_requests():
    tab = _codex_panel()
    tab.prompt.SetValue("/goal make tests pass")
    tab._on_send()
    assert tab.sent[-1][3]["request"] == (
        "thread/goal/set",
        {"objective": "make tests pass", "status": "active"},
    )
    tab._worker = None
    tab.prompt.SetValue("/review look for races")
    tab._on_send()
    assert tab.sent[-1][3]["request"] == (
        "review/start",
        {"target": {"type": "custom", "instructions": "look for races"}},
    )


def test_a_review_from_the_menu_keeps_the_draft_and_its_files():
    tab = _codex_panel()
    tab.prompt.SetValue("half a message")
    tab._attachments = ["notes.txt"]
    tab.open_codex_review("look for races")
    assert "notes.txt" not in tab.sent[-1][0]
    assert tab.prompt.GetValue() == "half a message" and tab._attachments == ["notes.txt"]


def test_a_side_chat_tab_copies_the_conversation_and_its_settings(tmp_path, monkeypatch):
    with _running_app():
        frame = _frame(monkeypatch, tmp_path)
        try:
            monkeypatch.setattr(app, "announce", lambda _text: None)
            source = frame.notebook.GetPage(0)
            source._backend = source._session_backend = app.BACKEND_CODEX
            source._session_id, source.mode, source._codex_tier = "thread", "plan", "priority"
            frame._open_codex_side_chat(source, "")
            side = frame.notebook.GetPage(1)
            assert side.selected_backend() == app.BACKEND_CODEX
            assert side.mode == "plan" and side._codex_tier == "priority"
            assert side._pending_recovery.fork_source == "thread"
            assert side._session_id is None
            assert side.tab_title.startswith("Side: ")
        finally:
            frame.Destroy()


def test_a_goal_is_not_started_over_a_running_turn():
    tab = _codex_panel()
    tab._worker = object()
    tab.prompt.SetValue("/goal make tests pass")
    assert tab._codex_task_command("/goal make tests pass") is True
    assert tab.sent == [] and tab.prompt.GetValue() == "/goal make tests pass"


def test_other_text_still_goes_to_codex():
    assert _codex_panel()._codex_task_command("/goals are good") is False


def test_a_goal_reads_aloud():
    goal = {"objective": "o.", "status": "active", "tokensUsed": 1200, "timeUsedSeconds": 61}
    assert app._codex_goal_line(goal) == "Goal active: o. 1,200 tokens and 1 minute used"
    assert app._codex_goal_line({}).startswith("No goal is set")
