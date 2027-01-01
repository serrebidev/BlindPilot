"""The Claude turn worker: one BlindPilot turn over the tab's Claude Code process.

A turn no longer owns a process. ``claude_session`` keeps one per tab between
turns; this worker attaches to it, sends the prompt, reads the stream to this
turn's result and detaches. Everything the CLI says on that stream becomes a
callback here -- live activity, questions, subagent reports, the answer -- and
the window marshals each of them back to its own thread.

Split out of ``blindpilot_app.py`` (issue #33) so the window holds the worker
rather than defines it. The protocol, the spoken text and the order of the
callbacks are unchanged by the move.

Copyright (c) 2026 doubletaponair and BlindPilot contributors.
Based on the original Claude Code Reader application by doubletaponair:
https://github.com/doubletaponair/claude-code-reader
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import functools
import logging
import queue
import re
import threading
import time
import webbrowser
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Optional, Sequence

from agent_backends import (
    BACKEND_CLAUDE,
    SUBAGENT_COMPLETED,
    SUBAGENT_FAILED,
    SUBAGENT_RUNNING,
    SubagentReport,
    _tool_use_label,
    claude_limit_warning,
    ignore_subagents,
    subagent_finished_line,
    subagent_line,
)
import backend_pool
import claude_fable
import claude_notices
import claude_session
import claude_signin
import claude_waits
import conversation_edits
from claude_session import _find_claude
import codex_requests
import diagnostics
from localization import tr
from markdown_rows import SentenceStreamer
from process_utils import no_window_kwargs, windows_shutdown_words
from questions import AskQuestions, Question, _questions, question_summary

if TYPE_CHECKING:
    from computer_dialog import ComputerDrive
import remote_sessions
from task_list import CLAUDE_TASK_TOOLS


# The tools Claude Code starts an agent with: Agent now, Task before it.
_CLAUDE_AGENT_TOOLS = ("Agent", "Task")

_FABLE_CREDIT_REQUIRED = (
    "Fable is using usage credits. Use Send to approve a single turn, or change models."
)


def _reported_model(event: dict) -> str:
    """Claude Code's main model, when this event identifies it."""
    if event.get("parent_tool_use_id"):
        return ""
    subtype = event.get("subtype")
    etype = event.get("type")
    if etype == "system" and subtype in ("init", "model_fallback"):
        return str(event.get("fallback_model" if subtype == "model_fallback" else "model") or "")
    if etype == "stream_event":
        inner = event.get("event")
        event = inner if isinstance(inner, dict) and inner.get("type") == "message_start" else {}
    message = event.get("message")
    return str(message.get("model") or "") if isinstance(message, dict) else ""


def _tool_result_text(content: object) -> str:
    """Plain text of a tool's result, whatever shape the CLI delivers it in.

    ``tool_result`` content is sometimes a bare string (most tools) and sometimes
    a list of typed blocks (``{"type": "text", "text": …}`` plus images). We keep
    the text and note any image so the actual *output* of the tool can be shown.
    """
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text":
                parts.append(str(block.get("text") or ""))
            elif block.get("type") == "image":
                parts.append("[image]")
        return "\n".join(p for p in parts if p).strip()
    return ""


# How a refused tool call reads, as against one that simply failed. Claude Code
# flags both with ``is_error`` on the tool result and says nothing else about
# which it was, so the wording is what tells them apart: a permission rule, a
# disabled tool and a PreToolUse hook all refuse, and all three refuse in
# bypassPermissions exactly as they do in any other mode (measured against
# Claude Code on 2026-09-15). A tool that looked for a file and did not find one
# is a different thing and is not called a refusal.
_CLAUDE_REFUSAL_MARKERS = (
    "permission to use",
    "has been denied",
    "permission denied",
    "is disabled for this session",
    "no such tool available",
    "hook error",
    "blocked by",
    "requested permissions",
    "haven't granted it yet",
)

# Said once a turn, when a bypass turn has a tool refused anyway. Somebody who
# chose "bypass permissions" has every reason to read a refusal as a bug.
_CLAUDE_BYPASS_GAP_NOTE = (
    "Bypass does not cover this. Claude Code still applies a permissions.deny rule, a "
    "disabled tool and a PreToolUse hook in bypass, the same way it does in every other mode."
)


def _looks_like_refusal(text: str) -> bool:
    lowered = text.casefold()
    if lowered.lstrip().startswith("exit code"):
        # The command ran. "Permission denied" is then the system's answer to it.
        return False
    return any(marker in lowered for marker in _CLAUDE_REFUSAL_MARKERS)


AUTH_ERROR_MARKERS = (
    "not logged in",
    "not authenticated",
    "please log in",
    "please login",
    "run /login",
    "run `claude /login`",
    "invalid api key",
    "unauthorized",
    "no credentials",
    "missing credentials",
    "authentication required",
    "auth required",
    "oauth token",
)
API_KEY_HINT = (
    "Anthropic did not accept the API key this tab is charged to. Open API Credits to replace "
    "it, or turn API credits off."
)
AUTH_HINT = "Not signed in. Run `claude auth login` in a terminal, then try again."


def _was_refused(event: dict, call_id: object, text: str) -> bool:
    """Whether a failed call was refused, by Claude Code's own account of it.

    An older CLI gives none, which leaves the wording to go by.
    """
    meta = event.get("tool_result_meta")
    for entry in meta if isinstance(meta, list) else []:
        decision = entry.get("permission_decision") if isinstance(entry, dict) else None
        if isinstance(decision, dict) and entry.get("id") == call_id:
            return decision.get("decision") == "reject"
    return _looks_like_refusal(text)


def _agent_answer(event: dict) -> str:
    """A subagent's own report, without the frame the model is given it in."""
    raw = event.get("tool_use_result")
    if not isinstance(raw, dict) or not raw.get("agentId"):
        return ""
    return _tool_result_text(raw.get("content"))


def _looks_like_auth_error(text: str) -> bool:
    if not text:
        return False
    lowered = text.lower()
    return any(marker in lowered for marker in AUTH_ERROR_MARKERS) or bool(
        re.search(r"\b401\b", text)  # Alone: request IDs hold these digits too.
        or claude_signin.ran_out(text)
    )


def _auth_hint(text: str) -> str:
    """What to do about a failed sign-in, for a turn on the subscription."""
    return claude_signin.ended_message() if claude_signin.ran_out(text) else tr(AUTH_HINT)


# The tool Claude Code stops a turn to ask a multiple-choice question with.
ASK_USER_QUESTION_TOOL = "AskUserQuestion"

# What to pass to `--permission-prompt-tool`. "stdio" means "this host answers
# permission prompts on the JSON stream it is already reading", which is what
# makes AskUserQuestion available at all in headless mode. Cleared for the rest
# of the session if the installed Claude Code turns out not to know the flag,
# so an older CLI keeps working exactly as it did — without questions.
_CLAUDE_PERMISSION_PROMPT_TOOL = "stdio"


