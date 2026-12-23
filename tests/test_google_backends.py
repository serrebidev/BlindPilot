# SPDX-License-Identifier: MIT
"""Gemini CLI and Antigravity CLI: commands, streams, keys and settings.

The stream shapes below are the ones the real CLIs wrote (Gemini CLI 0.62.0,
agy's ACP at 1.6.1), copied from runs against them, so a test here fails when
this adapter stops reading what the CLIs actually say.
"""

from __future__ import annotations

import json
import stat
import sys
import threading
import textwrap
import time
from pathlib import Path

import pytest

import agent_backends
import google_backend
import google_worker
from accessible_ai.providers.chat_completions import is_gemini_chat_model
from agent_backends import (
    BACKEND_ANTIGRAVITY,
    BACKEND_GEMINI,
    backend_auth_ok,
    normalize_backend,
)
from backend_workers import worker_type
from google_worker import AntigravityWorker, GeminiWorker


class Recorder:
    def __init__(self) -> None:
        self.sessions: list[str] = []
        self.activity: list[tuple[str, str]] = []
        self.completed: list[str] = []
        self.failed: list[str] = []
        self.subagents: list[tuple] = []
        self.permission_answers: list[dict] = []
        self.permission_asks: list[tuple] = []
        self.started = 0
        self.done = 0

    def _permission(self, tool, payload, suggestions):
        self.permission_asks.append((tool, payload, suggestions))
        if self.permission_answers:
            return self.permission_answers.pop(0)
        return {"behavior": "deny", "message": "No answer queued."}

    def callbacks(self) -> dict:
        return {
            "on_session": self.sessions.append,
            "on_started": self._started,
            "on_activity": lambda kind, text: self.activity.append((kind, text)),
            "on_complete": self.completed.append,
            "on_failed": self.failed.append,
            "on_done": self._done,
            "on_permission": self._permission,
            "on_subagent": lambda *report: self.subagents.append(report),
        }

    def _started(self) -> None:
        self.started += 1

    def _done(self) -> None:
        self.done += 1

    def said(self) -> str:
        return "".join(text for kind, text in self.activity if kind == "assistant")


def _worker(cls, recorder: Recorder, *, mode="bypassPermissions", session=None, **kwargs):
    return cls("Fix the bug", session, "/project", mode, **kwargs, **recorder.callbacks())


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setattr(agent_backends.Path, "home", classmethod(lambda _cls: tmp_path))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    return tmp_path


def _gemini_signed_in(home: Path, account: str = "") -> None:
    gemini = home / ".gemini"
    gemini.mkdir(exist_ok=True)
    (gemini / "settings.json").write_text(
        json.dumps({"security": {"auth": {"selectedType": "oauth-personal"}}}), encoding="utf-8"
    )
    (gemini / "oauth_creds.json").write_text(json.dumps({"refresh_token": "r"}), encoding="utf-8")
    if account:
        (gemini / "google_accounts.json").write_text(
            json.dumps({"active": account}), encoding="utf-8"
        )


# -- registration ------------------------------------------------------------


def test_names_resolve_to_the_new_backends():
    assert normalize_backend("Gemini CLI") == BACKEND_GEMINI
    assert normalize_backend("agy") == BACKEND_ANTIGRAVITY
    assert normalize_backend("Google Antigravity") == BACKEND_ANTIGRAVITY
    assert worker_type(BACKEND_GEMINI) is GeminiWorker
    assert worker_type(BACKEND_ANTIGRAVITY) is AntigravityWorker


def test_agy_is_found_where_its_windows_installer_puts_it(monkeypatch, tmp_path):
    monkeypatch.setattr(agent_backends.platform, "system", lambda: "Windows")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert tmp_path / "agy" / "bin" / "agy.exe" in agent_backends._fallback_cli_paths("agy")


# -- commands ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("bypassPermissions", "yolo"),
        ("acceptEdits", "auto_edit"),
        ("plan", "plan"),
        ("default", "default"),
    ],
)
def test_gemini_command_maps_the_permission_mode(mode, expected):
    worker = _worker(GeminiWorker, Recorder(), mode=mode)
    command = worker._command("gemini")
    assert command[:5] == [
        "gemini",
        "--output-format",
        "stream-json",
        "--skip-trust",
        "--approval-mode",
    ]
    assert command[5] == expected


