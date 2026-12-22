"""Stopping one Claude background task, and putting Claude's file edits back."""

from __future__ import annotations

import subprocess
import threading

import agent_backends
import claude_session


def _bare_session() -> claude_session.ClaudeSession:
    """A session object without a process: only the task bookkeeping is used."""
    session = claude_session.ClaudeSession.__new__(claude_session.ClaudeSession)
    session._state = threading.Lock()
    session._running_tasks = {}
    session._background_ids = set()
    session._finished_tasks = {}
    return session


def test_the_reader_keeps_every_running_task_until_the_cli_says_it_ended():
    """Agents and background shells both count, so the list stays right
    between turns, when no worker is reading the stream."""
    session = _bare_session()
    session._note_task(
        {"type": "system", "subtype": "task_started", "task_id": "t1", "description": "Run tests"}
    )
    session._note_task(
        {"type": "system", "subtype": "task_started", "task_id": "t2", "task_type": "local_bash"}
    )
    session._note_task({"type": "assistant", "task_id": "t3"})
    assert session.running_tasks() == [("t1", "Run tests"), ("t2", "local_bash")]

    session._note_task({"type": "system", "subtype": "task_notification", "task_id": "t1"})
    assert session.running_tasks() == [("t2", "local_bash")]


def test_a_moved_task_stays_readable_after_a_final_patch_or_notification():
    session = _bare_session()

    def send(task_id, subtype, **fields):
        session._note_task({"type": "system", "subtype": subtype, "task_id": task_id, **fields})

    send("a", "task_started", description="Run server")
    send("b", "task_started", description="Monitor", is_backgrounded=True)
    send("c", "task_started", description="Foreground")
    send("a", "task_updated", patch={"is_backgrounded": True})
    send("c", "task_notification", status="completed")
    assert session.task_list() == [
        ("a", "Run server", "running in background"),
        ("b", "Monitor", "running in background"),
    ]
    send("a", "task_updated", patch={"status": "killed"})
    send("a", "task_notification", status="stopped")
    send("b", "task_notification", status="failed")
    assert session.running_tasks() == []
    assert session.task_list() == [("b", "Monitor", "failed"), ("a", "Run server", "stopped")]


def test_background_request_and_clean_task_output(monkeypatch):
    session = _bare_session()
    asked = []

    def answer(subtype, **fields):
        asked.append((subtype, fields))
        output = "\x1b[31mred\x1b[0m\r\n1%\r100%"
        return {"subtype": "success", "response": {"output": output, "truncated": True}}

    monkeypatch.setattr(session, "send_control", answer)
    assert session.background_tasks()
    assert session.task_output("task") == "Only the end of the output is available.\n\nred\n100%"
    assert asked == [("background_tasks", {}), ("get_task_output", {"task_id": "task"})]
    monkeypatch.setattr(session, "send_control", lambda *args, **kwargs: None)
    assert not session.background_tasks()
    assert "could not" in session.task_output("task")


def test_stop_task_names_only_the_chosen_task(monkeypatch):
    session = _bare_session()
    asked: list[tuple[str, dict]] = []

    def answer(subtype, timeout=None, **fields):
        asked.append((subtype, fields))
        return {"subtype": "success"}

    monkeypatch.setattr(session, "send_control", answer, raising=False)
    assert session.stop_task("t2")
    assert asked == [("stop_task", {"task_id": "t2"})]

    monkeypatch.setattr(session, "send_control", lambda *a, **k: None, raising=False)
    assert not session.stop_task("t2")


def test_every_claude_process_keeps_file_checkpoints():
    env = claude_session.claude_env("claude")
    assert env[claude_session.CHECKPOINT_VAR] == "1"
    assert env.get("PATH")


def _fake_run(monkeypatch, returncode: int, stdout: str = "", stderr: str = ""):
    calls: list[dict] = []

    def run(argv, **kwargs):
        calls.append({"argv": argv, **kwargs})
        return subprocess.CompletedProcess(argv, returncode, stdout, stderr)

    monkeypatch.setattr(claude_session.subprocess, "run", run)
    # The first look at the login shell's PATH is a `subprocess.run` of its own.
    monkeypatch.setattr(agent_backends, "login_shell_path_dirs", list)
    return calls


SESSION = "269bb9c3-ad48-4144-ae26-17e2f2af5508"
MESSAGE = "e6986a05-2a0e-459e-a893-d326cc681aa8"


def test_rewind_runs_the_cli_with_checkpoints_on_and_reports_success(monkeypatch):
    calls = _fake_run(monkeypatch, 0, stdout=f"Files rewound to state at message {MESSAGE}\n")
    ok, said = claude_session.rewind_files("claude", "C:/work", SESSION, MESSAGE)
    assert ok and "put back" in said
    (call,) = calls
    assert call["argv"] == ["claude", "-p", "--resume", SESSION, "--rewind-files", MESSAGE]
    assert call["env"][claude_session.CHECKPOINT_VAR] == "1"
    assert call["cwd"] == "C:/work"


def test_rewind_without_checkpoints_says_so_in_words(monkeypatch):
    _fake_run(
        monkeypatch,
        1,
        stderr="Warning: claude.ai MCP servers blocked\nError: File rewinding is not enabled.\n",
    )
    ok, said = claude_session.rewind_files("claude", "", SESSION, MESSAGE)
    assert not ok
    assert said == "Claude Code kept no file checkpoints for this conversation."


def test_rewind_refuses_ids_that_are_not_ids(monkeypatch):
    calls = _fake_run(monkeypatch, 0)
    ok, said = claude_session.rewind_files("claude", "", SESSION, "--dangerous")
    assert not ok and calls == []
    ok, _said = claude_session.rewind_files("claude", "", "", MESSAGE)
    assert not ok and calls == []