def _claude_questions(raw: list) -> tuple[Question, ...]:
    """Read AskUserQuestion's input into BlindPilot's own question shape.

    Claude Code always offers an "Other" answer of its own, whatever the
    question says, so `allow_custom` is not read from the payload.
    """
    return _questions(raw, multi_key="multiSelect")


# How long a stopped turn waits for the CLI's result before the tab's process
# is dropped. A confirmed interrupt is answered with the interrupted turn's
# result straight away, so a process that stays silent this long is one that
# cannot be trusted to carry the next turn.
_CANCEL_DRAIN_SECONDS = 5.0

# Put on a stopped turn's queue by cancel(), so a reader parked on a queue with
# no timeout wakes up and asks again with the drain's clock running. It carries
# nothing and means nothing else.
_CANCEL_WAKE = {"type": "cancel_wake"}


class ClaudeWorker(threading.Thread):
    """Runs one Claude turn on the tab's held process and reports it back.

    All callbacks are invoked from this worker thread; the caller is
    responsible for marshalling them back to the GUI thread (wx.CallAfter).
    """

    # Stop may wait for the CLI to confirm the interrupt and then for the
    # interrupted turn's result, so the panel must wait longer than both
    # before it says the stop did not land.
    stop_seconds = 12.0
    # Background agents keep working after the turn that started them
    # ends, and report their end in whichever turn reads it.
    subagents_outlive_turn = True
    # Every file edit this turn reported, for Changed Files.
    edits: tuple[conversation_edits.Edit, ...] = ()

    def __init__(
        self,
        prompt: Optional[str],
        session_id: Optional[str],
        cwd: str,
        permission_mode: str,
        *,
        model: str = "",
        effort: str = "",
        on_session: Callable[[str], None],
        on_started: Callable[[], None],
        on_activity: Callable[[str, str], None],
        on_complete: Callable[[str], None],
        on_failed: Callable[[str], None],
        on_done: Callable[[], None],
        on_question: Optional[AskQuestions] = None,
        on_subagent: Optional[SubagentReport] = None,
        held_for: object = None,
        on_unsolicited: Optional[Callable[[], None]] = None,
        on_suggestion: Optional[Callable[[str], None]] = None,
        on_permission: Optional[Callable[[str, dict, list], dict]] = None,
        remote_control: Optional[dict] = None,
        api_key: str = "",
        on_tasks: Optional[Callable[..., None]] = None,
        on_remote: Optional[Callable[[dict], None]] = None,
        fork_source: str = "",
        fork_at: str = "",
        agent: str = "",
        allow_fable_overage: bool = False,
        computer: ComputerDrive | None = None,
        additional_dirs: Sequence[str] = (),
        instructions: str = "",
        note: str = "",
        output_style: str = "",
    ):
        super().__init__(daemon=True)
        # {"enabled", "name", "reattach"}: Remote Control as the tab wants it.
        self._remote_control = remote_control
        self._computer = computer.executor(lambda: self._cancelled) if computer else None
        self._api_key = api_key
        self._chosen_fable = claude_fable.is_fable(model)
        self._allow_fable_overage = allow_fable_overage
        self.prompt_unsent = False
        self._cost_base: Optional[float] = None
        self._turn_spend: dict[str, float] = {}
        self._limit_said = False
        # Epoch of the limit reset this turn was stopped by, when the CLI
        # named one. The panel reads it to hold the turn until then.
        self._limit_reset_at: Optional[float] = None
        # Turn Status reads this while Claude Code waits to send a request again.
        self.retrying = ""
        # Each reason for a retry, a changed model and so on, said once a turn.
        self._told: set[str] = set()
        # The mode the CLI is known to be in, by choice or already said.
        self._known_mode = permission_mode
        # Asked about a tool the permission mode leaves to a person; returns
        # the control response's own body (allow or deny).
        self._on_permission = on_permission
        self._prompt = prompt
        self._session_id = session_id
        self._fork_source = fork_source
        self._fork_at = fork_at
        self._agent = agent
        self._additional_dirs = tuple(additional_dirs or ())
        self._instructions, self._output_style = instructions, output_style
        # A command is run by Claude Code itself, and has no room for a note.
        self._note = "" if (prompt or "").lstrip().startswith("/") else note
        self._cwd = cwd
        self._permission_mode = permission_mode
        self._model = model
        self._effort = effort
        self._on_session = on_session
        self._on_started = on_started
        self._on_activity = on_activity
        self._on_complete = on_complete
        self._on_failed = on_failed
        self._on_done = on_done
        self._on_question = on_question
        self._on_subagent = on_subagent or ignore_subagents
        # Which tab's held process this turn borrows, and who to tell when the
        # CLI speaks with no turn attached.
        self._held_for = held_for
        self._on_unsolicited = on_unsolicited
        self._on_suggestion = on_suggestion
        self.on_tasks = on_tasks
        self.on_remote = on_remote
        self._session: Optional[claude_session.ClaudeSession] = None
        # The control request a person is being asked about.
        self._asking = ""
        # The queue this turn is reading, kept so Stop can wake a reader that
        # is parked on it.
        self._events: Optional[queue.Queue] = None
        self._cancelled = False
        # When the drain that follows Stop runs out. Set by `cancel`, so the
        # budget is counted from Stop rather than from the last event.
        self._cancel_deadline: Optional[float] = None
        # Set once the session is up and the opening prompt has gone in, cleared
        # when the turn ends. Guards `steer()` against writing to a session that
        # is not there yet (or is already gone).
        self._accepting_input = threading.Event()
        # A failure is reported once, so a crash late in the turn cannot talk
        # over the explanation the turn already gave.
        self._failed = False

    def _fail(self, message: str) -> None:
        """Report why the turn ended, once."""
        if self._failed:
            return
        self._failed = True
        self._on_failed(message)

    def _ending_note(self, rc: object, detail: str) -> str:
        """How the run ended, with its exit code when there is one.

        A process whose stream has ended has not always been reaped, so there
        is not always a code to give. "Claude Code exited with code None" read
        as a bug in BlindPilot; saying there was no code says what happened.
        """
        shutdown = windows_shutdown_words(rc, "Claude Code")
        if shutdown:
            return f"{shutdown}{detail}"
        if rc is None:
            return tr("Claude Code exited without a code{detail}", detail=detail)
        return tr("Claude Code exited with code {code}{detail}", code=rc, detail=detail)

    @staticmethod
    def _count(value: object) -> int:
        """A count, or zero. `True` is an `int` in Python and is not a count:
        `started_in_background: true` would otherwise mean one agent forever."""
        return value if isinstance(value, int) and not isinstance(value, bool) else 0

    @staticmethod
    def _diagnostic_path() -> Path:
        """Where a turn that ended badly leaves its account of itself."""
        return diagnostics.log_path()

    def _log_unfinished_turn(self, rc: object, complete: bool, stderr_text: str) -> None:
        """Record a turn the CLI did not finish.

        The window is gone by the time anyone looks, and an exit code says
        nothing about what the run was doing. This is what is left behind.
        """
        diagnostics.log_unfinished_turn(
            "claude",
            exit_code=rc,
            completed=complete,
            session_id=self._session_id or "(new)",
            permission_mode=self._permission_mode,
            model=self._model or "(default)",
            cancelled=self._cancelled,
            detail=stderr_text or "(nothing on stderr)",
        )

    def accepting_input(self) -> bool:
        """Whether the active Claude turn can accept a steering message."""
        return self._accepting_input.is_set() and not self._cancelled

    def prompt_withdrawn(self) -> bool:
        """Whether Claude Code took back the request now in front of the person."""
        session = self._session
        return session is not None and self._asking in session.withdrawn

    def _write_json(self, payload: dict) -> bool:
        session = self._session
        return session is not None and session.write_json(payload)

    def steer(self, text: str) -> bool:
        """Send a follow-up message into the turn that is already running.

        Returns False if the run is no longer listening, so the caller can put
        the text back in the prompt box rather than silently dropping it.
        """
        if not self.accepting_input():
            return False
        return self._session is not None and self._session.send_user(text)

    def cancel(self) -> None:
        """Stop the turn, and only the turn when the CLI lets us.

        An interrupt the CLI confirms ends this turn with a result and leaves
        the process, and every agent it holds, running. One it does not
        confirm means the process cannot be trusted with the next turn, so
        it is dropped from the pool, which stops it.
        """
        # Before `_cancelled`, because that is what the reader watches: it
        # must never find the turn cancelled with no deadline to drain to.
        self._cancel_deadline = time.monotonic() + _CANCEL_DRAIN_SECONDS
        self._accepting_input.clear()
        self._cancelled = True
        session = self._session
        if session is None:
            return
        session.stop_agents()
        if not session.interrupt(claude_session._INTERRUPT_SECONDS):
            self._drop_process()
        # The reader may have been parked on the queue with no timeout since
        # before Stop was pressed, and the drain's clock only starts when it
        # asks for the next event. This is what makes it ask.
        events = self._events
        if events is not None:
            events.put(_CANCEL_WAKE)

    def _track_subagents(self, event: dict, session: claude_session.ClaudeSession) -> None:
        """Tell the window about the agents this turn's process is running.

        Claude Code reports each agent through three system events keyed by
        task id -- task_started, task_progress, task_notification -- and marks
        every message an agent sends with the id of the Agent tool call that
        started it (`parent_tool_use_id`). Background shell tasks share the
        system events; they are not agents, and are left out by `task_type`.
        """
        report = self._on_subagent
        etype = event.get("type")
        if etype == "system":
            subtype = event.get("subtype")
            task_id = str(event.get("task_id") or "")
            if not task_id:
                return
            if subtype == "task_started":
                if event.get("task_type") not in (None, "local_agent", "remote_agent"):
                    return
                agent_id = str(event.get("tool_use_id") or task_id)
                session.agent_tasks[task_id] = agent_id
                session.agent_calls.add(agent_id)
                background = bool(event.get("is_backgrounded"))
                if background:
                    session.background_agents.add(agent_id)
                report(
                    agent_id,
                    subagent_line(event.get("description"), 80),
                    SUBAGENT_RUNNING,
                    tr("Started in the background") if background else tr("Started"),
                )
            elif subtype == "task_progress":
                agent_id = session.agent_tasks.get(task_id, "")
                if not agent_id:
                    return
                summary = subagent_line(event.get("summary"))
                tool = str(event.get("last_tool_name") or "")
                report(agent_id, "", "", summary or (tr("Using {tool}", tool=tool) if tool else ""))
            elif subtype in ("task_updated", "task_notification"):
                moved, ending = claude_session.task_change(event)
                if not ending:
                    agent_id = session.agent_tasks.get(task_id, "")
                    if moved and agent_id and agent_id not in session.background_agents:
                        session.background_agents.add(agent_id)
                        report(agent_id, "", "", tr("Moved to the background"))
                    return
                agent_id = session.agent_tasks.pop(task_id, "")
                if not agent_id:
                    return
                report(
                    agent_id,
                    "",
                    ending,
                    subagent_line(event.get("summary")) or subagent_finished_line(ending),
                )
            return
        message = event.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
        parent = str(event.get("parent_tool_use_id") or "")
        task = str(event.get("agent_id") or "")
        if parent and parent not in session.agent_calls and task in session.agent_calls:
            # A command run by an agent (/review) has no tool call to go by.
            parent = task
        if etype == "assistant":
            for block in blocks:
                btype = block.get("type")
                raw_input = block.get("input")
                params = raw_input if isinstance(raw_input, dict) else {}
                name = str(block.get("name") or tr("tool"))
                if btype == "tool_use" and name in _CLAUDE_AGENT_TOOLS:
                    call_id = str(block.get("id") or "")
                    if not call_id:
                        continue
                    session.agent_calls.add(call_id)
                    title = (
                        params.get("description") or params.get("subagent_type") or tr("Subagent")
                    )
                    prompt = subagent_line(params.get("prompt"))
                    report(
                        call_id,
                        subagent_line(title, 80),
                        SUBAGENT_RUNNING,
                        tr("Task: {task}", task=prompt) if prompt else "",
                    )
                elif parent and btype == "text":
                    report(parent, "", "", subagent_line(block.get("text")))
                elif parent and btype == "tool_use":
                    report(parent, "", "", _tool_use_label(name, params))
        elif etype == "user":
            for block in blocks:
                if block.get("type") != "tool_result":
                    continue
                result = _agent_answer(event) or _tool_result_text(block.get("content"))
                call_id = str(block.get("tool_use_id") or "")
                if parent:
                    if result:
                        report(
                            parent, "", "", tr("Result: {text}", text=subagent_line(result, 200))
                        )
                    continue
                if call_id not in session.agent_calls:
                    continue
                if call_id in session.background_agents or result.lstrip().casefold().startswith(
                    "async agent"
                ):
                    # The launch of a background agent, not its answer.
                    session.background_agents.add(call_id)
                    continue
                status = SUBAGENT_FAILED if block.get("is_error") else SUBAGENT_COMPLETED
                report(call_id, "", status, subagent_line(result) or subagent_finished_line(status))

    def _record_cost(self, event: dict) -> None:
        """Count an API-credits turn's reported cost, and say it."""
        if not self._api_key:
            return
        import api_credits

        cost = api_credits.record(
            str(event.get("session_id") or self._session_id or ""),
            event.get("total_cost_usd"),
            base=getattr(self, "_cost_base", None),
        )
        # Only the process's first total starts from what was saved.
        self._cost_base = None
        if cost is not None:
            self._on_activity("notice", tr("Cost: {amount}", amount=api_credits.money(cost)))

    def _count_spend(self, message: dict) -> None:
        """Stop an API-credits turn whose responses so far reach the per-message limit.

        Claude Code reports the dollars only when the turn ends, so this is an
        estimate from each response's usage; the reported cost is what is
        counted. A subagent's responses are this message's spending too.
        """
        if not self._api_key or self._limit_said or not isinstance(message, dict):
            return
        usage = message.get("usage")
        if not isinstance(usage, dict):
            return
        import api_credits

        cost = api_credits.claude_cost(str(message.get("model") or ""), usage)
        if cost is None:
            return
        spend = self._turn_spend
        spend[str(message.get("id") or len(spend))] = cost
        limit = api_credits.message_limit("claude")
        if sum(spend.values()) >= limit:
            self._limit_said = True
            self._on_activity(
                "notice",
                tr(
                    "Stopped at the {amount} per-message limit for API credits.",
                    amount=api_credits.money(limit),
                ),
            )
            # Not on this thread: the interrupt waits for a reply this thread reads.
            threading.Thread(target=self.cancel, daemon=True).start()

    def _drop_process(self) -> None:
        """Stop the process this turn borrowed and take it out of the pool.

        The pool holds it under the tab's key, but a process already dropped
        by somebody else is still this turn's to stop, so both are done.
        """
        backend_pool.pool().drop(backend_pool.pool_key(BACKEND_CLAUDE, self._held_for))
        session = self._session
        if session is not None:
            session.stop()

    def run(self) -> None:
        try:
            self._do_run()
        except Exception as exc:
            # Anything thrown here used to end the turn without a word, leaving
            # the exit code as the whole explanation. Say what actually
            # happened instead.
            self._fail(tr("BlindPilot stopped reading Claude Code: {error}", error=exc))
        finally:
            self._on_done()

    @staticmethod
    def _retry_without_prompt_tool(stderr_text: str) -> bool:
        """Whether this failure was `--permission-prompt-tool` and is now off."""
        global _CLAUDE_PERMISSION_PROMPT_TOOL
        if not _CLAUDE_PERMISSION_PROMPT_TOOL:
            return False
        if "permission-prompt-tool" not in stderr_text:
            return False
        _CLAUDE_PERMISSION_PROMPT_TOOL = ""
        return True

    @staticmethod
    def _retry_without_partial_messages(stderr_text: str) -> bool:
        """Whether this failure was `--include-partial-messages`, now off."""
        if not claude_session.include_partial_messages:
            return False
        if "include-partial-messages" not in stderr_text:
            return False
        claude_session.include_partial_messages = False
        return True

    @staticmethod
    def _retry_without_thinking_display(stderr_text: str) -> bool:
        """Whether this failure was `--thinking-display`, now off."""
        if not claude_session.thinking_display or "thinking-display" not in stderr_text:
            return False
        claude_session.thinking_display = False
        return True

    def _handle_control_request(self, event: dict) -> None:
        """Answer one control request from the CLI.

        Connected tools ask questions through `elicitation`. Ordinary tool
        permissions come through `can_use_tool`. AskUserQuestion arrives that
        way too: the CLI asks permission to run it and takes the answers back in
        the tool's own input, so the dialog is opened here and what the person
        chose is written into `answers` before the tool is allowed to run.

        Every request has to be answered. One left hanging holds the turn open
        for good, which sounds exactly like a model that has stopped thinking.
        """
        request = event.get("request") or {}
        request_id = event.get("request_id")
        if not isinstance(request, dict) or not isinstance(request_id, str):
            return
        if request.get("subtype") == "mcp_message" and self._computer is not None:
            from computer_tools import desktop_reply

            reply = desktop_reply(event, self._computer)
            if reply is not None:
                self._write_json(reply)
                return
        if request.get("subtype") == "elicitation":
            self._answer_elicitation(request_id, request)
            return
        if request.get("subtype") != "can_use_tool":
            # Nothing else is switched on for this session. Say so rather than
            # stay silent, so an unexpected request cannot stall the turn.
            self._write_json(
                {
                    "type": "control_response",
                    "response": {
                        "subtype": "error",
                        "request_id": request_id,
                        "error": "BlindPilot does not handle this request",
                    },
                }
            )
            return

        tool = str(request.get("tool_name") or "")
        payload = request.get("input")
        payload = payload if isinstance(payload, dict) else {}
        self._asking = request_id
        if self.prompt_withdrawn():
            return
        if tool == ASK_USER_QUESTION_TOOL and self._on_question is not None:
            self._answer_ask_user_question(request_id, payload)
            return
        # Any other tool is one the permission mode leaves to a person: put it
        # in front of them, as the interactive CLI would. With nobody to ask,
        # it is denied, which is what headless Claude Code did on its own.
        if self._on_permission is not None:
            suggestions = request.get("permission_suggestions")
            suggestions = suggestions if isinstance(suggestions, list) else []
            reason = str(request.get("decision_reason") or "")
            shown = {**self._asking_agent(request, payload), "_reason": reason}
            answer = self._on_permission(tool, shown, suggestions)
            if self.prompt_withdrawn():
                return
            for update in answer.get("updatedPermissions") or []:
                if isinstance(update, dict) and update.get("type") == "setMode":
                    # The person's own choice in the dialog, so not news.
                    self._known_mode = str(update.get("mode") or "")
            if answer.get("behavior") == "allow":
                answer = {**answer, "updatedInput": payload}
            self._write_json(
                {
                    "type": "control_response",
                    "response": {
                        "subtype": "success",
                        "request_id": request_id,
                        "response": answer,
                    },
                }
            )
            return
        self._deny(request_id, tool)

    def _asking_agent(self, request: dict, payload: dict) -> dict:
        """The tool's details, led by the subagent that asks when one does."""
        agent, session = str(request.get("agent_id") or ""), self._session
        if not agent or session is None:
            # This label comes only from the CLI, never from tool arguments.
            return {k: v for k, v in payload.items() if k != "asked by agent"}
        name = subagent_line(dict(session.running_tasks()).get(agent), 60)
        named = {"asked by agent": name or tr("name not known")}
        return {**named, **payload, **named}

    def _respond(self, request_id: str, body: dict) -> None:
        self._write_json(
            {
                "type": "control_response",
                "response": {"subtype": "success", "request_id": request_id, "response": body},
            }
        )

    def _answer_elicitation(self, request_id: str, request: dict) -> None:
        """An MCP server asks a yes or no, for a form, or to open a web page.

        Asked in every permission mode: the question is the server's own, and
        no mode says what the person would answer.
        """
        self._asking = request_id
        if self.prompt_withdrawn():
            return
        server = str(request.get("mcp_server_name") or tr("A connected tool"))
        said = [str(request.get(key) or "") for key in ("title", "message", "description")]
        schema = request.get("requested_schema")
        params = {
            "serverName": server,
            "message": "\n".join(part for part in said if part),
            "mode": "url" if request.get("mode") == "url" else "form",
            "requestedSchema": schema,
        }
        result: dict = {"action": "decline"}
        ask = self._on_permission
        if params["mode"] == "url":
            url = request.get("url")
            host = codex_requests.web_host(url)
            if not host:
                self._on_activity(
                    "notice",
                    tr(
                        "{server} asked to open an address that BlindPilot does not open, "
                        "so the request was declined.",
                        server=server,
                    ),
                )
            elif ask is not None:
                shown = {"request": params["message"], "site": host, "address": url}
                answer = ask(tr("your web browser, for {server}", server=server), shown, [])
                if self.prompt_withdrawn():
                    return
                if answer.get("behavior") == "allow" and not self._cancelled:
                    try:
                        opened = webbrowser.open(str(url))
                    except (OSError, webbrowser.Error):
                        opened = False
                    if opened:
                        result = {"action": "accept"}
                    else:
                        self._on_activity("notice", tr("The web browser could not open the page."))
        elif not codex_requests.can_show_form(schema):
            self._on_activity(
                "notice",
                tr(
                    "{server} asked for something BlindPilot cannot show, "
                    "so the request was declined.",
                    server=server,
                ),
            )
        elif codex_requests.is_confirmation(params):
            if ask is not None:
                answer = ask(
                    tr("MCP server {server}", server=server), {"request": params["message"]}, []
                )
                if answer.get("behavior") == "allow":
                    result = {"action": "accept", "content": {}}
        elif self._on_question is not None:
            asked = codex_requests.elicitation_questions(params)
            # In the dialog, because speech before it is cut off as it opens.
            lead = " ".join(str(params["message"]).split())
            asked[0] = replace(asked[0], question=f"{lead} {asked[0].question}".strip())
            answers = self._on_question(asked)
            if self.prompt_withdrawn():
                return
            result = codex_requests.elicitation_result(params, answers)
            if result["action"] != "accept":
                result = {"action": "cancel"}
                if answers is not None:
                    self._on_activity(
                        "notice",
                        tr("The form was not sent: a required answer was missing or not valid."),
                    )
        if not self.prompt_withdrawn():
            self._respond(request_id, result)

    def _tell_once(self, line: str, reason: str = "") -> None:
        """Say something about the turn, once per reason."""
        if line and (reason or line) not in self._told:
            self._told.add(reason or line)
            self._on_activity("notice", line)

    def _system_news(self, event: dict) -> None:
        """Say what explains a silence or changes what Claude may do."""
        subtype = event.get("subtype")
        if subtype == "api_retry":
            self.retrying = claude_notices.retry_status(event)
            self._tell_once(claude_notices.retry_line(event), claude_notices.retry_reason(event))
        elif subtype == "model_fallback":
            self._tell_once(claude_notices.fallback_line(event))
        elif subtype == "memory_saved":
            self._tell_once(claude_notices.memory_line(event))
        elif subtype == "status" and event.get("permissionMode"):
            mode = str(event["permissionMode"])
            if mode != self._known_mode:
                self._tell_once(claude_notices.mode_line(mode))
            self._known_mode = mode

    def _deny(self, request_id: str, tool: str = "") -> None:
        """Refuse one tool call, in the words the permission mode gives it."""
        self._write_json(
            {
                "type": "control_response",
                "response": {
                    "subtype": "success",
                    "request_id": request_id,
                    "response": {
                        "behavior": "deny",
                        "message": (
                            f"{tool or 'That tool'} needs approval, which the "
                            f"{self._permission_mode or 'current'} permission mode does not give."
                        ),
                    },
                },
            }
        )

    def _answer_ask_user_question(self, request_id: str, payload: dict) -> None:
        """Put AskUserQuestion in front of the person and send back their answers.

        Claude Code takes the answers as part of the tool's input: a map from
        each question's own text to the chosen labels, joined by commas when the
        question allowed more than one. Allowing the call with that map filled in
        is what makes the tool report the answers to the model.
        """
        raw = payload.get("questions")
        questions = _claude_questions(raw if isinstance(raw, list) else [])
        answers = self._on_question(questions) if (questions and self._on_question) else None
        if self.prompt_withdrawn():
            return
        self._on_activity("notice", question_summary(questions, answers))
        if answers is None:
            self._write_json(
                {
                    "type": "control_response",
                    "response": {
                        "subtype": "success",
                        "request_id": request_id,
                        "response": {
                            "behavior": "deny",
                            "message": "The user closed the question without answering it.",
                        },
                    },
                }
            )
            return
        updated = dict(payload)
        updated["answers"] = {
            question.question: ", ".join(answers[index]) if index < len(answers) else ""
            for index, question in enumerate(questions)
        }
        self._write_json(
            {
                "type": "control_response",
                "response": {
                    "subtype": "success",
                    "request_id": request_id,
                    "response": {"behavior": "allow", "updatedInput": updated},
                },
            }
        )

    def _do_run(self) -> None:
        binary = _find_claude()
        if binary is None:
            self._on_failed(tr("Claude Code not installed. Install from claude.com/claude-code"))
            return
        if self._prompt is not None and self._chosen_fable and not self._api_key:
            if not claude_session.fable_in_plan(binary, self._cwd):
                self.prompt_unsent = True
                self._fail(
                    tr(
                        "Fable requires a verified Claude Max or Ultra subscription, or API Credits."
                    )
                )
                return
            if self._fable_credit_blocked():
                return

        wants = claude_session.Wants(
            cwd=self._cwd,
            permission_mode=self._permission_mode,
            model=self._model,
            effort=self._effort,
            session_id=self._session_id,
            fork_source=self._fork_source,
            fork_at=self._fork_at,
            chrome=claude_session.use_chrome,
            api_key=self._api_key,
            suggestions=claude_session.use_suggestions and self._on_suggestion is not None,
            agent=self._agent,
            additional_dirs=getattr(self, "_additional_dirs", ()),
            instructions=getattr(self, "_instructions", ""),
            output_style=getattr(self, "_output_style", ""),
            computer=self._computer is not None,
        )
        held = claude_session.held_session(self._held_for) if self._api_key else None
        session = self._take(wants, binary)
        if session is None:
            return
        if session is self._session:
            # This turn is being retried after that same process died, and
            # its exit has not reached the pool yet. Reading its stream again
            # only reaches the end of it again.
            self._drop_process()
            session = self._take(wants, binary)
            if session is None:
                return
        self._session = session
        self._cost_base = None
        if self._api_key and session is not held:
            # A new process carries over what the conversation has cost, most
            # of it perhaps on the subscription. The process it replaces has
            # ended, and wrote that down as it did.
            import api_credits

            self._cost_base = api_credits.saved_cost(self._fork_source or self._session_id or "")
        if self._on_suggestion is not None:
            session.on_suggestion = self._on_suggestion
        events = session.attach()
        self._events = events
        try:
            mark = session.stderr_mark()
            self._read_turn(session, events, mark)
        finally:
            session.detach()
            self._accepting_input.clear()

    def _take(
        self, wants: "claude_session.Wants", binary: str
    ) -> Optional["claude_session.ClaudeSession"]:
        """The tab's process for this turn, or None once it has been accounted for."""
        try:
            session = claude_session.take_or_start(
                self._held_for,
                wants,
                binary,
                _CLAUDE_PERMISSION_PROMPT_TOOL,
                idle_sink=self._on_unsolicited,
                popen_kwargs=no_window_kwargs(),
                # A turn with no prompt is a late one: it reads the process it
                # was woken for or it reads nothing. A replacement has no turn
                # running and would never send the result it waits for.
                late=self._prompt is None,
            )
        except Exception as exc:
            # OSError is the launch failing. Anything else is the pool or the
            # session objecting, and a turn that ends without a word over it
            # leaves Send disabled with nothing said.
            self._fail(tr("Failed to launch Claude Code: {error}", error=exc))
            return None
        if session is None:
            # Late, and the process that woke this tab is already gone. There
            # is nothing to read and nothing went wrong, so the turn ends the
            # way any turn that reached its end in silence ends.
            self._on_activity(
                "notice", tr("Claude Code finished the turn without saying anything.")
            )
        return session

    def _apply_remote_control(self, session: claude_session.ClaudeSession) -> None:
        """Turn Remote Control on or off for this process, when the tab changed it.

        Reported through ``on_remote``: Claude Code's answer,
        with ``bridge_session_id`` and ``session_url``, or ``{"error": ...}``.
        """
        wanted = self._remote_control
        if not wanted or bool(wanted.get("enabled")) == session.remote_control_on:
            return
        enabled = bool(wanted.get("enabled"))
        response = session.send_control(
            "remote_control",
            timeout=15,
            **remote_sessions.remote_control_fields(
                enabled, str(wanted.get("name") or ""), str(wanted.get("reattach") or "")
            ),
        )
        report = self.on_remote
        if response is None or response.get("subtype") == "error":
            error = tr("Claude Code did not answer") if response is None else response.get("error")
            if report:
                report({"error": str(error or tr("it was refused"))})
            return
        session.remote_control_on = enabled
        body = response.get("response")
        if report and enabled:
            report(body if isinstance(body, dict) else {})

    def _fable_credit_blocked(self) -> bool:
        if (
            self._prompt is not None
            and self._chosen_fable
            and not self._api_key
            and not self._allow_fable_overage
            and claude_fable.on_credits()
        ):
            self.prompt_unsent = True
            self._fail(tr(_FABLE_CREDIT_REQUIRED))
            return True
        return False

    def _read_turn(
        self, session: claude_session.ClaudeSession, events: "queue.Queue", mark: int
    ) -> None:
        if self._cancelled:
            # Stop landed before there was a process to stop. Sending the
            # prompt now would start the very turn that was called off.
            return
        self._apply_remote_control(session)
        if self._cancelled or self._fable_credit_blocked():
            # Stop can land while Remote Control is being asked for.
            return
        if self._prompt is not None and not session.send_user(
            self._prompt, getattr(self, "_note", "")
        ):
            self._fail(tr("Could not send the prompt to Claude Code"))
            return
        self._accepting_input.set()

        # API credits: each API response's estimated cost, by message id, so a
        # message reported once per content block is counted once.
        self._turn_spend = {}
        self._limit_said = False
        text_parts: list[str] = []
        # What Claude Code writes in place of an answer when a request fails.
        # Its result says the same again, so it is kept until that is known.
        request_error = ""
        compacted = False
        first_assistant_seen = False
        complete = False
        died = False
        # tool_use id -> name. A tool_result carries the id and not the name,
        # and a refusal that cannot say which tool was refused is not much of a
        # report.
        tool_names: dict[str, str] = {}
        # tool_use id -> (name, input) for the task-list tools, applied only
        # once their result says they worked.
        task_calls: dict[str, tuple[str, dict]] = {}
        peers: set[str] = set()
        gap_note_said = False
        # Partial-message stream, by speaker (the parent tool call for a
        # subagent): the sentences a text block has already said live, so
        # its whole-message form says only what is left. The CLI sends that
        # block's assistant event right after its last delta, one block per
        # event, so the stream's block index (which counts thinking and tool
        # blocks) is not needed and would not match the event's own.
        partial_live: dict[str, SentenceStreamer] = {}
        # Speakers whose stream broke off and began again. The retry repeats
        # what was said, so it waits for the whole message.
        restarted: set[str] = set()
        on_fable = self._chosen_fable

        while True:
            timeout: Optional[float] = None
            if self._cancelled:
                # After Stop, the CLI's result for the interrupted turn is due
                # at once; a process that keeps it is not trusted with the
                # next. The budget runs from Stop, so a CLI that keeps talking
                # cannot put the deadline back for ever.
                deadline = self._cancel_deadline
                timeout = _CANCEL_DRAIN_SECONDS if deadline is None else deadline - time.monotonic()
                if timeout <= 0:
                    self._drop_process()
                    return
            try:
                event = events.get(timeout=timeout)
            except queue.Empty:
                self._drop_process()
                return
            if event is _CANCEL_WAKE:
                # Stop put this here to be woken by. Ask again, now with the
                # drain's clock running.
                continue
            if event is claude_session.EOF:
                died = True
                break
            # Before the stopped-turn branch: an agent's end reported during
            # the drain is exactly what Stop is waiting to hear.
            self._track_subagents(event, session)
            if self._cancelled:
                if event.get("type") == "control_request":
                    # A request left unanswered holds the CLI for ever, and a
                    # stopped turn is still the only one listening.
                    request_id = event.get("request_id")
                    asked = event.get("request")
                    if not isinstance(request_id, str):
                        continue
                    if isinstance(asked, dict) and asked.get("subtype") == "elicitation":
                        self._respond(request_id, {"action": "cancel"})
                    else:
                        self._deny(request_id)
                    continue
                # Read to the result so it is not left for a late turn to find.
                if event.get("type") == "result":
                    if not event.get("is_error") and self._count(event.get("queued_turn_count")):
                        # Somebody else's result, as on the live path. Ours is
                        # the one that leaves nothing queued behind it.
                        continue
                    # A stopped turn on API credits still spent what it used.
                    self._record_cost(event)
                    return
                continue

            etype = event.get("type")
            if etype in ("stream_event", "assistant", "result"):
                self.retrying = ""
            if not self._api_key:
                model = _reported_model(event)
                if model:
                    on_fable = claude_fable.is_fable(model)
                if on_fable and not self._chosen_fable:
                    self._drop_process()
                    self._fail(
                        tr(
                            "Claude Code switched to Fable without your choosing it. The last request may have been charged."
                        )
                    )
                    return

            if etype == "control_request":
                # Answered on this thread, so a question blocks reading the
                # stream for as long as the dialog is open — which is what a
                # turn waiting on an answer is supposed to do.
                self._handle_control_request(event)

            elif etype == "system" and event.get("subtype") == "init":
                sid = event.get("session_id")
                if self._fork_source and sid == self._fork_source:
                    self._fail(
                        tr("Claude returned the source session instead of a conversation copy")
                    )
                    self._drop_process()
                    return
                if sid:
                    self._on_session(sid)
                self._tell_once(claude_notices.server_line(event.get("mcp_servers")))

            elif etype == "system" and event.get("subtype") == "compact_boundary":
                # Asked for or automatic, this is the only word of it.
                compacted = True
                sizes = event.get("compact_metadata")
                sizes = sizes if isinstance(sizes, dict) else {}
                before, after = (self._count(sizes.get(k)) for k in ("pre_tokens", "post_tokens"))
                self._on_activity(
                    "notice",
                    tr(
                        "Conversation compacted from {before} to {after} tokens",
                        before=f"{before:,}",
                        after=f"{after:,}",
                    )
                    if before and after
                    else tr("Conversation compacted"),
                )

            elif etype == "system":
                self._system_news(event)

            elif etype == "stream_event":
                # Token-level partials (--include-partial-messages): the same
                # stream a terminal renders as it arrives. Text goes out as
                # finished sentences; thinking partials wait for the complete
                # block in the assistant message, as before.
                inner = event.get("event")
                if isinstance(inner, dict):
                    if inner.get("type") == "message_start":
                        speaker = str(event.get("parent_tool_use_id") or "")
                        if speaker in partial_live:
                            restarted.add(speaker)
                        if not first_assistant_seen:
                            first_assistant_seen = True
                            self._on_started()
                    elif inner.get("type") == "content_block_delta":
                        delta = inner.get("delta")
                        if isinstance(delta, dict) and delta.get("type") == "text_delta":
                            piece = str(delta.get("text") or "")
                            if piece:
                                if not first_assistant_seen:
                                    first_assistant_seen = True
                                    self._on_started()
                                kind = (
                                    "subagent" if event.get("parent_tool_use_id") else "assistant"
                                )
                                key = str(event.get("parent_tool_use_id") or "")
                                live = partial_live.get(key)
                                if live is None:
                                    live = partial_live[key] = SentenceStreamer(
                                        functools.partial(self._on_activity, kind)
                                    )
                                if key not in restarted:
                                    live.feed(piece)

            elif etype == "rate_limit_event":
                info = event.get("rate_limit_info")
                if (
                    isinstance(info, dict)
                    and on_fable
                    and not self._api_key
                    and claude_fable.remember(info)
                    and not self._allow_fable_overage
                ):
                    self._drop_process()
                    self._fail(
                        tr(
                            "Stopped when Fable began using usage credits. The last request may have been charged."
                        )
                    )
                    return
                if isinstance(info, dict) and info.get("status") == "rejected":
                    # Kept so the window can hold this turn until the limit
                    # resets instead of leaving it to be re-sent by hand.
                    resets_at = info.get("resetsAt")
                    if isinstance(resets_at, (int, float)) and not isinstance(resets_at, bool):
                        self._limit_reset_at = float(resets_at)
                warning = claude_limit_warning(info)
                if warning:
                    self._on_activity("notice", warning)

            elif etype == "assistant":
                if not first_assistant_seen:
                    first_assistant_seen = True
                    self._on_started()
                # Work done by a subagent carries the id of the tool call that
                # started it. It is shown live like everything else, but it is
                # somebody else's running commentary rather than the answer to
                # this turn — five agents' worth of it would otherwise be
                # collected up and read out as the reply.
                from_subagent = bool(event.get("parent_tool_use_id"))
                message = event.get("message") or {}
                self._count_spend(message)
                if not from_subagent:
                    # Everything the model was sent for this reply, which is
                    # how full the conversation's context now is.
                    usage = message.get("usage")
                    if isinstance(usage, dict):
                        used = sum(
                            int(usage.get(key) or 0)
                            for key in (
                                "input_tokens",
                                "cache_creation_input_tokens",
                                "cache_read_input_tokens",
                                "output_tokens",
                            )
                        )
                        if used:
                            window = getattr(self, "context_tokens", (0, 0))[1]
                            self.context_tokens = (used, window)
                            read = int(usage.get("cache_read_input_tokens") or 0)
                            wrote = int(usage.get("cache_creation_input_tokens") or 0)
                            fresh = int(usage.get("input_tokens") or 0)
                            self.cache_tokens = (read, wrote, read + wrote + fresh)
                            # The window is this model's, not a subagent's.
                            self._context_model = str(message.get("model") or "")
                for block in message.get("content") or []:
                    if not isinstance(block, dict):
                        continue
                    btype = block.get("type")
                    if btype == "text":
                        # Claude's own words, as it writes them — streamed live to
                        # the list so the user reads the narration as it happens.
                        text = (block.get("text") or "").strip()
                        if text and event.get("error") and not from_subagent:
                            request_error = text
                        elif text:
                            if not from_subagent:
                                text_parts.append(text)
                            kind = "subagent" if from_subagent else "assistant"
                            speaker = str(event.get("parent_tool_use_id") or "")
                            restarted.discard(speaker)
                            live = partial_live.pop(speaker, None)
                            if live is not None:
                                # Already said live as partials: only the
                                # unfinished tail is still unheard.
                                live.finish(text)
                            else:
                                # Somebody else's running commentary, not this
                                # turn's reply. Shown as a row either way; in
                                # Keep up it is what a fan-out would drown in.
                                self._on_activity(kind, text)
                    elif btype == "thinking":
                        # Extended-thinking blocks: Claude reasoning about what to
                        # do next. Surfaced live so the user hears the plan while
                        # the work happens, but kept out of `text_parts` — it is
                        # not part of the answer.
                        thought = (block.get("thinking") or "").strip()
                        if thought:
                            self._on_activity("thinking", thought)
                    elif btype == "redacted_thinking":
                        self._on_activity("thinking", tr("[redacted thinking]"))
                    elif btype == "tool_use":
                        # The live "what is it doing" signal: announced when the
                        # tool is called, with its result following separately.
                        params = block.get("input")
                        name = str(block.get("name") or tr("tool"))
                        call_id = block.get("id")
                        if isinstance(call_id, str):
                            tool_names[call_id] = name
                            if (
                                name in CLAUDE_TASK_TOOLS or name in claude_waits.TOOLS
                            ) and isinstance(params, dict):
                                task_calls[call_id] = (name, params)
                        self._on_activity(
                            "tool",
                            _tool_use_label(
                                name,
                                params if isinstance(params, dict) else {},
                            ),
                        )

            elif (
                etype == "command_lifecycle"
                and event.get("state") == "started"
                and self._prompt is None
            ):
                source = event.get("wakeup_source")
                if source == "schedule_wakeup":
                    session.waits.checks.pop("loop", None)
                if source or session.remote_control_on:
                    self._on_activity(
                        "notice",
                        tr("Scheduled check started.")
                        if source
                        else tr("Message over Remote Control."),
                    )
            elif etype == "user":
                self.edits += tuple(conversation_edits.from_claude(event.get("tool_use_result")))
                summary = claude_notices.compact_summary(event)
                if summary:
                    self._on_activity("summary", summary)
                peer = claude_waits.peer_message(event)
                uid = str(event.get("uuid") or "")
                if peer and (not uid or uid not in peers):
                    peers.add(uid)
                    self._on_activity("peer", peer)
                # Tool results come back as user-role messages. Surface the actual
                # output (file contents, command output, …) as its own live row.
                message = event.get("message") or {}
                for block in message.get("content") or []:
                    if not isinstance(block, dict):
                        continue
                    if block.get("type") == "tool_result":
                        result = _agent_answer(event) or _tool_result_text(block.get("content"))
                        task_call = task_calls.pop(str(block.get("tool_use_id") or ""), None)
                        report_tasks = self.on_tasks
                        if task_call and task_call[0] in claude_waits.TOOLS:
                            if not block.get("is_error"):
                                if self._api_key:
                                    self._on_activity(
                                        "notice",
                                        tr(
                                            "API credits do not extend the session for scheduled checks."
                                        ),
                                    )
                                else:
                                    session.waits.record(*task_call, result)
                        elif task_call and report_tasks and not block.get("is_error"):
                            report_tasks("claude", task_call[0], task_call[1], result)
                        if not result:
                            continue
                        if not block.get("is_error"):
                            self._on_activity("result", result)
                            continue
                        # A refused or failed call. Announced as an action
                        # rather than as output: read out as an ordinary
                        # "Result:" row, a refusal sounded exactly like the
                        # command output it never produced.
                        call_id = block.get("tool_use_id")
                        name = (
                            tool_names.get(call_id, tr("tool"))
                            if isinstance(call_id, str)
                            else tr("tool")
                        )
                        refused = _was_refused(event, call_id, result)
                        first = " ".join(result.split())[:200]
                        self._on_activity(
                            "tool",
                            tr("Refused: {name}: {reason}", name=name, reason=first)
                            if refused
                            else tr("Failed: {name}: {reason}", name=name, reason=first),
                        )
                        # The full text still deserves a row of its own; the
                        # line above is the part that gets spoken.
                        self._on_activity("result", result)
                        if (
                            refused
                            and not gap_note_said
                            and self._permission_mode == "bypassPermissions"
                        ):
                            gap_note_said = True
                            self._on_activity("tool", tr(_CLAUDE_BYPASS_GAP_NOTE))

            elif etype == "result":
                complete = True
                self._record_cost(event)
                usage_by_model = event.get("modelUsage") or {}
                main = usage_by_model.get(getattr(self, "_context_model", ""))
                if isinstance(main, dict) and getattr(self, "context_tokens", None):
                    window = int(main.get("contextWindow") or 0)
                    if window:
                        self.context_tokens = (self.context_tokens[0], window)
                queued = self._count(event.get("queued_turn_count"))
                if not event.get("is_error") and queued:
                    # A resumed CLI can have a turn of its own to run first.
                    # That turn's result arrives before ours and says nothing.
                    logging.getLogger("blindpilot.claude").info(
                        "result for another turn: %d still queued, reading on", queued
                    )
                    continue
                if event.get("is_error"):
                    errors = event.get("errors")
                    detail = str(event.get("result") or "").strip() or "; ".join(
                        str(error) for error in (errors if isinstance(errors, list) else [])
                    )
                    request_error = ""
                    if _looks_like_auth_error(detail):
                        self._fail(tr(API_KEY_HINT) if self._api_key else _auth_hint(detail))
                        return
                    if event.get("startup_failure_reason") == "resume_target_not_found":
                        detail += tr(". Start a new conversation to go on.")
                    note = detail or tr("Claude Code returned an error")
                    if text_parts:
                        # The turn answered before it ended badly. Saying how it
                        # ended instead of the answer threw away work.
                        self.partial_error = note
                        self._on_activity("notice", note)
                        break
                    self._fail(note)
                    return
                if self._api_key and session.remote_control_on:
                    self._drop_process()
                elif not self._api_key and (
                    session.remote_control_on or session.waits.checks or session.waits.until
                ):
                    options = self._remote_control or {}
                    note = session.waits.reserve(
                        session.remote_control_on, options.get("hours", 3), options.get("limit", 3)
                    )
                    held = backend_pool.pool().peek(
                        backend_pool.pool_key(BACKEND_CLAUDE, self._held_for)
                    )
                    if held and held.handle is session:
                        held.keep_until = session.waits.until
                        if note:
                            self._on_activity("notice", note)
                        if not held.keep_until and (
                            session.remote_control_on or session.waits.checks
                        ):
                            self._drop_process()
                # The turn is over. The process is not: it belongs to the tab,
                # and whatever it left running keeps running.
                break

        # A turn that ended on its result without a final whole message for
        # a block still owes the listener that block's unfinished tail.
        for live in partial_live.values():
            live.flush()
        partial_live.clear()

        if self._cancelled:
            return

        if request_error:
            text_parts.append(request_error)
            self._on_activity("assistant", request_error)

        if died:
            # The stream ends before the process is reaped, so the code is
            # waited for rather than asked for once.
            rc = session.wait()
            session.wait_stderr()
            stderr_text = session.stderr_since(mark)
            if _looks_like_auth_error(stderr_text):
                self._fail(tr(API_KEY_HINT) if self._api_key else _auth_hint(stderr_text))
                return
            if self._retry_without_prompt_tool(stderr_text):
                # The installed Claude Code is older than the flag. Turn it off
                # for the rest of the session and send the message again.
                self._do_run()
                return
            if self._retry_without_partial_messages(
                stderr_text
            ) or self._retry_without_thinking_display(stderr_text):
                self._do_run()
                return
            self._log_unfinished_turn(rc, complete, stderr_text)
            detail = f": {stderr_text}" if stderr_text else ""
            if not detail:
                detail = tr(
                    " without finishing the turn, and without saying why. "
                    "BlindPilot kept a note of it in {diagnostic_path}.",
                    diagnostic_path=self._diagnostic_path(),
                )
            note = self._ending_note(rc, detail)
            if not text_parts:
                self._fail(note)
                return
            self._on_activity("notice", note)
            self._on_complete("\n\n".join(text_parts).strip())
            return

        if not text_parts and not compacted:
            self._on_activity(
                "notice", tr("Claude Code finished the turn without saying anything.")
            )
        self._on_complete("\n\n".join(text_parts).strip())