def test_gemini_command_carries_model_and_session():
    worker = _worker(GeminiWorker, Recorder(), session="abc-123", model="flash")
    command = worker._command("gemini")
    assert command[-4:] == ["--model", "flash", "--resume", "abc-123"]
    # The prompt is stdin, never an argument.
    assert "Fix the bug" not in command
    assert worker._stdin_text() == "Fix the bug\n"


def test_antigravity_command_is_the_acp_server():
    # Model, effort, session and mode travel over ACP after startup, never
    # as argv: the process is the protocol server and nothing else.
    worker = _worker(
        AntigravityWorker,
        Recorder(),
        mode="plan",
        session="conv-1",
        model="gemini-3.8-flash-high",
        effort="xhigh",
        additional_dirs=("/other",),
    )
    assert worker._command("agy") == ["agy", "acp"]


# -- Gemini CLI stream ---------------------------------------------------------


def test_gemini_stream_becomes_a_spoken_turn():
    recorder = Recorder()
    worker = _worker(GeminiWorker, recorder)
    frames = [
        {"type": "init", "session_id": "s-1", "model": "auto"},
        {"type": "message", "role": "user", "content": "Fix the bug\n"},
        {"type": "message", "role": "assistant", "content": "Reading it now. ", "delta": True},
        {
            "type": "tool_use",
            "tool_name": "read_file",
            "tool_id": "t1",
            "parameters": {"file_path": "/project/app.py"},
        },
        {"type": "tool_result", "tool_id": "t1", "status": "success", "output": "print(1)"},
        {
            "type": "tool_use",
            "tool_name": "run_shell_command",
            "tool_id": "t2",
            "parameters": {"command": "pytest"},
        },
        {
            "type": "tool_result",
            "tool_id": "t2",
            "status": "error",
            "error": {"type": "TOOL_EXECUTION_ERROR", "message": "exit 1"},
        },
        {"type": "message", "role": "assistant", "content": "Fixed.", "delta": True},
        {"type": "result", "status": "success", "stats": {}},
    ]
    for frame in frames:
        worker._handle_frame(frame)
    assert recorder.sessions == ["s-1"]
    assert recorder.started == 1
    tools = [text for kind, text in recorder.activity if kind == "tool"]
    assert tools == ["Reading app.py", "Running: pytest", "Failed: run_shell_command: exit 1"]
    assert ("result", "print(1)") in recorder.activity
    assert recorder.completed == ["Reading it now. \n\nFixed."]
    assert "Fix the bug" not in recorder.said()


def test_gemini_error_result_says_the_one_sentence_that_matters():
    recorder = Recorder()
    worker = _worker(GeminiWorker, recorder)
    message = (
        '[API Error: {"error":{"message":"{\\n  \\"error\\": {\\n    \\"code\\": 400,\\n'
        '    \\"message\\": \\"API key not valid. Please pass a valid API key.\\",\\n'
        '    \\"status\\": \\"INVALID_ARGUMENT\\"\\n  }\\n}\\n","code":400}}]'
    )
    worker._handle_frame({"type": "init", "session_id": "s"})
    worker._handle_frame(
        {"type": "result", "status": "error", "error": {"type": "unknown", "message": message}}
    )
    assert recorder.failed == ["Gemini CLI: API key not valid. Please pass a valid API key."]
    assert recorder.completed == []


def test_readable_error_takes_the_sentence_from_each_shape_it_is_given():
    """The extractor itself, one input per pattern it reads.

    The worker tests above drive one path end to end; these hold the three
    shapes and the fallback, so a change to any one regex fails on its own
    input rather than only on whichever worker happened to feed it.
    """
    nested = '{"error": {\\"message\\": \\"Quota exceeded for this account.\\"}}'
    assert google_backend.readable_error(nested) == "Quota exceeded for this account."

    go_map = "HTTP 429: map[locale:en-US message:API key not valid. Please pass a valid API key.]"
    assert (
        google_backend.readable_error(go_map) == "API key not valid. Please pass a valid API key."
    )

    plain = "Message: Please retry later, Status: RESOURCE_EXHAUSTED"
    assert google_backend.readable_error(plain) == "Please retry later"

    # Nothing recognised: the first line, bounded, rather than the whole dump.
    assert google_backend.readable_error("first line\nsecond line") == "first line"
    assert google_backend.readable_error("x" * 400) == "x" * 300
    assert google_backend.readable_error("") == ""
    assert google_backend.readable_error(None) == ""


