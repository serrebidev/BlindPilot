"""What codex-cli 0.180.0 was seen to send, and what BlindPilot makes of it.

Every shape here was recorded from the real app-server on 2026-12-25; see
docs/code-audit/codex.md.
"""

from __future__ import annotations

import json
import queue

import pytest

import agent_backends as ab
import codex_requests
from accessible_ai.providers import chatgpt
from test_codex_tasks import _event, _run, _turn_done

REFUSED_MODEL = (
    "The 'gpt-6.3-astra' model is not supported when using Codex with a ChatGPT account."
)
PWSH = "\"C:\\\\Program Files\\\\pwsh.exe\" -Command 'echo one; echo two'"


def _started(proc, turn="now"):
    resume = proc._asked("thread/resume")
    assert resume["params"]["excludeTurns"] is True
    yield json.dumps({"id": resume["id"], "result": {"thread": {"id": "t"}}})
    asked = proc._asked("turn/start")
    yield json.dumps({"id": asked["id"], "result": {"turn": {"id": turn}}})


def _message(turn, item, text, **more):
    return _event(
        "item/completed",
        turnId=turn,
        item={"type": "agentMessage", "id": item, "text": text, **more},
    )


def test_compaction_is_not_mistaken_for_the_turn_before_it(monkeypatch):
    def play(proc):
        resume = proc._asked("thread/resume")
        yield json.dumps({"id": resume["id"], "result": {"thread": {"id": "t"}}})
        asked = proc._asked("thread/compact/start")
        # Repeated by the resume, but read after the compaction was asked for.
        yield _event("thread/tokenUsage/updated", turnId="old", tokenUsage={})
        yield json.dumps({"id": asked["id"], "result": {}})
        yield _event("turn/started", turn={"id": "compaction"})
        yield _turn_done("compaction")

    _proc, _said, complete, failed = _run(monkeypatch, play, compact=True)
    assert (complete, failed) == (["Conversation compacted."], [])


def test_an_answer_that_starts_again_is_kept_once(monkeypatch):
    def play(proc):
        yield from _started(proc)
        yield _event("item/agentMessage/delta", turnId="now", itemId="a", delta="Half an ans")
        error = {"message": "Reconnecting... 1/5", "additionalDetails": "stream closed"}
        yield _event("error", turnId="now", willRetry=True, error=error)
        yield _event("item/agentMessage/delta", turnId="now", itemId="b", delta="Whole answer.")
        yield _message("now", "b", "Whole answer.")
        yield _message("now", "c", "And more.")
        yield _turn_done("now")

    _proc, said, complete, _failed = _run(monkeypatch, play)
    assert complete == ["Whole answer.\n\nAnd more."]
    assert (
        "notice",
        "Codex hit an error and will retry: Reconnecting... 1/5. stream closed",
    ) in said


def test_a_question_asked_without_waiting_is_put_and_its_answer_sent(monkeypatch):
    asked_of_person = []

    def answer(questions):
        asked_of_person.extend(questions)
        return [["Red"]]

    def play(proc):
        yield from _started(proc, "one")
        yield _message(
            "one", "q", "Which?", questions=[{"title": "Which?", "options": ["Red", "Blue"]}]
        )
        yield _turn_done("one")
        while len(proc.sent("turn/start")) < 2:
            pass
        again = proc.sent("turn/start")[1]
        assert again["params"]["input"] == [{"type": "text", "text": "Red"}]
        yield json.dumps({"id": again["id"], "result": {"turn": {"id": "two"}}})
        yield _message("two", "r", "Red it is.")
        yield _turn_done("two")

    _proc, _said, complete, failed = _run(monkeypatch, play, on_question=answer)
    assert [option.label for option in asked_of_person[0].options] == ["Red", "Blue"]
    assert (complete, failed) == (["Which?\n\nRed it is."], [])


def test_an_agent_is_shown_and_its_requests_reach_the_turn(monkeypatch):
    agents = []

    def play(proc):
        yield from _started(proc)
        item = {"type": "subAgentActivity", "id": "x", "agentThreadId": "child"}
        item |= {"agentPath": "/root/count_files", "kind": "started"}
        yield _event("item/started", turnId="now", item=item)
        ask = {"threadId": "child", "turnId": "c", "itemId": "i", "command": PWSH}
        yield json.dumps(
            {"method": "item/commandExecution/requestApproval", "id": 7, "params": ask}
        )
        yield _event("item/started", turnId="now", item={**item, "kind": "completed"})
        yield _turn_done("now")

    seen = []
    monkeypatch.setattr(
        "backend_workers.codex_worker.CodexWorker._handle_server_request",
        lambda _self, message: seen.append(message["id"]),
    )
    _run(monkeypatch, play, on_subagent=lambda *row: agents.append(row))
    assert seen == [7]
    assert agents[0] == ("child", "count files", ab.SUBAGENT_RUNNING, "")
    assert agents[-1][2] == ab.SUBAGENT_COMPLETED


def test_a_failed_command_and_a_silent_turn_are_said(monkeypatch):
    def play(proc):
        yield from _started(proc)
        item = {"type": "commandExecution", "id": "c", "command": PWSH, "exitCode": 3}
        yield _event("item/started", turnId="now", item=item)
        yield _event("item/completed", turnId="now", item=item)
        yield _turn_done("now")

    _proc, said, _complete, _failed = _run(monkeypatch, play)
    assert said == [
        ("tool", "Running: echo one; echo two"),
        ("result", "Exit code 3"),
        ("notice", "Codex finished the turn without saying anything."),
    ]


