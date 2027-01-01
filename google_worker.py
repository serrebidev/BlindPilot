"""Gemini CLI and Antigravity CLI workers for BlindPilot.

One turn is one process, the way Command Code's is: both CLIs answer a single
prompt in their headless mode and exit, and the conversation travels to the
next turn by id.

Gemini CLI (measured at 0.62.0)::

    gemini --output-format stream-json --skip-trust --approval-mode <mode>
           [--model <m>] [--resume <session id>]        <prompt on stdin>

    {"type":"init","session_id":"...","model":"auto"}
    {"type":"message","role":"assistant","content":"Hel","delta":true}
    {"type":"tool_use","tool_name":"read_file","tool_id":"...","parameters":{...}}
    {"type":"tool_result","tool_id":"...","status":"success","output":"..."}
    {"type":"error","severity":"error","message":"..."}
    {"type":"result","status":"success"|"error","error":{...},"stats":{...}}

Antigravity CLI over ACP (measured at 1.6.1)::

    agy acp        (the Agent Client Protocol's JSON-RPC stdio server)

    -> {"id":1,"method":"initialize",...}
    -> {"id":2,"method":"session/new"|"session/resume",...}
    -> {"id":3,"method":"session/prompt","params":{"sessionId":"...",
        "prompt":[{"type":"text","text":"..."}]}}
    <- {"method":"session/update","params":{"update":{
        "sessionUpdate":"agent_message_chunk","content":{...}}}}
    <- {"id":9,"method":"session/request_permission",...}   (mid-turn)
    <- {"id":3,"result":{"stopReason":"end_turn"}}

ACP replaced agy's print mode (the 1.2.17 shape) because a permission
question can only be answered while the turn is running: BlindPilot puts
``session/request_permission`` in front of the person the way it answers
Claude Code's permission requests, and lets the permission mode answer on
its own where the mode already decides. Print mode's one-shot process
could only be told the answer in advance.

The prompt travels on stdin for Gemini; over ACP it is the session/prompt
request. agy's plain ``-p "<prompt>"`` waits for a sign-in that a windowed
run cannot give it, failing at once with a result naming the problem.

An event this file does not know is ignored rather than spoken: both CLIs add
bookkeeping events between releases, and the answer and the tool steps are
what a listener needs.

Copyright (c) 2026 doubletaponair and BlindPilot contributors.
Based on the original Claude Code Reader application by doubletaponair:
https://github.com/doubletaponair/claude-code-reader
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time
from typing import Optional

from owned_process import owned_popen
from agent_backends import (
    BACKEND_ANTIGRAVITY,
    BACKEND_GEMINI,
    SUBAGENT_COMPLETED,
    SUBAGENT_FAILED,
    SUBAGENT_RUNNING,
    _tool_use_label,
    _TurnWorker,
    find_backend_cli,
    subprocess_env,
)
from process_utils import (
    end_process_group,
    no_window_kwargs,
    own_group_kwargs,
    read_stderr_lines,
    windows_shutdown_words,
)
from markdown_rows import SentenceStreamer
from localization import tr

_BYPASS_MODE = "bypassPermissions"
_STDERR_KEEP = 40

# The window's permission vocabulary in Gemini CLI's --approval-mode words.
_GEMINI_APPROVAL = {
    _BYPASS_MODE: "yolo",
    "acceptEdits": "auto_edit",
    "auto": "auto_edit",
    "plan": "plan",
    "default": "default",
    "dontAsk": "default",
}

# The ACP session modes Antigravity offers for the modes BlindPilot has a
# name for. Set only when the session actually offers the value, so a CLI
# that renamed its modes keeps working with permission questions asked.
_ANTIGRAVITY_ACP_MODE = {
    "acceptEdits": "accept-edits",
    "auto": "accept-edits",
    "plan": "plan",
}

# Both CLIs' tool names mapped to Claude Code's, so a step reads "Reading
# a.txt" rather than "view_file". Gemini CLI's come from its bundle at 0.62.0;
# Antigravity's from the tool list its init event reports at 1.2.17.
_CLAUDE_TOOL_NAMES = {
    # Gemini CLI
    "read_file": "Read",
    "read_many_files": "Read",
    "write_file": "Write",
    "replace": "Edit",
    "run_shell_command": "Bash",
    "glob": "Glob",
    "grep_search": "Grep",
    "google_web_search": "WebSearch",
    "web_fetch": "WebFetch",
    "write_todos": "TodoWrite",
    "invoke_agent": "Task",
    # Antigravity CLI
    "view_file": "Read",
    "write_to_file": "Write",
    "replace_file_content": "Edit",
    "multi_replace_file_content": "Edit",
    "sed_file": "Edit",
    "notebook_edit": "NotebookEdit",
    "run_command": "Bash",
    "find_by_name": "Glob",
    "search_web": "WebSearch",
    "read_url_content": "WebFetch",
    "invoke_subagent": "Task",
    "browser_subagent": "Task",
}

# Parameter names, case-insensitively, mapped to the ones the labeller reads.
# Antigravity's tools inherit Windsurf's PascalCase (AbsolutePath, CommandLine).
_PARAM_ALIASES = {
    "file_path": ("file_path", "absolute_path", "absolutepath", "targetfile", "path"),
    "path": ("dir_path", "directorypath", "searchdirectory", "searchpath", "path"),
    "command": ("command", "commandline"),
    "pattern": ("pattern", "query"),
    "url": ("url",),
    "query": ("query",),
    "content": ("content", "codecontent"),
    "old_string": ("old_string", "targetcontent"),
    "new_string": ("new_string", "replacementcontent"),
    "description": ("description", "task", "prompt"),
}


def _labelled_params(params: object) -> dict:
    """The tool input with its keys renamed to the ones the labeller knows."""
    if not isinstance(params, dict):
        return {}
    lowered = {str(key).casefold(): value for key, value in params.items()}
    renamed: dict = {}
    for target, candidates in _PARAM_ALIASES.items():
        for candidate in candidates:
            value = lowered.get(candidate)
            if isinstance(value, str) and value.strip():
                renamed[target] = value
                break
    return renamed


def tool_label(name: str, params: object) -> str:
    """The spoken step for a tool call, phrased the way Claude's are."""
    renamed = _labelled_params(params)
    if name in ("list_directory", "list_dir"):
        folder = os.path.basename(
            str(renamed.get("path") or renamed.get("file_path") or "").rstrip("/\\")
        )
        return tr("Listing {folder}", folder=folder) if folder else tr("Listing a folder")
    return _tool_use_label(_CLAUDE_TOOL_NAMES.get(name, name), renamed)