# -- Antigravity stream --------------------------------------------------------


def _acp_update(kind, **fields):
    update = {"sessionUpdate": kind, **fields}
    return {
        "jsonrpc": "2.0",
        "method": "session/update",
        "params": {"sessionId": "conv-1", "update": update},
    }


def test_antigravity_stream_becomes_a_spoken_turn():
    recorder = Recorder()
    worker = _worker(AntigravityWorker, recorder)
    frames = [
        _acp_update(
            "agent_message_chunk",
            content={"type": "text", "text": "Looking. "},
        ),
        _acp_update(
            "tool_call",
            toolCallId="t1",
            name="view_file",
            rawInput={"AbsolutePath": "/project/main.go"},
        ),
        _acp_update(
            "tool_call_update",
            toolCallId="t1",
            status="completed",
            content=[{"type": "content", "content": {"type": "text", "text": "package main"}}],
        ),
        _acp_update(
            "tool_call",
            toolCallId="t2",
            name="run_command",
            rawInput={"CommandLine": "go test ./..."},
        ),
        _acp_update(
            "tool_call_update",
            toolCallId="t2",
            status="failed",
            content={"type": "text", "text": "exit status 1"},
        ),
        _acp_update(
            "agent_message_chunk",
            content={"type": "text", "text": "Done."},
        ),
    ]
    for frame in frames:
        worker._dispatch(frame)
    outcome, _detail = worker._prompt_outcome({"id": 9, "result": {"stopReason": "end_turn"}})
    assert outcome == "done"
    tools = [text for kind, text in recorder.activity if kind == "tool"]
    assert tools == [
        "Reading main.go",
        "Running: go test ./...",
        "Failed: run_command: exit status 1",
    ]
    assert ("result", "package main") in recorder.activity
    assert recorder.completed == ["Looking. \n\nDone."]


def test_antigravity_end_turn_without_words_says_so():
    recorder = Recorder()
    worker = _worker(AntigravityWorker, recorder)
    outcome, _detail = worker._prompt_outcome({"id": 1, "result": {"stopReason": "end_turn"}})
    assert outcome == "done"
    assert recorder.completed == ["Finished with nothing to say."]


def test_antigravity_failures_are_readable():
    recorder = Recorder()
    worker = _worker(AntigravityWorker, recorder)
    # Copied shape from an agy run with an invalid key.
    error = (
        "agent executor error: generating and executing: Error 400, Message: API key not valid. "
        "Please pass a valid API key., Status: INVALID_ARGUMENT, Details: [map[@type:"
        "type.googleapis.com/google.rpc.LocalizedMessage locale:en-US message:API key not valid. "
        "Please pass a valid API key.]]"
    )
    outcome, detail = worker._prompt_outcome({"id": 1, "error": {"message": error}})
    assert outcome == "error"
    assert detail == "Antigravity CLI: API key not valid. Please pass a valid API key."


def test_antigravity_signed_out_says_how_to_sign_in():
    recorder = Recorder()
    worker = _worker(AntigravityWorker, recorder)
    _outcome, detail = worker._prompt_outcome(
        {"id": 1, "error": {"message": "authentication failed or timed out"}}
    )
    assert "Sign in with your Google account" in detail


# -- Antigravity permission questions ------------------------------------------


class _SentStdin:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def write(self, text: str) -> None:
        self.lines.append(text)

    def flush(self) -> None:
        pass

    def answer(self) -> dict:
        return json.loads(self.lines[-1])


class _SentProc:
    def __init__(self) -> None:
        self.stdin = _SentStdin()