@pytest.mark.parametrize(
    ("command", "read"),
    [
        (PWSH, "echo one; echo two"),
        ("/bin/zsh -lc 'ls -la'", "ls -la"),
        # Anything but the exact wrapper is read out whole.
        ("bash -x -c ls", "bash -x -c ls"),
        ("python -c 'print(1)'", "python -c 'print(1)'"),
        ("echo 'unclosed", "echo 'unclosed"),
    ],
)
def test_only_the_shell_wrapper_is_left_out_of_a_command(command, read):
    assert ab.codex_command(command) == read


def test_a_file_change_says_which_files_and_what():
    changes = [
        {"path": "new.txt", "kind": {"type": "add"}, "diff": "hello\n"},
        {"path": "old.txt", "kind": {"type": "update", "move_path": "b.txt"}, "diff": "-a\n+b\n"},
    ]
    assert codex_requests.file_change_lines(changes) == [
        "Added: new.txt",
        "Edited: old.txt, moved to b.txt",
    ]
    _tool, payload = codex_requests.approval_request({}, "file change", "", changes)
    assert payload["files"].startswith("Added: new.txt")
    assert "hello" in payload["changes"]


def test_a_new_conversation_stopped_before_its_turn_is_not_resumed(monkeypatch):
    sessions = []

    def play(proc):
        opened = proc._asked("thread/start")
        yield json.dumps({"id": opened["id"], "result": {"thread": {"id": "t"}}})

    monkeypatch.setattr(
        "backend_workers.codex_worker.CodexWorker._ask_for_a_turn", lambda _self: False
    )
    original = ab._TurnWorker.__init__

    def init(self, *args, **options):
        original(self, *args, **{**options, "on_session": sessions.append})

    monkeypatch.setattr(ab._TurnWorker, "__init__", init)
    _run(monkeypatch, play, session=None)
    assert sessions == []


def test_a_rejected_sign_in_says_what_to_do(monkeypatch):
    def play(proc):
        yield from _started(proc)
        error = {
            "message": "unexpected status 401",
            "codexErrorInfo": {"httpConnectionFailed": {"httpStatusCode": 401}},
        }
        yield _event("turn/completed", turn={"id": "now", "status": "failed", "error": error})

    _proc, _said, _complete, failed = _run(monkeypatch, play)
    assert failed[0].startswith("Codex is not signed in. Run `codex login`")


def test_a_refusal_in_json_is_read_as_its_sentence(monkeypatch):
    def play(proc):
        yield from _started(proc)
        error = {"message": '{"detail": "That model is not supported."}'}
        yield _event("turn/completed", turn={"id": "now", "status": "failed", "error": error})

    assert _run(monkeypatch, play)[3] == ["That model is not supported."]


def test_stopping_codex_waits_for_a_plan_sign_in_to_be_renewed(monkeypatch, tmp_path):
    """Killed between the exchange and the save, the account was signed out."""
    monkeypatch.setattr(chatgpt, "app_data_dir", lambda: tmp_path)
    renewing = []

    def end(_proc, timeout=0.0):
        try:
            with chatgpt._cross_process_refresh_lock(5, 0.0):
                renewing.append(True)
        except (chatgpt.ChatGPTError, OSError):
            renewing.append(False)

    monkeypatch.setattr(ab.process_utils, "end_process_group", end)
    server = ab.CodexServer(object())
    server.stop()
    server.plan_account_id = 5
    server.stop()
    assert renewing == [True, False]


def test_limits_are_asked_of_codexs_own_login(monkeypatch, tmp_path):
    started = []

    def start(_binary="", plan_account=None, api_key=""):
        started.append(plan_account)
        raise OSError("no")

    monkeypatch.setattr(ab, "_settings_file", lambda: tmp_path / "config.json")
    assert ab.save_codex_plan_account(ab.PlanAccount(5, "Plan"))
    assert ab.codex_plan_account() is not None
    monkeypatch.setattr(ab, "_start_codex_server", start)
    assert ab.backend_limit_state("codex", "codex")["failed"] is True
    assert started == [None]


def test_accept_edits_asks_about_commands():
    from backend_workers.codex_worker import CodexWorker

    worker = object.__new__(CodexWorker)
    worker._permission_mode = "acceptEdits"
    sent, asked = queue.Queue(), []
    worker._send = sent.put
    worker._on_permission = lambda *row: asked.append(row) or {"behavior": "allow"}
    worker._handle_server_request(
        {"id": 1, "method": "item/commandExecution/requestApproval", "params": {"command": PWSH}}
    )
    assert asked[0][0] == "echo one; echo two"
    assert sent.get_nowait() == {"id": 1, "result": {"decision": "accept"}}


@pytest.mark.parametrize(
    "error",
    [
        # Codex 0.165.0, then 0.160.0, recorded 2026-12-30.
        {"message": REFUSED_MODEL, "codexErrorInfo": "modelNotFound"},
        {
            "message": json.dumps({"status": 400, "error": {"message": REFUSED_MODEL}}),
            "codexErrorInfo": "other",
        },
    ],
)
def test_a_model_refused_to_an_old_codex_names_that_codex(monkeypatch, error):
    def play(proc):
        yield json.dumps({"id": 1, "result": {"userAgent": "blindpilot/0.165.0 (Fedora; x86_64)"}})
        yield from _started(proc)
        yield _event("turn/completed", turn={"id": "now", "status": "failed", "error": error})

    failed = _run(monkeypatch, play)[3][0]
    assert failed.startswith(REFUSED_MODEL)
    assert "BlindPilot ran Codex 0.165.0." in failed
    assert "Manage Backends" in failed