_SIGN_IN_HINT = (
    " Sign in with your Google account: choose Model, Manage Backends, pick "
    "{label}, and choose Sign In."
)


# Google's answer, since June 2026, to Gemini CLI signed in with a personal
# Google account (IneligibleTierError, UNSUPPORTED_CLIENT). Only an API key or
# Vertex AI set up in Gemini CLI itself still works.
_GEMINI_SHUT_OFF = "no longer supported for Gemini Code Assist for individuals"
_GEMINI_SHUT_OFF_MESSAGE = (
    "Google no longer lets Gemini CLI sign in with a personal Google account, "
    "and points people to Antigravity CLI instead. Switch the Backend to "
    "Antigravity CLI, which signs in with the same Google account. Gemini CLI "
    "still works with a Gemini API key or Vertex AI set up in Gemini CLI itself."
)


def _signed_out(reason: str) -> bool:
    lowered = reason.casefold()
    return any(
        words in lowered
        for words in ("authentication", "authorization", "not logged in", "log in", "sign in")
    )


def _chunk_text(content: object) -> str:
    """The text of an ACP content block or list of blocks, or "".

    A block is ``{"type": "text", "text": ...}``; a tool result carries a
    list whose items wrap one block each as ``{"type": "content",
    "content": {...}}``. Anything else is not spoken here.
    """
    if isinstance(content, dict):
        if isinstance(content.get("text"), str):
            return content["text"]
        return _chunk_text(content.get("content"))
    if isinstance(content, list):
        return "".join(_chunk_text(item) for item in content)
    return ""


def _output_text(value: object) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, (dict, list)):
        try:
            return json.dumps(value, ensure_ascii=False)
        except (TypeError, ValueError):
            return ""
    return ""