def _permission_frame() -> dict:
    return {
        "id": 42,
        "method": "session/request_permission",
        "params": {
            "sessionId": "conv-1",
            "toolCall": {
                "toolCallId": "t1",
                "name": "run_command",
                "rawInput": {"CommandLine": "go test ./..."},
            },
            "options": [
                {"optionId": "once", "kind": "allow_once"},
                {"optionId": "always", "kind": "allow_always"},
                {"optionId": "no", "kind": "reject_once"},
            ],
        },
    }


def _permission_worker(recorder: Recorder, mode: str, **kwargs):
    # _worker merges the recorder's callbacks last, so an on_permission
    # override goes on the worker afterwards instead of through it.
    on_permission = kwargs.pop("on_permission", recorder._permission)
    worker = _worker(AntigravityWorker, recorder, mode=mode, **kwargs)
    worker._on_permission = on_permission
    proc = _SentProc()
    worker._proc = proc  # type: ignore[assignment]
    return worker, proc


def _chosen(proc: _SentProc) -> str:
    answer = proc.stdin.answer()
    assert answer["id"] == 42
    return answer["result"]["outcome"].get("optionId", "")


def test_antigravity_permission_asks_the_person_in_default_mode():
    recorder = Recorder()
    recorder.permission_answers = [{"behavior": "allow"}]
    worker, proc = _permission_worker(recorder, "default")
    worker._answer_permission(_permission_frame())
    assert _chosen(proc) == "once"
    tool, payload, _suggestions = recorder.permission_asks[0]
    assert tool == "Running: go test ./..."
    assert payload["CommandLine"] == "go test ./..."


def test_antigravity_permission_allow_always_selects_always():
    recorder = Recorder()
    recorder.permission_answers = [
        {"behavior": "allow", "updatedPermissions": [{"type": "addRules"}]}
    ]
    worker, proc = _permission_worker(recorder, "default")
    worker._answer_permission(_permission_frame())
    assert _chosen(proc) == "always"


def test_antigravity_permission_deny_rejects_once():
    recorder = Recorder()
    recorder.permission_answers = [{"behavior": "deny", "message": "No."}]
    worker, proc = _permission_worker(recorder, "default")
    worker._answer_permission(_permission_frame())
    assert _chosen(proc) == "no"


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("bypassPermissions", "always"),
        ("acceptEdits", "once"),
        ("plan", "no"),
        ("dontAsk", "no"),
    ],
)
def test_antigravity_permission_mode_answers_without_asking(mode, expected):
    recorder = Recorder()

    def refuse(_tool, _payload, _suggestions):
        raise AssertionError("the mode decides; nobody should be asked")

    worker, proc = _permission_worker(recorder, mode, on_permission=refuse)
    worker._answer_permission(_permission_frame())
    assert _chosen(proc) == expected
    assert recorder.permission_asks == []


def test_antigravity_permission_without_anybody_to_ask_is_rejected():
    recorder = Recorder()
    worker, proc = _permission_worker(recorder, "default", on_permission=None)
    worker._answer_permission(_permission_frame())
    assert _chosen(proc) == "no"


# -- whole turns against stand-in CLIs ----------------------------------------


