"""What Command Code 1.100.3 does, measured against a stand-in model in December 2026."""

from types import SimpleNamespace

import pytest

import agent_backends
import commandcode_backend
import commandcode_worker
from test_commandcode_worker import _FakeProcess, _event, _result, _run, worker_env  # noqa: F401


def _lines(*events):
    return [_event({"type": "run_start", "sessionId": "s1"}), *map(_event, events)]


OK = _result(subtype="success", sessionId="s1", finalText="Done.")


@pytest.mark.parametrize(
    "mode, closed",
    [
        ("default", True),
        ("acceptEdits", True),
        ("auto", True),
        ("plan", False),
        ("dontAsk", False),
        ("bypassPermissions", False),
    ],
)
def test_powershell_is_not_a_way_round_the_print_mode_block(monkeypatch, mode, closed):
    monkeypatch.delenv("COMMANDCODE_POWERSHELL_TOOL", raising=False)
    env = commandcode_worker._commandcode_env("command-code", mode)
    assert (env.get("COMMANDCODE_POWERSHELL_TOOL") == "0") is closed


def test_new_events_are_said_in_words_or_not_at_all(worker_env):  # noqa: F811
    worker_env["proc"] = _FakeProcess(
        lines=[
            *_lines(
                {"type": "api_retry", "attempt": 3, "error": "slow down", "delayMs": 1000},
                {"type": "notice", "level": "info", "message": "Left 2 older images out."},
                {"type": "continuation_recovery", "kind": "empty"},
                {"type": "run_error", "error": {"message": "x"}},
                {"type": "mod_error", "modId": "rtk", "error": "it broke"},
            ),
            OK,
        ]
    )
    _worker, rec = _run()
    assert rec.activity("tool") == [
        "Command Code is retrying (attempt 3): slow down",
        "mod_error: it broke",
    ]
    assert rec.activity("notice") == ["Left 2 older images out."]


def test_an_error_is_said_once_and_without_the_todo_warning(worker_env):  # noqa: F811
    error = 'Error: Authentication failed. Please run "cmdc login" first.'
    worker_env["proc"] = _FakeProcess(
        lines=[*_lines(), _result(subtype="error", sessionId="s1", error=error)],
        returncode=3,
        stderr=["--tools-enable: todo_write needs the todos mod, which is disabled.", error],
    )
    _worker, rec = _run()
    assert rec.texts("failed") == [
        f"Command Code is not signed in. Type /login, then try again. {error}"
    ]


def test_an_agent_left_in_the_background_is_not_shown_as_running(monkeypatch, worker_env):  # noqa: F811
    reports = []
    worker_env["proc"] = _FakeProcess(
        lines=[
            *_lines(
                {"type": "subagent_start", "toolCallId": "c1", "subagentType": "general"},
                {
                    "type": "subagent_progress",
                    "toolCallId": "c1",
                    "toolName": "shell_command",
                    "toolInput": "echo child",
                },
            ),
            OK,
        ]
    )
    _run(on_subagent=lambda *report: reports.append(report))
    assert reports[1][3] == "Running: echo child"
    assert reports[-1][:3] == ("c1", "", agent_backends.SUBAGENT_STOPPED)


HELP = """Usage
cmd <command> [options]
Slash Commands
/import [claude|codex|cursor]
Import your setup from another coding agent
/context                          Show context window usage and breakdown
Keyboard Shortcuts
/                                 Open command menu
"""


def test_the_command_list_comes_from_the_consoles_own_help(monkeypatch):
    """1.100 no longer lists slash commands in `--help`."""
    monkeypatch.setattr(commandcode_backend, "_CONSOLE_COMMANDS", [])
    found = SimpleNamespace(find_backend_cli=lambda _backend: "command-code")
    monkeypatch.setattr(commandcode_backend, "agent_backends", found)
    monkeypatch.setattr(commandcode_backend, "_probe", lambda *_a: (0, "Usage\n"))
    monkeypatch.setattr(commandcode_backend, "commandcode_console_command", lambda *_a: HELP)
    assert commandcode_backend.commandcode_console_commands("/work") == [
        ("/import", "Import your setup from another coding agent"),
        ("/context", "Show context window usage and breakdown"),
    ]


def test_a_console_command_closes_its_console_and_keeps_its_columns(monkeypatch):
    closed = []

    class Terminal:
        def close(self, force=False):
            closed.append(force)

    chunks = iter(["/init\x1b[12GSet up\r\n" + "x\r\n" * 70])
    hidden = SimpleNamespace(
        find_backend_cli=lambda _backend: "command-code",
        _spawn_freebuff_pty=lambda *_a: (Terminal(), lambda _wait: next(chunks, "")),
    )
    monkeypatch.setattr(commandcode_backend, "agent_backends", hidden)
    text = commandcode_backend.commandcode_console_command("/help", "/work", quiet_seconds=-2)
    assert text.splitlines()[0] == "/init      Set up"
    assert closed == [True]


def test_npms_wrapper_is_replaced_by_the_program_it_starts(tmp_path):
    script = tmp_path / "node_modules" / "command-code" / "dist" / "index.mjs"
    script.parent.mkdir(parents=True)
    script.touch()
    (tmp_path / "node.exe").touch()
    wrapper = str(tmp_path / "command-code.cmd")
    assert commandcode_backend.commandcode_program(wrapper) == [
        str(tmp_path / "node.exe"),
        str(script),
    ]
    assert commandcode_backend.commandcode_program("/bin/command-code") == ["/bin/command-code"]