class _GoogleTurnWorker(_TurnWorker):
    """One headless turn of a Google CLI: start, stream, report, end."""

    _install_hint = ""

    def __init__(self, *args, additional_dirs: tuple[str, ...] = (), **kwargs) -> None:
        self._additional_dirs = tuple(additional_dirs or ())
        super().__init__(*args, **kwargs)

    def _setup(self) -> None:
        self._proc: Optional[subprocess.Popen] = None
        self._error_lines: list[str] = []
        self._error_lock = threading.Lock()
        self._stderr_thread: Optional[threading.Thread] = None
        self._parts: list[str] = []
        self._fed_parts = 0
        self._answer_streamer = SentenceStreamer(self._say)
        self._started_notified = False
        self._session_seen = ""
        self._completed = False

    # -- what the window drives ---------------------------------------------

    def steer(self, text: str) -> bool:
        # One process answers one prompt; a second message waits its turn.
        return False

    def cancel(self) -> None:
        self._cancelled = True
        proc = self._proc
        if proc is not None:
            end_process_group(proc)

    # -- what each CLI supplies ---------------------------------------------

    def _command(self, binary: str) -> list[str]:
        raise NotImplementedError

    def _stdin_text(self) -> str:
        raise NotImplementedError

    def _env(self, binary: str) -> dict[str, str]:
        # The CLI signs itself in from the Google credentials it cached; no
        # key is handed to an agent turn.
        return subprocess_env(binary)

    # Not `_handle`: from Python 3.13 threading.Thread sets that attribute in
    # __init__, which hid the method and broke every frame.
    def _handle_frame(self, frame: dict) -> None:
        raise NotImplementedError

    # -- the turn ---------------------------------------------------------------

    def _do_run(self) -> None:
        if self._cancelled:
            return
        binary = find_backend_cli(self._backend)
        if not binary:
            self._fail(tr(self._install_hint))
            return
        try:
            proc = owned_popen(  # noqa: S603 - fixed argv, no shell
                self._command(binary),
                cwd=self._cwd or None,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                encoding="utf-8",
                errors="replace",
                env=self._env(binary),
                **own_group_kwargs(),
                **no_window_kwargs(),
            )
        except (OSError, ValueError) as exc:
            self._fail(tr("Could not start {label}: {error}", label=self._label(), error=exc))
            return
        self._proc = proc
        if self._cancelled:
            end_process_group(proc)
            return
        self._stderr_thread = threading.Thread(target=self._read_stderr, args=(proc,), daemon=True)
        self._stderr_thread.start()
        self._send(proc)
        self._read(proc)
        self._finish(proc)

    def _label(self) -> str:
        return "Gemini CLI" if self._backend == BACKEND_GEMINI else "Antigravity CLI"

    def _send(self, proc: subprocess.Popen) -> None:
        stdin = proc.stdin
        if stdin is None:
            return
        try:
            stdin.write(self._stdin_text())
            stdin.flush()
        except (OSError, ValueError):
            pass
        finally:
            try:
                stdin.close()
            except (OSError, ValueError):
                pass

    def _read_stderr(self, proc: subprocess.Popen) -> None:
        read_stderr_lines(proc.stderr, self._error_lines, _STDERR_KEEP, self._error_lock)

    def _read(self, proc: subprocess.Popen) -> None:
        stdout = proc.stdout
        if stdout is None:
            return
        for raw in stdout:
            if self._cancelled:
                break
            line = raw.strip()
            if not line.startswith("{"):
                continue
            try:
                frame = json.loads(line)
            except ValueError:
                continue
            if isinstance(frame, dict):
                self._handle_frame(frame)

    def _join_stderr_reader(self) -> None:
        """Wait for the stderr reader to finish, once.

        Every path out of the process has to take this. The reader ends on
        the child's stderr reaching EOF, which only happens once the child is
        reaped; left unjoined it outlives the turn, and closing the pipe under
        it raises in the thread rather than quietly ending it.
        """
        reader = self._stderr_thread
        self._stderr_thread = None
        if reader is not None:
            reader.join(timeout=5)

    def _finish(self, proc: subprocess.Popen) -> None:
        code: Optional[int] = None
        try:
            code = proc.wait(timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            end_process_group(proc)
            try:
                code = proc.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                code = None
        if self._cancelled:
            self._join_stderr_reader()
            if not self._settled.is_set():
                self._release_all()
                self._settled.set()
                self._on_complete("".join(self._parts).strip() or tr("Stopped"))
            return
        if self._completed or self._settled.is_set():
            self._join_stderr_reader()
            return
        self._join_stderr_reader()
        from google_backend import readable_error

        with self._error_lock:
            tail = list(self._error_lines)
        detail = ""
        for line in reversed(tail):
            # Node stack frames name functions like throwIneligibleError.
            if "error" in line.casefold() and not line.startswith("at "):
                detail = readable_error(line)
                break
        if _GEMINI_SHUT_OFF in detail:
            self._fail(tr(_GEMINI_SHUT_OFF_MESSAGE))
            return
        shutdown = windows_shutdown_words(code, self._label())
        if shutdown:
            message = shutdown
        else:
            message = tr("{label} stopped before the turn completed", label=self._label())
            message += tr(" (exit code {code}).", code=code) if code else "."
        if detail:
            message = f"{message} {detail}"
        # Gemini CLI exits 41 when it has no sign-in it can use headless.
        if _signed_out(detail) or (self._backend == BACKEND_GEMINI and code == 41):
            message += tr(_SIGN_IN_HINT, label=self._label())
        self._fail(message[:600])

    def _teardown(self) -> None:
        proc = self._proc
        if proc is None:
            return
        if proc.poll() is None:
            end_process_group(proc)
        self._join_stderr_reader()
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            close = getattr(stream, "close", None)
            if close is None:
                continue
            try:
                close()
            except (OSError, ValueError):
                pass
        try:
            proc.wait(timeout=5)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
        self._proc = None

    # -- shared reporting -----------------------------------------------------

    def _remember_session(self, session: str) -> None:
        if session and session != self._session_seen:
            self._session_seen = session
            self._on_session(session)

    def _notify_started(self) -> None:
        if not self._started_notified:
            self._started_notified = True
            self._accepting_input.set()
            self._on_started()

    def _say(self, text: str) -> None:
        self._on_activity("assistant", text)

    def _feed_streamer(self) -> None:
        # Only the parts the streamer has not seen yet: joining every part
        # on every delta made a long answer cost the square of its length.
        while self._fed_parts < len(self._parts):
            self._answer_streamer.feed(self._parts[self._fed_parts])
            self._fed_parts += 1

    def _add_text(self, text: str) -> None:
        if not text:
            return
        self._parts.append(text)
        self._feed_streamer()

    def _release_all(self) -> None:
        self._feed_streamer()
        self._answer_streamer.flush()

    def _end_paragraph(self) -> None:
        """Close the paragraph a message ended on, so the next one starts fresh."""
        self._release_all()
        text = "".join(self._parts)
        if text.strip() and not text.endswith("\n\n"):
            self._parts.append("\n\n")
            self._fed_parts = len(self._parts)

    def _complete(self, final: str) -> None:
        self._release_all()
        text = final.strip() or "".join(self._parts).strip()
        self._completed = True
        self._settled.set()
        self._on_complete(text or tr("Finished with nothing to say."))


class GeminiWorker(_GoogleTurnWorker):
    """Run one Gemini CLI turn, reporting it through BlindPilot's callbacks."""

    _backend = BACKEND_GEMINI
    _install_hint = "Gemini CLI is not installed. Run: npm install -g @google/gemini-cli"

    def _setup(self) -> None:
        super()._setup()
        self._tools: dict[str, str] = {}
        self._in_text = False

    def _command(self, binary: str) -> list[str]:
        command = [
            binary,
            "--output-format",
            "stream-json",
            # BlindPilot was pointed at this folder; the folder-trust prompt
            # has nobody to answer it in a windowed run.
            "--skip-trust",
            "--approval-mode",
            _GEMINI_APPROVAL.get(self._permission_mode, "default"),
        ]
        if self._model:
            command += ["--model", self._model]
        if self._session_id:
            command += ["--resume", self._session_id]
        if self._additional_dirs:
            command += ["--include-directories", ",".join(self._additional_dirs)]
        return command

    def _stdin_text(self) -> str:
        # Headless mode starts because stdin is not a terminal; the whole of
        # stdin is the prompt, so a message beginning with "-" is never a flag.
        return self._prompt.rstrip("\n") + "\n"

    def _handle_frame(self, frame: dict) -> None:
        kind = str(frame.get("type") or "")
        if kind == "init":
            self._remember_session(str(frame.get("session_id") or ""))
            self._notify_started()
        elif kind == "message":
            if frame.get("role") != "assistant":
                return
            self._notify_started()
            self._in_text = True
            self._add_text(str(frame.get("content") or ""))
        elif kind == "tool_use":
            if self._in_text:
                self._in_text = False
                self._end_paragraph()
            name = str(frame.get("tool_name") or tr("tool"))
            tool_id = str(frame.get("tool_id") or "")
            if tool_id:
                self._tools[tool_id] = name
            params = frame.get("parameters")
            if name == "invoke_agent" and tool_id:
                renamed = _labelled_params(params)
                self._on_subagent(
                    tool_id,
                    str(renamed.get("description") or tr("agent"))[:80],
                    SUBAGENT_RUNNING,
                    "",
                )
            self._on_activity("tool", tool_label(name, params))
        elif kind == "tool_result":
            tool_id = str(frame.get("tool_id") or "")
            name = self._tools.pop(tool_id, tr("tool"))
            if name == "invoke_agent" and tool_id:
                self._on_subagent(tool_id, "", SUBAGENT_COMPLETED, tr("Finished"))
            if frame.get("status") == "error":
                error = frame.get("error")
                message = error.get("message") if isinstance(error, dict) else error
                first = str(message or "").strip().splitlines()
                self._on_activity(
                    "tool",
                    tr("Failed: {name}: {reason}", name=name, reason=first[0][:200])
                    if first
                    else tr("Failed: {name}", name=name),
                )
                return
            output = _output_text(frame.get("output")).strip()
            if output:
                self._on_activity("result", output)
        elif kind == "error":
            from google_backend import readable_error

            message = readable_error(frame.get("message"))
            if message:
                self._on_activity("notice", message)
        elif kind == "result":
            self._result(frame)

    def _result(self, frame: dict) -> None:
        if str(frame.get("status") or "") == "success":
            self._complete("")
            return
        from google_backend import readable_error

        error = frame.get("error")
        message = error.get("message") if isinstance(error, dict) else error
        reason = readable_error(message) or tr("Gemini CLI reported an error.")
        if _GEMINI_SHUT_OFF in reason:
            self._release_all()
            self._fail(tr(_GEMINI_SHUT_OFF_MESSAGE))
            return
        if _signed_out(reason):
            reason += tr(_SIGN_IN_HINT, label="Gemini CLI")
        self._release_all()
        self._fail(tr("Gemini CLI: {reason}", reason=reason)[:600])


class _AcpFailed(Exception):
    """An ACP exchange ended without an answer worth reporting as a turn."""


class AntigravityWorker(_GoogleTurnWorker):
    """Run one Antigravity turn over ACP, reporting it through the callbacks.

    One ``agy acp`` process serves the turn: initialize, open the session
    (resume the stored one, or a fresh one when agy no longer knows it),
    apply the model, effort and mode the session offers, then one
    ``session/prompt`` whose updates stream the answer and whose
    ``session/request_permission`` questions are answered mid-turn.
    """

    _backend = BACKEND_ANTIGRAVITY
    _install_hint = (
        "Antigravity CLI is not installed. Install it from "
        "https://antigravity.google/docs/cli/install/ and try again."
    )

    _HANDSHAKE_TIMEOUT = 60

    def _setup(self) -> None:
        super()._setup()
        # ACP is bidirectional on one pair of pipes: a reader thread queues
        # agy's frames while this thread sends requests and waits on answers.
        # None on the queue is agy's stdout reaching EOF.
        self._frames: queue.Queue = queue.Queue()
        self._write_lock = threading.Lock()
        # The send helper is _acp_request, not _request: _TurnWorker stores
        # the Codex request tuple as self._request, which would shadow it.
        self._next_id = 0
        self._acp_session = ""
        self._tools: dict[str, str] = {}
        self._announced_tools: set[str] = set()
        self._in_text = False

    def _command(self, binary: str) -> list[str]:
        return [binary, "acp"]

    # -- what the window drives ---------------------------------------------

    def cancel(self) -> None:
        self._cancelled = True
        proc = self._proc
        if proc is not None and proc.poll() is None:
            if self._acp_session:
                try:
                    self._send_frame(
                        {
                            "jsonrpc": "2.0",
                            "method": "session/cancel",
                            "params": {"sessionId": self._acp_session},
                        }
                    )
                except _AcpFailed:
                    pass
            end_process_group(proc)

    # -- the turn -------------------------------------------------------------

    def _do_run(self) -> None:
        if self._cancelled:
            return
        binary = find_backend_cli(self._backend)
        if not binary:
            self._fail(tr(self._install_hint))
            return
        try:
            proc = owned_popen(  # noqa: S603 - fixed argv, no shell
                self._command(binary),
                cwd=self._cwd or None,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                encoding="utf-8",
                errors="replace",
                env=self._env(binary),
                **own_group_kwargs(),
                **no_window_kwargs(),
            )
        except (OSError, ValueError) as exc:
            self._fail(tr("Could not start {label}: {error}", label=self._label(), error=exc))
            return
        self._proc = proc
        if self._cancelled:
            end_process_group(proc)
            return
        self._stderr_thread = threading.Thread(target=self._read_stderr, args=(proc,), daemon=True)
        self._stderr_thread.start()
        threading.Thread(target=self._read_frames, args=(proc,), daemon=True).start()
        try:
            outcome, detail = self._serve()
        except _AcpFailed as exc:
            outcome, detail = "error", str(exc)
        if outcome == "error":
            self._release_all()
            self._fail(detail[:600])
        if outcome != "eof" and proc.stdin is not None:
            # The server runs until its input ends, and the turn is not over
            # until the server is.
            try:
                with self._write_lock:
                    proc.stdin.close()
            except (OSError, ValueError):
                pass
        # "eof" keeps _finish's stderr reading: agy died mid-turn, and its
        # last stderr lines are the only account of why.
        self._finish(proc)

    def _initialize_acp(self) -> None:
        self._call(
            "initialize",
            {
                "protocolVersion": 1,
                "clientCapabilities": {
                    "fs": {"readTextFile": False, "writeTextFile": False},
                    "terminal": False,
                },
                "clientInfo": {"name": "BlindPilot", "version": ""},
            },
        )

    def _serve(self) -> tuple[str, str]:
        self._initialize_acp()
        opened = self._open_session()
        self._acp_session = str(opened.get("sessionId") or "")
        if not self._acp_session:
            return "error", tr("Antigravity did not return a session ID.")
        self._remember_session(self._acp_session)
        self._apply_options(opened)
        request_id = self._acp_request(
            "session/prompt",
            {
                "sessionId": self._acp_session,
                "prompt": [{"type": "text", "text": self._prompt}],
            },
        )
        while True:
            frame = self._next_frame()
            if frame is None:
                return "eof", ""
            if frame.get("id") == request_id and "method" not in frame:
                return self._prompt_outcome(frame)
            self._dispatch(frame)

    def _prompt_outcome(self, frame: dict) -> tuple[str, str]:
        error = frame.get("error")
        if isinstance(error, dict):
            from google_backend import readable_error

            reason = readable_error(error.get("message")) or tr("Antigravity reported an error.")
            if _signed_out(reason):
                reason += tr(_SIGN_IN_HINT, label="Antigravity CLI")
            return "error", tr("Antigravity CLI: {reason}", reason=reason)
        result = frame.get("result")
        stop = str(result.get("stopReason") or "") if isinstance(result, dict) else ""
        if stop == "end_turn":
            self._complete("")
            return "done", ""
        if stop == "cancelled" and self._cancelled:
            return "eof", ""
        return "error", tr(
            "Antigravity CLI: the turn ended with stop reason {stop}.", stop=stop or tr("unknown")
        )

    def _open_session(self) -> dict:
        params: dict = {
            "cwd": self._cwd or os.getcwd(),
            "mcpServers": [],
        }
        if self._session_id:
            try:
                return self._call("session/resume", {"sessionId": self._session_id, **params})
            except _AcpFailed:
                # A stored id agy no longer knows (print mode's conversation
                # ids included) opens fresh rather than failing the turn;
                # the new session id replaces it through _remember_session.
                self._on_activity(
                    "tool",
                    tr(
                        "Antigravity could not reopen this conversation, so this message starts a "
                        "new one. It does not know what was said before."
                    ),
                )
        return self._call("session/new", params)

    def _apply_options(self, opened: dict) -> None:
        """Set the model, effort and mode, but only what the session offers."""
        configs = opened.get("configOptions")
        by_id: dict[str, dict] = {}
        if isinstance(configs, list):
            for config in configs:
                if isinstance(config, dict) and isinstance(config.get("id"), str):
                    by_id[config["id"]] = config

        def offered(config_id: str) -> list[str]:
            values: list[str] = []
            options = by_id.get(config_id, {}).get("options")
            if isinstance(options, list):
                for option in options:
                    if isinstance(option, dict) and isinstance(option.get("value"), str):
                        values.append(option["value"])
            return values

        def set_option(config_id: str, value: str) -> None:
            current = by_id.get(config_id, {}).get("currentValue")
            if value not in offered(config_id) or current == value:
                return
            try:
                self._call(
                    "session/set_config_option",
                    {
                        "sessionId": self._acp_session,
                        "configId": config_id,
                        "value": value,
                    },
                )
            except _AcpFailed:
                pass

        if self._model:
            set_option("model", self._model)
        if self._effort:
            effort = self._effort
            if effort == "max" and "max" not in offered("thought_level"):
                effort = "xhigh"
            set_option("thought_level", effort)
        desired_mode = _ANTIGRAVITY_ACP_MODE.get(self._permission_mode, "")
        if desired_mode:
            set_option("mode", desired_mode)
            modes = opened.get("modes")
            available = modes.get("availableModes") if isinstance(modes, dict) else None
            mode_ids = (
                [
                    str(mode.get("id"))
                    for mode in available
                    if isinstance(mode, dict) and isinstance(mode.get("id"), str)
                ]
                if isinstance(available, list)
                else []
            )
            current_mode = str(modes.get("currentModeId") or "") if isinstance(modes, dict) else ""
            if desired_mode in mode_ids and current_mode != desired_mode:
                try:
                    self._call(
                        "session/set_mode",
                        {"sessionId": self._acp_session, "modeId": desired_mode},
                    )
                except _AcpFailed:
                    pass

    # -- transport ------------------------------------------------------------

    def _read_frames(self, proc: subprocess.Popen) -> None:
        stdout = proc.stdout
        try:
            if stdout is not None:
                for raw in stdout:
                    line = raw.strip()
                    if not line.startswith("{"):
                        continue
                    try:
                        frame = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(frame, dict):
                        self._frames.put(frame)
        finally:
            self._frames.put(None)

    def _next_frame(self, deadline: Optional[float] = None) -> Optional[dict]:
        while True:
            wait = 1.0
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise _AcpFailed(tr("Antigravity did not answer in time."))
                wait = min(wait, remaining)
            try:
                return self._frames.get(timeout=wait)
            except queue.Empty:
                if deadline is not None and time.monotonic() >= deadline:
                    raise _AcpFailed(tr("Antigravity did not answer in time.")) from None

    def _send_frame(self, frame: dict) -> None:
        proc = self._proc
        stdin = proc.stdin if proc is not None else None
        if stdin is None:
            raise _AcpFailed(tr("Antigravity stopped before the turn completed."))
        try:
            with self._write_lock:
                stdin.write(json.dumps(frame, ensure_ascii=False) + "\n")
                stdin.flush()
        except (OSError, ValueError) as exc:
            raise _AcpFailed(tr("Could not send to Antigravity.")) from exc

    def _acp_request(self, method: str, params: dict) -> int:
        self._next_id += 1
        self._send_frame(
            {"jsonrpc": "2.0", "id": self._next_id, "method": method, "params": params}
        )
        return self._next_id

    def _call(self, method: str, params: dict) -> dict:
        """One request/response exchange, answering agy's questions meanwhile."""
        request_id = self._acp_request(method, params)
        deadline = time.monotonic() + self._HANDSHAKE_TIMEOUT
        while True:
            frame = self._next_frame(deadline)
            if frame is None:
                raise _AcpFailed(tr("Antigravity stopped before answering."))
            if frame.get("id") == request_id and "method" not in frame:
                error = frame.get("error")
                if isinstance(error, dict):
                    from google_backend import readable_error

                    reason = readable_error(error.get("message")) or str(error)
                    raise _AcpFailed(tr("Antigravity CLI: {reason}", reason=reason))
                result = frame.get("result")
                return result if isinstance(result, dict) else {}
            self._dispatch(frame)

    def _dispatch(self, frame: dict) -> None:
        method = str(frame.get("method") or "")
        if "id" in frame and method:
            # A request from agy to BlindPilot.
            if method == "session/request_permission":
                self._answer_permission(frame)
            else:
                # Client capabilities were declined at initialize, so this
                # should not arrive; refuse it the way FastChat does.
                self._send_frame(
                    {
                        "jsonrpc": "2.0",
                        "id": frame["id"],
                        "error": {"code": -32601, "message": "Unsupported request"},
                    }
                )
            return
        if method == "session/update":
            params = frame.get("params")
            update = params.get("update") if isinstance(params, dict) else None
            if isinstance(update, dict):
                self._update(update)

    # -- streamed updates -------------------------------------------------------

    def _update(self, update: dict) -> None:
        kind = str(update.get("sessionUpdate") or "")
        if kind == "agent_message_chunk":
            self._notify_started()
            self._in_text = True
            self._add_text(_chunk_text(update.get("content")))
        elif kind == "tool_call":
            self._tool_started(update)
        elif kind == "tool_call_update":
            self._tool_finished(update)
        # agent_thought_chunk, plan, usage and the rest are progress nobody
        # needs read aloud here, the way print mode's other step types were.

    def _tool_payload(self, update: dict) -> dict:
        for key in ("rawInput", "args"):
            value = update.get(key)
            if isinstance(value, dict):
                return value
        return {}

    def _tool_started(self, update: dict) -> None:
        self._notify_started()
        if self._in_text:
            self._in_text = False
            self._end_paragraph()
        tool_id = str(update.get("toolCallId") or "")
        name = str(update.get("name") or tr("tool"))
        if tool_id:
            self._tools[tool_id] = name
            if tool_id in self._announced_tools:
                return
            self._announced_tools.add(tool_id)
        if tool_id and name in ("invoke_subagent", "browser_subagent"):
            title = str(update.get("title") or name)[:80]
            self._on_subagent(tool_id, title, SUBAGENT_RUNNING, "")
        self._on_activity("tool", tool_label(name, self._tool_payload(update)))

    def _tool_finished(self, update: dict) -> None:
        status = str(update.get("status") or "")
        if status not in ("completed", "failed"):
            return
        tool_id = str(update.get("toolCallId") or "")
        name = self._tools.pop(tool_id, str(update.get("name") or tr("tool")))
        if tool_id and name in ("invoke_subagent", "browser_subagent"):
            self._on_subagent(
                tool_id,
                "",
                SUBAGENT_COMPLETED if status == "completed" else SUBAGENT_FAILED,
                tr("Finished") if status == "completed" else tr("Failed"),
            )
        output = _chunk_text(update.get("content")) or _output_text(update.get("rawOutput"))
        if status == "failed":
            first = output.strip().splitlines()
            self._on_activity(
                "tool",
                tr("Failed: {name}: {reason}", name=name, reason=first[0][:200])
                if first
                else tr("Failed: {name}", name=name),
            )
        elif output.strip():
            self._on_activity("result", output.strip())

    # -- permission questions ---------------------------------------------------

    def _answer_permission(self, frame: dict) -> None:
        """Answer one mid-turn ``session/request_permission`` from agy.

        The permission mode decides on its own where it already did in print
        mode: bypass allows for the session, accept-edits allows this once,
        plan refuses. Anything else is put in front of the person through
        the same callback Claude Code's worker uses, and denied when nobody
        is there to ask.
        """
        params = frame.get("params")
        params = params if isinstance(params, dict) else {}
        by_kind: dict[str, str] = {}
        options = params.get("options")
        if isinstance(options, list):
            for option in options:
                if not isinstance(option, dict):
                    continue
                kind = str(option.get("kind") or "")
                option_id = str(option.get("optionId") or "")
                if kind and option_id and kind not in by_kind:
                    by_kind[kind] = option_id

        def pick(*kinds: str) -> str:
            for kind in kinds:
                if by_kind.get(kind):
                    return by_kind[kind]
            return ""

        chosen = ""
        if not self._cancelled:
            mode = self._permission_mode
            if mode == _BYPASS_MODE:
                chosen = pick("allow_always", "allow_once")
            elif mode in ("acceptEdits", "auto"):
                chosen = pick("allow_once", "allow_always")
            elif mode in ("plan", "dontAsk"):
                chosen = pick("reject_once", "reject_always")
            elif self._on_permission is not None:
                tool_call = params.get("toolCall")
                tool_call = tool_call if isinstance(tool_call, dict) else {}
                name = str(tool_call.get("name") or tr("tool"))
                payload = self._tool_payload(tool_call)
                answer = self._on_permission(
                    tool_label(name, payload), {**payload, "_reason": ""}, []
                )
                if answer.get("behavior") == "allow":
                    always = answer.get("updatedPermissions") or answer.get("always")
                    chosen = (
                        pick("allow_always", "allow_once")
                        if always
                        else pick("allow_once", "allow_always")
                    )
                else:
                    chosen = pick("reject_once", "reject_always")
            else:
                chosen = pick("reject_once", "reject_always")
        outcome = (
            {"outcome": "selected", "optionId": chosen} if chosen else {"outcome": "cancelled"}
        )
        self._send_frame(
            {
                "jsonrpc": "2.0",
                "id": frame["id"],
                "result": {"outcome": outcome},
            }
        )


def read_antigravity_history(
    session_id: str = "", cwd: str = ""
) -> tuple[list[dict], list[tuple[bool, str]]]:
    """Use ACP on a history worker, without starting a turn or granting permissions."""
    sessions: list[dict] = []
    chunks: list[tuple[bool, str]] = []
    errors: list[str] = []

    class HistoryReader(AntigravityWorker):
        _HANDSHAKE_TIMEOUT = 12

        def _serve(self) -> tuple[str, str]:
            self._initialize_acp()
            if session_id:
                self._call(
                    "session/load",
                    {"sessionId": session_id, "cwd": cwd or os.getcwd(), "mcpServers": []},
                )
            else:
                result = self._call("session/list", {})
                if isinstance(result.get("sessions"), list):
                    sessions.extend(result["sessions"])
            self._complete("Read")
            return "done", ""

        def _update(self, update: dict) -> None:
            kind = update.get("sessionUpdate")
            content = update.get("content")
            if kind not in ("user_message_chunk", "agent_message_chunk") or not isinstance(
                content, dict
            ):
                return
            text = content.get("text")
            if content.get("type") == "text" and isinstance(text, str) and text:
                chunks.append((kind == "user_message_chunk", text))

    reader = HistoryReader(
        "",
        session_id,
        "",
        "plan",
        on_session=lambda _: None,
        on_started=lambda: None,
        on_activity=lambda *_: None,
        on_complete=lambda _: None,
        on_failed=errors.append,
        on_done=lambda: None,
    )
    reader.run()
    if errors:
        return [], []
    return sessions, chunks