def _fake_cli(tmp_path: Path, name: str, lines: list[dict], exit_code: int = 0) -> str:
    """A stand-in CLI that records its argv and stdin, then prints *lines*."""
    script = tmp_path / name
    payload = "\n".join(json.dumps(line) for line in lines)
    script.write_text(
        textwrap.dedent(
            f"""\
            #!{sys.executable}
            import json, sys
            from pathlib import Path
            Path({str(tmp_path / (name + ".args"))!r}).write_text(json.dumps(sys.argv[1:]))
            Path({str(tmp_path / (name + ".stdin"))!r}).write_text(sys.stdin.read())
            print({payload!r})
            sys.exit({exit_code})
            """
        ),
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script)


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in CLI is a shebang script")
def test_a_whole_gemini_turn_runs_on_its_own_sign_in(monkeypatch, tmp_path, home):
    cli = _fake_cli(
        tmp_path,
        "gemini",
        [
            {"type": "init", "session_id": "s-9", "model": "auto"},
            {"type": "message", "role": "assistant", "content": "Hello there.", "delta": True},
            {"type": "result", "status": "success"},
        ],
    )
    monkeypatch.setattr(google_worker, "find_backend_cli", lambda _backend: cli)
    recorder = Recorder()
    worker = GeminiWorker("Say hi", None, str(tmp_path), "default", **recorder.callbacks())
    # An agent turn never carries a key BlindPilot chose; the CLI signs itself in.
    assert "GEMINI_API_KEY" not in worker._env(cli)
    worker.start()
    worker.join(timeout=30)
    assert recorder.completed == ["Hello there."]
    assert recorder.failed == []
    assert recorder.sessions == ["s-9"]
    assert recorder.done == 1
    assert (tmp_path / "gemini.stdin").read_text() == "Say hi\n"


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in CLI is a shebang script")
def test_a_signed_out_gemini_turn_says_how_to_sign_in(monkeypatch, tmp_path, home):
    cli = _fake_cli(tmp_path, "gemini", [], exit_code=41)
    monkeypatch.setattr(google_worker, "find_backend_cli", lambda _backend: cli)
    recorder = Recorder()
    worker = GeminiWorker("Say hi", None, str(tmp_path), "default", **recorder.callbacks())
    worker.start()
    worker.join(timeout=30)
    assert recorder.failed and "Sign in with your Google account" in recorder.failed[0]


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in CLI is a shebang script")
def test_a_gemini_crash_is_reported_with_its_reason(monkeypatch, tmp_path, home):
    cli = _fake_cli(tmp_path, "gemini", [{"type": "init", "session_id": "s"}], exit_code=1)
    monkeypatch.setattr(google_worker, "find_backend_cli", lambda _backend: cli)
    recorder = Recorder()
    worker = GeminiWorker("Say hi", None, str(tmp_path), "default", **recorder.callbacks())
    worker.start()
    worker.join(timeout=30)
    assert recorder.completed == []
    assert recorder.failed == ["Gemini CLI stopped before the turn completed (exit code 1)."]


def test_gemini_shut_off_for_personal_accounts_points_to_antigravity():
    # Real stderr at 0.62.0, June 2026 on: the last "error" line is a stack frame.
    class Exited:
        def wait(self, timeout=None):
            return 1

    recorder = Recorder()
    worker = _worker(GeminiWorker, recorder)
    worker._error_lines = [
        "An unexpected critical error occurred:IneligibleTierError: This client is no "
        "longer supported for Gemini Code Assist for individuals. To continue using "
        "Gemini, please migrate to the Antigravity suite of products",
        "at throwIneligibleOrProjectIdError (file:///gemini-cli/bundle/chunk.js:1:1)",
    ]
    worker._finish(Exited())
    assert recorder.failed and "Antigravity CLI" in recorder.failed[0]
    assert "throwIneligible" not in recorder.failed[0]


def test_a_cancelled_turn_still_joins_the_stderr_reader():
    """The stderr reader is a thread on the child's pipe.

    A turn that settles early (cancelled, or completed by a result frame)
    used to return before touching it, so the thread outlived the turn and
    the pipe was closed underneath it.
    """

    class Exited:
        def wait(self, timeout=None):
            return 0

    ended = threading.Event()

    def read_stderr(_proc):
        time.sleep(0.2)
        ended.set()

    recorder = Recorder()
    worker = _worker(GeminiWorker, recorder)
    reader = threading.Thread(target=read_stderr, args=(object(),), daemon=True)
    worker._stderr_thread = reader
    reader.start()
    worker._cancelled = True
    worker._finish(Exited())
    assert worker._stderr_thread is None
    assert not reader.is_alive()
    assert ended.is_set()
    assert recorder.completed == ["Stopped"]


def _fake_acp_cli(tmp_path: Path) -> str:
    """A stand-in ``agy acp``: resume fails, a fresh session streams one
    answer behind a mid-turn permission question, then it ends."""
    script = tmp_path / "agy"
    body = (
        textwrap.dedent(
            """\
        #!__EXE__
        import json, sys
        from pathlib import Path
        record = Path(__TMP__) / "agy.stdin"
        (Path(__TMP__) / "agy.args").write_text(json.dumps(sys.argv[1:]))

        def send(frame):
            print(json.dumps(frame), flush=True)

        def take():
            line = sys.stdin.readline()
            if not line:
                sys.exit(0)
            frame = json.loads(line)
            with record.open("a", encoding="utf-8") as fh:
                fh.write(line)
            return frame

        def reply(frame_id, result=None, error=None):
            frame = {"jsonrpc": "2.0", "id": frame_id}
            if error is not None:
                frame["error"] = error
            else:
                frame["result"] = result or {}
            send(frame)

        def chunk(sid, text):
            send({
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "sessionId": sid,
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": text},
                    },
                },
            })

        while True:
            frame = take()
            method = frame.get("method")
            if method == "initialize":
                reply(frame["id"], {"protocolVersion": 1})
            elif method == "session/resume":
                reply(frame["id"], error={"code": -32000, "message": "unknown session"})
            elif method == "session/new":
                reply(frame["id"], {"sessionId": "c-1", "configOptions": []})
            elif method == "session/prompt":
                sid = frame["params"]["sessionId"]
                chunk(sid, "Hi.")
                send({
                    "jsonrpc": "2.0",
                    "id": 99,
                    "method": "session/request_permission",
                    "params": {
                        "sessionId": sid,
                        "toolCall": {
                            "toolCallId": "t1",
                            "name": "run_command",
                            "rawInput": {"CommandLine": "go test"},
                        },
                        "options": [
                            {"optionId": "once", "kind": "allow_once"},
                            {"optionId": "no", "kind": "reject_once"},
                        ],
                    },
                })
                take()
                chunk(sid, " Done.")
                reply(frame["id"], {"stopReason": "end_turn"})
        """
        )
        .replace("__EXE__", sys.executable)
        .replace("__TMP__", repr(str(tmp_path)))
    )
    script.write_text(body, encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script)


def test_a_whole_antigravity_turn_runs_over_acp(monkeypatch, tmp_path, home):
    cli = _fake_acp_cli(tmp_path)
    monkeypatch.setattr(google_worker, "find_backend_cli", lambda _backend: cli)
    monkeypatch.setattr(
        AntigravityWorker, "_command", lambda _self, binary: [sys.executable, binary, "acp"]
    )
    recorder = Recorder()
    recorder.permission_answers = [{"behavior": "allow"}]
    worker = AntigravityWorker("Say hi", "c-0", str(tmp_path), "default", **recorder.callbacks())
    worker.start()
    # The server runs until its input ends: the turn must not wait it out.
    worker.join(timeout=8)
    assert not worker.is_alive()
    assert any("could not reopen" in text for _kind, text in recorder.activity)
    assert recorder.completed == ["Hi. Done."]
    # The stored session c-0 was refused, so the fresh c-1 replaced it.
    assert recorder.sessions == ["c-1"]
    sent = [
        json.loads(line)
        for line in (tmp_path / "agy.stdin").read_text(encoding="utf-8").splitlines()
    ]
    methods = [frame.get("method") for frame in sent if "method" in frame]
    assert methods[:3] == ["initialize", "session/resume", "session/new"]
    prompt = next(frame for frame in sent if frame.get("method") == "session/prompt")
    assert prompt["params"]["sessionId"] == "c-1"
    assert prompt["params"]["prompt"] == [{"type": "text", "text": "Say hi"}]
    # The mid-turn question was answered with the person's allow-once.
    reply = next(frame for frame in sent if frame.get("id") == 99)
    assert reply["result"]["outcome"] == {"outcome": "selected", "optionId": "once"}
    assert recorder.permission_asks[0][0] == "Running: go test"
    args = json.loads((tmp_path / "agy.args").read_text())
    assert args == ["acp"]


def test_a_missing_cli_says_how_to_install_it(monkeypatch):
    monkeypatch.setattr(google_worker, "find_backend_cli", lambda _backend: None)
    for cls, words in (
        (GeminiWorker, "npm install -g @google/gemini-cli"),
        (AntigravityWorker, "antigravity.google"),
    ):
        recorder = Recorder()
        worker = cls("hi", None, ".", "default", **recorder.callbacks())
        worker.start()
        worker.join(timeout=10)
        assert recorder.failed and words in recorder.failed[0]


# -- sign-in and settings ------------------------------------------------------


def test_gemini_is_signed_in_once_its_google_sign_in_is_cached(home):
    assert not backend_auth_ok(BACKEND_GEMINI)
    settings = home / ".gemini" / "settings.json"
    settings.parent.mkdir()
    settings.write_text(
        json.dumps({"security": {"auth": {"selectedType": "oauth-personal"}}}), encoding="utf-8"
    )
    # Chosen but not finished: no cached credentials yet.
    assert not backend_auth_ok(BACKEND_GEMINI)
    _gemini_signed_in(home, "someone@example.com")
    assert backend_auth_ok(BACKEND_GEMINI)
    assert google_backend.gemini_account_lines() == [
        "Signed in: yes",
        "Sign-in method: Google account",
        "Account: someone@example.com",
    ]


def test_a_sign_in_somebody_set_up_in_gemini_cli_themselves_counts(home):
    settings = home / ".gemini" / "settings.json"
    settings.parent.mkdir()
    settings.write_text(
        json.dumps({"security": {"auth": {"selectedType": "vertex-ai"}}}), encoding="utf-8"
    )
    assert backend_auth_ok(BACKEND_GEMINI)


def test_an_api_key_in_the_environment_does_not_sign_in_agent_mode(monkeypatch, home):
    monkeypatch.setenv("GEMINI_API_KEY", "chat-key")
    assert not backend_auth_ok(BACKEND_GEMINI)


def test_both_backends_sign_in_in_a_terminal_and_are_watched():
    for backend in (BACKEND_GEMINI, BACKEND_ANTIGRAVITY):
        info = agent_backends.BACKENDS[backend]
        assert info.login_needs_terminal
        assert not info.login_terminal_hidden
        assert info.login_watch_until_signed_in
    assert agent_backends.BACKENDS[BACKEND_GEMINI].login_args == ("--screen-reader",)
    assert agent_backends.BACKENDS[BACKEND_ANTIGRAVITY].login_args == ()


def test_agy_is_signed_in_when_it_lists_models(monkeypatch, home):
    monkeypatch.setattr(agent_backends, "find_backend_cli", lambda _backend: "agy")
    monkeypatch.setattr(
        agent_backends,
        "_probe_backend",
        lambda *_a: (0, "Fetching available models...\nm-1\tModel One\n"),
    )
    assert backend_auth_ok(BACKEND_ANTIGRAVITY)
    assert google_backend.antigravity_account_lines() == [
        "Signed in: yes",
        "Sign-in method: Google account",
    ]


def test_agy_model_list_is_read_from_its_output(monkeypatch, home):
    monkeypatch.setattr(agent_backends, "find_backend_cli", lambda _backend: "agy")
    output = (
        "Fetching available models...\n"
        "gemini-3.8-flash-high\tGemini 3.8 Flash (High)\n"
        "gemini-3.8-flash-low\tGemini 3.8 Flash (Low)\n"
    )
    monkeypatch.setattr(agent_backends, "_probe_backend", lambda *_a: (0, output))
    models, efforts, current, effort, error = google_backend.antigravity_model_options()
    assert models == ["gemini-3.8-flash-high", "gemini-3.8-flash-low"]
    assert efforts == ["low", "medium", "high", "xhigh", "max"]
    assert error == ""
    # Signed out it still exits 0, and the list is empty.
    signed_out = "Fetching available models...\nError: Please sign in to view available models. Launch the CLI without arguments to sign in.\n"
    monkeypatch.setattr(agent_backends, "_probe_backend", lambda *_a: (0, signed_out))
    models, _efforts, _current, _effort, error = google_backend.antigravity_model_options()
    assert models == []
    assert error.startswith("Please sign in")
    assert not google_backend.antigravity_auth_ok()


def test_gemini_models_offer_the_cli_aliases(monkeypatch, home):
    monkeypatch.setattr(agent_backends, "find_backend_cli", lambda _backend: "gemini")
    models, efforts, current, _effort, error = google_backend.gemini_model_options()
    assert models == ["auto", "pro", "flash", "flash-lite"]
    assert efforts == []
    assert current == "auto"
    assert error == ""


def test_only_conversation_models_are_offered():
    assert is_gemini_chat_model("models/gemini-3.8-flash")
    assert is_gemini_chat_model("gemini-3.1-pro-preview")
    assert is_gemini_chat_model("gemma-4-27b-it")
    for name in (
        "gemini-3.8-flash-tts",
        "gemini-3.1-flash-image",
        "gemini-embedding-2-preview",
        "veo-3.1-generate-preview",
        "gemini-3.8-live",
        "gemini-3.5-transcribe",
        "gemini-omni-1.1-flash",
        "gemini-2.5-flash-native-audio-latest",
    ):
        assert not is_gemini_chat_model(name), name


def test_settings_files_name_both_google_clis(tmp_path, home):
    files = {
        (entry.backend, str(entry.path)) for entry in agent_backends.settings_files(str(tmp_path))
    }
    assert (BACKEND_GEMINI, str(home / ".gemini" / "settings.json")) in files
    assert (
        BACKEND_ANTIGRAVITY,
        str(home / ".gemini" / "antigravity-cli" / "settings.json"),
    ) in files


# -- the wizard watching a terminal sign-in -----------------------------------


class _WizardStub:
    def __init__(self, backend: str, step: int) -> None:
        self.backend = backend
        self._step = step
        self.landed: list[tuple] = []

    def __bool__(self) -> bool:
        return True

    def _on_watched_sign_in(self, ticket, backend, step) -> None:
        self.landed.append((ticket, backend, step))


def test_the_wizard_moves_on_when_the_terminal_sign_in_lands(monkeypatch):
    import blindpilot_app

    answers = iter([False, False, True])
    monkeypatch.setattr(blindpilot_app, "backend_auth_ok", lambda _backend: next(answers))
    monkeypatch.setattr(blindpilot_app, "_SIGN_IN_WATCH_INTERVAL", 0.0)
    monkeypatch.setattr(blindpilot_app.wx, "CallAfter", lambda fn, *args: fn(*args))
    wizard = _WizardStub(BACKEND_ANTIGRAVITY, 2)
    blindpilot_app.SetupWizard._watch_for_sign_in(wizard, BACKEND_ANTIGRAVITY, 2)
    assert wizard.landed == [(1, BACKEND_ANTIGRAVITY, 2)]


def test_the_watch_stops_when_the_wizard_leaves_the_step(monkeypatch):
    import blindpilot_app

    wizard = _WizardStub(BACKEND_GEMINI, 2)

    def check(_backend):
        wizard._step = 3  # the person chose Already Signed In meanwhile
        return False

    monkeypatch.setattr(blindpilot_app, "backend_auth_ok", check)
    monkeypatch.setattr(blindpilot_app, "_SIGN_IN_WATCH_INTERVAL", 0.0)
    monkeypatch.setattr(blindpilot_app.wx, "CallAfter", lambda fn, *args: fn(*args))
    blindpilot_app.SetupWizard._watch_for_sign_in(wizard, BACKEND_GEMINI, 2)
    assert wizard.landed == []


def test_a_failed_antigravity_subagent_is_not_reported_as_completed():
    recorder = Recorder()
    worker = AntigravityWorker("hi", None, ".", "default", **recorder.callbacks())
    seen = []
    worker._on_subagent = lambda *args: seen.append(args[2])
    worker._tools["t"] = "invoke_subagent"
    worker._tool_finished({"toolCallId": "t", "status": "failed"})
    assert seen == [google_worker.SUBAGENT_FAILED]


def test_antigravity_updates_itself_rather_than_through_npm(monkeypatch):
    import installers

    ran = []
    monkeypatch.setattr(
        installers.portable_node, "_run_logged_process", lambda argv, _log: ran.append(argv) or 0
    )
    assert installers.UPDATERS["antigravity"]("agy", lambda _line: None)
    assert ran == [["agy", "update"]]
