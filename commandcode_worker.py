"""Command Code worker for BlindPilot.

One Command Code turn, driven through its non-interactive mode:

    command-code -p --output-format json [--resume <id>] <prompt on stdin>

``-p`` writes one event object per line -- ``run_start``, ``text_delta``,
``tool_running``, ``tool_completed`` and friends -- and ends with a single
``result`` line carrying the session id and the final text. A turn is one
process rather than a held session, because ``-p`` answers a single query and
exits; the conversation is carried to the next turn by ``--resume``, whose id
comes from the turn that just ran.

The prompt goes in over stdin rather than as an argument: the documented form
is a piped query, and it avoids every quoting question an argument would
raise (a prompt beginning with ``-`` would otherwise be read as a flag).

The event names below are the ones measured at Command Code 1.53.1 and
re-verified at 1.69.0. An event this file has never heard of is rendered
generically rather than dropped, so a newer release still says something.

Copyright (c) 2026 doubletaponair and BlindPilot contributors.
Based on the original Claude Code Reader application by doubletaponair:
https://github.com/doubletaponair/claude-code-reader
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import json
import os
import platform
import re
import subprocess
import threading
import urllib.parse
from typing import Callable, Optional

from owned_process import owned_popen
from agent_backends import (
    BACKEND_COMMANDCODE,
    SUBAGENT_COMPLETED,
    SUBAGENT_FAILED,
    SUBAGENT_RUNNING,
    SUBAGENT_STOPPED,
    SubagentReport,
    _tool_use_label,
    find_backend_cli,
    ignore_subagents,
    subagent_line,
    subprocess_env,
)
from questions import (
    AskQuestions,
)
from process_utils import (
    end_process_group,
    no_window_kwargs,
    own_group_kwargs,
    read_stderr_lines,
    windows_shutdown_words,
)
from commandcode_router import (
    Route,
    best_free_model,
    record_capacity_hit,
    record_limit_hit,
    commandcode_leaderboard_models,
    record_model_outcome,
    route,
    strongest_effort,
)
from hermes_backend import STDERR_KEEP_LINES
from markdown_rows import SentenceStreamer
from localization import tr

# The window's permission vocabulary translated to Command Code's. "bypass" has
# no --permission-mode value at all -- it is the launch-only --yolo flag -- so
# it is handled separately below.
_PERMISSION_MODES = {
    "default": "default",
    "acceptEdits": "auto-accept",
    "plan": "plan",
    "auto": "auto-accept",
    "dontAsk": "dont-ask",
}
_BYPASS_MODE = "bypassPermissions"

# Command Code starts background commands (builds, dev servers) with Node's
# `detached: true`. On Windows that means DETACHED_PROCESS: the shell gets no
# console, so every console program it runs opens a visible window of its own,
# `windowsHide` notwithstanding. This preload, handed to Command Code's Node
# through NODE_OPTIONS, keeps a spawn that asked to be hidden attached to the
# hidden console BlindPilot started it with. Nothing else about the spawn
# changes; Command Code still tracks and stops those processes itself.
_HIDE_DETACHED_SPAWNS = (
    'import cp from"node:child_process";'
    'import{syncBuiltinESMExports}from"node:module";'
    "const s=cp.spawn;cp.spawn=function(c,a,o){const x=Array.isArray(a)?o:a;"
    "if(x&&x.detached&&x.windowsHide)x.detached=false;return s.apply(this,arguments)};"
    "syncBuiltinESMExports();"
)


def _commandcode_env(binary: str, permission_mode: str = _BYPASS_MODE) -> dict[str, str]:
    """The environment a turn runs in: the usual one, plus the preload above on
    Windows, added to whatever NODE_OPTIONS the user already has."""
    env = subprocess_env(binary)
    if permission_mode not in (_BYPASS_MODE, "plan", "dontAsk"):
        # Print mode blocks file changes and commands in these modes, but its
        # list leaves out the powershell tool, which then runs anything unasked
        # (measured at 1.100.3). Without that tool the block is a block.
        env["COMMANDCODE_POWERSHELL_TOOL"] = "0"
    if platform.system() == "Windows":
        preload = "--import=data:text/javascript," + urllib.parse.quote(
            _HIDE_DETACHED_SPAWNS, safe=""
        )
        env["NODE_OPTIONS"] = f"{env.get('NODE_OPTIONS', '')} {preload}".strip()
    return env


# Command Code's tool names mapped to Claude Code's, whose inputs they share
# (file_path, old_string, new_string, content, pattern, command, todos -
# measured at 1.65.2), so a step reads the way it does on Claude: "Reading
# a.txt" rather than "read_file: " and the whole absolute path.
_CLAUDE_TOOL_NAMES = {
    "read_file": "Read",
    "edit_file": "Edit",
    "write_file": "Write",
    "shell_command": "Bash",
    "run_command": "Bash",
    "powershell": "PowerShell",
    "grep": "Grep",
    "glob": "Glob",
    "web_fetch": "WebFetch",
    "web_search": "WebSearch",
    "todo_write": "TodoWrite",
}

# The tools ``-p`` withholds, and the two BlindPilot asks back.
#
# A headless Command Code run hides ten tools from the model --
# ask_user_question, enter_plan_mode, exit_plan_mode, plan_review, todo_write,
# cron_create, cron_list, cron_delete, schedule_wakeup and taste (measured at
# 1.69.0; schedule_wakeup joined after 1.54.0). A call to one of them is not a
# permission question: the name is absent from the schema, so it comes back
# refused with `No tool named "..." exists`, and no permission mode lifts it --
# bypass included. ``--tools-enable`` is the only way back, and it only accepts
# names from that list.
#
# These two are bookkeeping. todo_write is the checklist the model keeps for
# itself and reaches for constantly; taste is the note Command Code learns the
# person's preferences from. Neither settles anything on the person's behalf,
# and withholding them is a steady drip of refusals in every mode.
_RESTORED_HEADLESS_TOOLS = ("todo_write", "taste")

# The rest stay withheld deliberately. A headless run answers its own prompts
# by taking the first option, so ask_user_question would silently settle a
# question nobody heard, and enter_plan_mode, exit_plan_mode and plan_review
# would let a turn approve its own plan and leave plan mode -- the one mode
# whose whole point is that it does not. The cron trio and schedule_wakeup
# schedule work that outlives the window. Their refusals are named rather than
# granted, which is what _tool_denied below does.
_WITHHELD_HEADLESS_TOOLS = (
    "ask_user_question",
    "enter_plan_mode",
    "exit_plan_mode",
    "plan_review",
    "cron_create",
    "cron_list",
    "cron_delete",
    "schedule_wakeup",
)

# How many turns one print-mode run may take, passed as --max-turns.
#
# Left unset, `-p` uses its own default of 100, which is the right number for
# the job that default was chosen for: a script pipes a question in and reads
# an answer out. A piece of real work spends a turn on every one of its steps -
# read, edit, run the tests, read again - and interactive Command Code has no
# cap at all, so the same task that finishes in a terminal stops here at 100.
# Measured on 1.58.1: the flag is there, it takes any number, and it documents
# no upper bound. It is a print-mode-only flag and not a config setting, so
# nothing the person set for their own sessions is being overridden here.
#
# So this is a runaway guard rather than the budget for real work, and it is
# five times the default to leave a long task room to finish. A turn that
# reaches it keeps what it produced and says so (see _TURN_LIMIT_NOTE), so
# raising the number cannot hide a loop - it makes one visible for longer.
COMMANDCODE_MAX_TURNS = 500

# Out of turns. Print mode returns the partial answer in the same result rather
# than failing, so the note is what a listener hears when there is an answer to
# keep, and the failure is for a run that had nothing to hand back at all.
_TURN_LIMIT_NOTE = (
    "Command Code stopped at its turn limit of {turns} turns before "
    "finishing. What follows is as far as it had got, not a finished answer."
)
_TURN_LIMIT_FAILURE = "Command Code used all {turns} of its turns without finishing an answer."

# What bypass still does not cover, said once when a turn in bypass mode has a
# tool refused. Command Code checks the rules and the root/home breaker before
# it checks the mode, so an ask rule and that breaker stop a bypass run exactly
# as they stop any other (measured at 1.58.1), and a listener who chose "bypass
# permissions" has every reason to expect otherwise.
#
# Deliberately not in here: the tools a headless run withholds, which _tool_denied
# already names on the refusal itself, and a bare "destructive shell command",
# which is not what bypass refuses - bypass runs one, and the only removal that
# still asks first is the filesystem root or the home directory.
_BYPASS_GAP_NOTE = (
    "Bypass does not cover this. Command Code applies a permissions.deny or "
    "permissions.ask rule in bypass exactly as it does elsewhere, and a removal "
    "of the filesystem root or your home directory still asks first."
)

# Command Code's own wording tells its reader to pass --yolo, which nobody using
# this window can do.
_PRINT_MODE_BLOCK = "requires permissions. Use --yolo"
_PRINT_MODE_BLOCK_NOTE = (
    "Outside its terminal, Command Code changes files and runs commands only in "
    "Bypass permissions mode."
)

# A refusal that is not a policy one ends the whole run rather than being handed
# back to the model, and Command Code's print mode still exits 0 with whatever
# text the turn had produced - measured against the CLI installed here, where a
# permissions.ask rule matched by a bypass run stops it that way. So the answer
# that follows is one that was cut off mid-work and not a failure, and this is
# said before it for that reason.
_PERMISSION_STOP_NOTE = (
    "Command Code stopped the turn at a tool it would have asked about, and a "
    "headless run has nobody to answer it. What follows is as far as the turn "
    "had got, not a finished answer."
)

# The same stop with nothing to hand back. A run that ended before it had said
# anything did not produce a partial answer, so it is reported as the failure it
# is rather than as a turn that was cut short.
_PERMISSION_STOP_FAILURE = (
    "Command Code stopped the turn: a tool needed approval and a headless run "
    "has nobody to give it."
)

# A resume whose session is gone. Command Code keeps sessions per project
# folder and cleans old ones up, so a saved id can point at nothing by the
# time the next turn runs (measured at 1.69.0: print mode then ends the run
# with `No session "<id>" found to resume.` on stderr and nothing on stdout).
# The turn is rerun as a fresh conversation rather than failed, and the new
# session id is reported through on_session like any other.
_SESSION_LOST_NOTE = (
    "Command Code could not find the saved conversation to continue - it may "
    "have been cleaned up or was saved in a different folder. Running the "
    "prompt as a fresh conversation."
)

# The same loss during a compaction, said in compaction's own words: the one
# thing being compacted is not there, so there is nothing to summarize and
# nothing was changed.
_COMPACT_SESSION_LOST = (
    "The conversation to compact could not be found - it may have been "
    "cleaned up or was saved in a different folder. Nothing was changed."
)

# Command Code's documented print-mode exit codes, said as something a listener
# can act on rather than a number.
_EXIT_MESSAGES = {
    3: "Command Code is not signed in. Type /login, then try again.",
    4: "Command Code refused a tool by its permission rules.",
    5: "Command Code is rate limited. Wait a moment, then try again.",
    6: "Command Code could not reach the network.",
    7: "Command Code's server returned an error.",
    8: _TURN_LIMIT_FAILURE,
    9: "Command Code produced no response.",
    10: "Command Code has insufficient credits for this request.",
    130: "Command Code was interrupted.",
}

# A provider-capacity stop, as the CLI surfaces it: exit 1 with the raw server
# text on stderr. "at capacity" and "Providers considered" are the server's own
# words and "Error: " the CLI's prefix (measured from the installed dist); the
# same stderr can name several providers, so any one marker is enough.
_CAPACITY_MARKERS = re.compile(r"(?i)(\b429\b|at capacity|limited providers|providers considered)")

# Said once when Auto routing was on but a capacity stop could not switch
# models -- the one retry was already spent, or the turn produced work to keep.
_FREE_RETRY_NOTICES = {
    5: "Command Code rate limit reached. Retrying with free model {model}.",
    10: "Command Code credit limit reached. Retrying with free model {model}.",
}

_CAPACITY_NO_RETRY = "Command Code providers were at capacity; this turn cannot switch models."


def build_command(
    binary: str,
    permission_mode: str,
    model: str = "",
    effort: str = "",
    session_id: Optional[str] = None,
    additional_dirs: tuple[str, ...] = (),
) -> list[str]:
    """The argv for one headless turn. The prompt itself travels on stdin."""
    command = [
        binary,
        "-p",
        "--output-format",
        "json",
        # An automated run: do not stop for taste onboarding, and do not let a
        # background update replace the executable mid-conversation.
        "--skip-onboarding",
        "--no-auto-update",
        # BlindPilot drives a project it was pointed at; the initial trust
        # prompt has nobody to answer it in a windowed run.
        "-t",
    ]
    if permission_mode == _BYPASS_MODE:
        command.append("--yolo")
    else:
        command += ["--permission-mode", _PERMISSION_MODES.get(permission_mode, "default")]
    # Hand back the withheld tools that are safe to hand back. Names Command
    # Code does not consider withheld are ignored with a warning on stderr, so
    # this stays harmless if a release stops withholding them.
    command += ["--tools-enable", ",".join(_RESTORED_HEADLESS_TOOLS)]
    # See COMMANDCODE_MAX_TURNS: print mode's own default is the budget for a
    # script, not for a piece of work.
    command += ["--max-turns", str(COMMANDCODE_MAX_TURNS)]
    if model:
        command += ["--model", model]
    if effort:
        command += ["--effort", effort]
    if session_id:
        command += ["--resume", session_id]
    for directory in additional_dirs:
        command += ["--add-dir", directory]
    return command


class CommandcodeWorker(threading.Thread):
    """Run one Command Code turn, reporting it through BlindPilot's callbacks."""

    def __init__(
        self,
        prompt: str,
        session_id: Optional[str],
        cwd: str,
        permission_mode: str,
        *,
        model: str = "",
        effort: str = "",
        compact: bool = False,
        additional_dirs: tuple[str, ...] = (),
        allow_session_retry: bool = True,
        auto_free_fallback: bool = False,
        auto_route: bool = False,
        auto_context_tokens: Optional[int] = None,
        on_session: Callable[[str], None],
        on_started: Callable[[], None],
        on_activity: Callable[[str, str], None],
        on_complete: Callable[[str], None],
        on_failed: Callable[[str], None],
        on_done: Callable[[], None],
        on_question: Optional[AskQuestions] = None,
        on_permission: Optional[Callable[[str, dict, list], dict]] = None,
        on_subagent: Optional[SubagentReport] = None,
    ) -> None:
        super().__init__(daemon=True)
        self._prompt = prompt
        self._session_id = session_id
        self._cwd = cwd
        self._permission_mode = permission_mode
        self._model = model
        self._effort = effort
        self._additional_dirs = additional_dirs
        # Headless compaction summarizes into a fresh persisted session.
        self._compact = compact
        self._compact_child: Optional[CommandcodeWorker] = None
        # Whether a lost --resume may be retried as a fresh conversation. A
        # compaction child must not: summarizing an empty conversation would
        # "succeed" with a content-free replacement session.
        self._allow_session_retry = allow_session_retry
        self._auto_free_fallback = auto_free_fallback
        self._auto_route = auto_route
        self._auto_context_tokens = auto_context_tokens
        # Public flags the window reads. session_replaced says the id this
        # worker reports has replaced the one the caller held (a fresh or free
        # retry, or a compaction's summarized replacement) and must be adopted.
        # lost_session says the id the caller held could not be resumed, so a
        # failed turn should drop it rather than fail the same way again.
        self.session_replaced = False
        self.lost_session = False
        # Set only after the free retry starts, so the window can report the
        # model that actually handled this turn.
        self.fallback_model = ""
        # The conversation's last reported context size, as (used tokens,
        # window): priced by the capacity retry, and read by the window when
        # the turn ends. The CLI's print-mode stream reports no window, so
        # that half stays 0 and the window keeps the one it already knows.
        self.context_tokens: Optional[tuple[int, int]] = None
        self._on_session = on_session
        self._on_started = on_started
        self._on_activity = on_activity
        self._on_complete = on_complete
        self._on_failed = on_failed
        self._on_done = on_done
        self._on_question = on_question
        # Accepted for parity with upstream workers; not yet wired to a
        # Command Code approval request.
        self._on_permission = on_permission
        self._on_subagent = on_subagent or ignore_subagents
        # The agent tool calls running a nested agent, so the agent tool's own
        # failure can be said as the agent's.
        self._subagent_calls: set[str] = set()

        self._proc: Optional[subprocess.Popen] = None
        self._stderr_thread: Optional[threading.Thread] = None
        self._cancelled = False
        self._cancel_event = threading.Event()
        self._failed = False
        self._clean_end = False
        self._completed = False
        self._started_notified = False
        # The effort this run was started with, and whether the run died on
        # it. A level sent to a model that takes none ends the run before it
        # starts, so the turn is retried once without it rather than failed.
        self._run_effort = ""
        self._run_model = ""
        self._effort_refused = False
        self._effort_retried = False
        self._effort_note = ""
        # The levels the CLI said the model does take, parsed out of an
        # "Unknown effort" refusal ("Supported: low, high, max"), so the
        # retry can run with the strongest of them instead of none.
        self._effort_supported: list[str] = []
        # The session this run tried to resume is gone, and whether the fresh
        # retry has already been spent.
        self._session_lost = False
        self._session_retried = False
        # A rate or credit failure before the model has said or done anything
        # may use one catalog-confirmed free model. The resumed conversation
        # stays the same; only the model and model-specific effort change.
        self._free_fallback: Optional[Route] = None
        self._free_fallback_retried = False
        self._free_fallback_code = 0
        # The same shape for a provider-capacity stop: one retry on the next
        # paid model of the same tier, excluding the model that just failed.
        self._capacity_retry: Optional[Route] = None
        self._capacity_retried = False
        self._capacity_failed_model = ""
        self._run_model = model
        self._result_error = ""

        # Named for what it holds, not `_stderr`: threading.Thread keeps its
        # own attribute under that name.
        self._error_lines: list[str] = []
        self._error_lock = threading.Lock()

        self._assistant_parts: list[str] = []
        self._message_streamed = False
        self._thinking_parts: list[str] = []
        self._fed_parts = 0
        self._answer_streamer = SentenceStreamer(self._emit_answer)
        self._session_seen = ""
        self._tool_names: dict[str, str] = {}
        self._tool_subjects: dict[str, str] = {}
        self._tool_inputs: dict[str, dict] = {}
        self._tool_ran = False
        # The last tool Command Code refused, as the sentence _tool_denied or
        # _tool_refused already built. A stop that comes from a refusal has no
        # stderr to read and no reason on the stream, so this is the only place
        # the name of the tool survives.
        self._last_refusal = ""
        self._block_note_said = False
        # The bypass caveat is worth hearing once a turn, not once a refusal.
        self._gap_note_said = False
        # The same for a capacity stop that could not switch models.
        self._capacity_note_said = False

    # -- public surface the window drives ---------------------------------

    def accepting_input(self) -> bool:
        """Whether a message would join the running turn. It never can: one
        ``-p`` process answers one query, so a second message waits its turn."""
        return False

    def steer(self, text: str) -> bool:
        return False

    def cancel(self) -> None:
        """Stop the turn by ending its process tree.

        A headless turn is a single process with no cancel request to send, so
        the whole tree goes: the launched ``command-code`` shim (npm's is a
        batch/Node launcher) has a Node child, and killing only the launcher
        would leave the child running.
        """
        self._cancelled = True
        self._cancel_event.set()
        if self._compact_child is not None:
            self._compact_child.cancel()
        proc = self._proc
        if proc is not None:
            end_process_group(proc)

    # -- the turn ----------------------------------------------------------

    def run(self) -> None:
        try:
            if self._compact:
                self._run_compaction()
            else:
                self._do_run()
        except Exception as exc:  # noqa: BLE001 - the crash IS the report
            # _completed is set before on_complete, so a listener that
            # raises on the finished answer must not re-announce the turn
            # as failed after it succeeded.
            if not self._failed and not self._clean_end and not self._completed:
                self._fail(tr("Command Code turn failed: {error}", error=exc))
        finally:
            self._close_process()
            for call_id in self._subagent_calls:
                # A background agent lives in the process that just ended.
                self._on_subagent(call_id, "", SUBAGENT_STOPPED, tr("Stopped when the turn ended"))
            self._on_done()

    def _run_compaction(self) -> None:
        """Keep the original session until a summarized replacement is saved."""
        if not self._session_id:
            self._fail(tr("There is no Command Code conversation to compact."))
            return
        prompts = [
            "Summarize this conversation for another coding agent to continue. "
            "Preserve the user's objective, constraints, decisions, files changed, "
            "validation results, and unfinished work. Return only the summary. "
            "Do not run tools or change files.",
        ]
        session: Optional[str] = self._session_id
        model, effort = self._model, self._effort
        for stage in range(2):
            if self._cancelled:
                return
            answers: list[str] = []
            sessions: list[str] = []
            self._on_activity(
                "tool",
                tr("Summarizing conversation")
                if stage == 0
                else tr("Saving compacted conversation"),
            )
            child = CommandcodeWorker(
                prompts[stage],
                session,
                self._cwd,
                "plan",
                model=model,
                effort=effort,
                additional_dirs=self._additional_dirs,
                # Summarizing an empty conversation would "succeed" with a
                # content-free replacement session, so a lost session fails
                # the compaction instead of being retried fresh.
                allow_session_retry=False,
                auto_free_fallback=self._auto_free_fallback,
                on_session=sessions.append,
                on_started=self._notify_started,
                on_activity=lambda kind, text: (
                    self._on_activity(kind, text) if kind == "notice" else None
                ),
                on_complete=answers.append,
                on_failed=self._compaction_child_failed,
                on_done=lambda: None,
            )
            self._compact_child = child
            if self._cancelled:
                child.cancel()
            child.run()
            self._compact_child = None
            if child.fallback_model:
                self.fallback_model = model = child.fallback_model
                effort = ""
            if self._failed or self._cancelled:
                return
            if not answers or not sessions:
                self._fail(
                    tr(
                        "Command Code did not save the compacted conversation. The original session is still selected."
                    )
                )
                return
            if stage == 0:
                session = None
                prompts.append(
                    "The following summary is prior conversation context. Retain it for the user's next message. "
                    "Do not perform the pending work or run tools. Acknowledge briefly.\n\n"
                    + answers[-1]
                )
            else:
                self._remember_session(sessions[-1])
                self._completed = True
                self._on_complete(
                    tr(
                        "Conversation compacted into a new session. The original remains in Recent Conversations."
                    )
                )

    def _compaction_child_failed(self, message: str) -> None:
        """A compaction child failed; say why in compaction's own words.

        The only child failure with its own wording is the one thing being
        compacted not being there, which Command Code reports as a bare
        resume error. Either way nothing was changed, and the dead id is
        dropped so the next message does not fail the same way.
        """
        if "found to resume" in message:
            self.lost_session = True
            self._fail(tr(_COMPACT_SESSION_LOST))
        else:
            self._fail(message)

    def _do_run(self) -> None:
        if self._cancelled:
            return
        binary = find_backend_cli(BACKEND_COMMANDCODE)
        if not binary:
            self._fail(tr("Command Code is not installed. Run: npm install -g command-code"))
            return
        if self._auto_route and self._prompt and not self._prompt.lstrip().startswith("/"):
            try:
                chosen = route(
                    self._prompt,
                    context_tokens=self._auto_context_tokens,
                    cancel_event=self._cancel_event,
                    leaderboard=commandcode_leaderboard_models(),
                )
                if chosen.model:
                    self._model = chosen.model
                    self._effort = self._effort or chosen.effort
                    note = chosen.describe()
                elif chosen.cooldown:
                    note = tr(
                        "Auto could not confirm a free model during cooldown; "
                        "using the Command Code default."
                    )
                else:
                    note = tr(
                        "Auto could not confirm a current model; using the Command Code default."
                    )
            except Exception:  # noqa: BLE001 - routing must never stop a turn
                note = tr("Auto routing unavailable; using the Command Code default.")
            if self._cancelled:
                return
            self._on_activity("auto_route", note)
        if self._cancelled:
            return
        self._run_turn(binary, self._effort, self._model)
        # Each recoverable pre-start failure is retried once, in whatever
        # order they arrive: the CLI resolves --resume before it checks
        # effort, so a lost session still leaves the effort to refuse, and a
        # refused effort still leaves the session to lose. Four slots, one
        # per retry kind: effort, session, capacity model, free model.
        for _ in range(4):
            if self._cancelled or self._failed:
                break
            if self._effort_refused and not self._effort_retried:
                # The level died on this model before the turn started;
                # nothing was persisted server-side, so the same prompt runs
                # again. When the refusal named the levels the model does
                # take, the retry carries the strongest of them; a model
                # that takes none is rerun bare, as before.
                self._effort_retried = True
                retry_effort = strongest_effort(self._effort_supported)
                if retry_effort and retry_effort != self._run_effort:
                    self._on_activity(
                        "tool",
                        tr(
                            "{effort_note} Running the turn with {retry_effort} instead.",
                            effort_note=self._effort_note,
                            retry_effort=retry_effort,
                        ),
                    )
                else:
                    retry_effort = ""
                    self._on_activity(
                        "tool",
                        tr(
                            "{effort_note} Running the turn without one.",
                            effort_note=self._effort_note,
                        ),
                    )
                self._close_process()
                self._reset_run_state()
                self._run_turn(binary, retry_effort, self._run_model)
                continue
            if self._session_lost and not self._session_retried:
                # The saved conversation is gone; nothing was persisted, so
                # the same prompt runs as a fresh conversation and its new
                # session id is reported through on_session as any other.
                self._session_retried = True
                self._on_activity("tool", tr(_SESSION_LOST_NOTE))
                self._close_process()
                self._reset_run_state()
                self._session_id = None
                self._run_turn(binary, self._run_effort, self._run_model)
                continue
            if self._capacity_retry is not None and not self._capacity_retried:
                target = self._capacity_retry
                notice = tr(
                    "Command Code providers at capacity for {capacity_failed_model}. "
                    "Retrying with {model}.",
                    capacity_failed_model=self._capacity_failed_model,
                    model=target.model,
                )
                self._rerun_on_model(
                    binary, target, lambda: setattr(self, "_capacity_retried", True), notice
                )
                continue
            if self._free_fallback is not None and not self._free_fallback_retried:
                target = self._free_fallback
                notice = tr(
                    _FREE_RETRY_NOTICES.get(
                        self._free_fallback_code,
                        "Command Code provider capacity reached. Retrying with free model {model}.",
                    ),
                    model=target.model,
                )
                self._rerun_on_model(
                    binary, target, lambda: setattr(self, "_free_fallback_retried", True), notice
                )
                continue
            break
        self._clean_end = True

    def _rerun_on_model(
        self, binary: str, target: Route, mark_retried: Callable[[], None], notice: str
    ) -> None:
        """Switch this turn to another model and run it again."""
        mark_retried()
        self.fallback_model = target.model
        self._on_activity("notice", notice)
        self._close_process()
        self._reset_run_state()
        self._run_turn(binary, target.effort, target.model)

    def _run_turn(self, binary: str, effort: str, model: str) -> None:
        """One process for the prompt: started, streamed, and finished."""
        self._run_effort = effort
        self._run_model = model
        from commandcode_backend import commandcode_program

        command = (
            commandcode_program(binary)
            + build_command(
                binary,
                self._permission_mode,
                model,
                effort,
                self._session_id,
                self._additional_dirs,
            )[1:]
        )
        self._warn_about_bypass_limits()
        try:
            proc = owned_popen(  # noqa: S603 - fixed argv, no shell
                command,
                cwd=self._cwd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                encoding="utf-8",
                errors="replace",
                env=_commandcode_env(binary, self._permission_mode),
                **own_group_kwargs(),
                **no_window_kwargs(),
            )
        except (OSError, ValueError) as exc:
            self._fail(tr("Could not start Command Code: {error}", error=exc))
            return
        self._proc = proc
        # Stop can arrive while Popen is creating the process. cancel() had
        # no process to kill then; do not let that late child run the prompt.
        if self._cancelled:
            end_process_group(proc)
            return
        self._stderr_thread = threading.Thread(target=self._read_stderr, args=(proc,), daemon=True)
        self._stderr_thread.start()
        self._send_prompt(proc)
        self._read_stdout(proc)
        self._finish(proc)

    def _reset_run_state(self) -> None:
        """Forget the refused run before a retry. Which retries are spent is
        kept by the retry loop, not here: the session retry preserves the
        effort retry's one shot, since its run still carries the effort."""
        self._effort_refused = False
        self._effort_supported = []
        self._free_fallback = None
        self._capacity_retry = None
        self._result_error = ""
        with self._error_lock:
            self._error_lines = []
        self._assistant_parts = []
        self._message_streamed = False
        self._thinking_parts = []
        self._fed_parts = 0
        self._answer_streamer = SentenceStreamer(self._emit_answer)
        self._tool_names = {}
        self._tool_subjects = {}
        self._tool_inputs = {}
        self._tool_ran = False
        self._last_refusal = ""
        self._gap_note_said = False

    def _warn_about_bypass_limits(self) -> None:
        """Say up front what this bypass turn will still be refused.

        Read from Command Code's own settings rather than waited for: the one
        that matters most, ``permissions.disableBypass``, is announced on
        stderr and nowhere else, and a windowed run keeps stderr for the
        failure report, so it would never be heard at all.
        """
        if self._permission_mode != _BYPASS_MODE:
            return
        from commandcode_backend import commandcode_bypass_limits

        for note in commandcode_bypass_limits(self._cwd):
            self._on_activity("tool", note)

    def _send_prompt(self, proc: subprocess.Popen) -> None:
        """Write the prompt and close the pipe, so the CLI stops reading stdin."""
        stdin = proc.stdin
        if stdin is None:
            return
        try:
            stdin.write(self._prompt.rstrip("\n") + "\n")
            stdin.flush()
        except (OSError, ValueError):
            pass
        finally:
            try:
                stdin.close()
            except (OSError, ValueError):
                pass

    def _read_stderr(self, proc: subprocess.Popen) -> None:
        read_stderr_lines(proc.stderr, self._error_lines, STDERR_KEEP_LINES, self._error_lock)

    def _error_tail(self) -> str:
        with self._error_lock:
            # The first is about a tool BlindPilot asked for, not about the
            # failure, and an error is often printed twice.
            lines = [line for line in self._error_lines if not line.startswith("--tools-enable:")]
        return "\n".join(dict.fromkeys(lines[-6:])).strip()

    def _effort_refusal_line(self) -> str:
        """The stderr line refusing this run's effort, or "" when it did not.

        A level sent to a model that takes none -- or one outside the
        model's own levels -- ends the run before it starts: exit 1, empty
        stdout, and either "X has no adjustable reasoning effort." or
        'Unknown effort "y". Supported: a, b, c' on stderr. The line is kept
        as the announcement for the retry, and only a run that produced
        nothing qualifies, so a mid-turn mention of effort can never trigger
        a second run.
        """
        if not self._run_effort or self._session_seen or self._assistant_parts:
            return ""
        with self._error_lock:
            lines = list(self._error_lines)
        for line in lines:
            lowered = line.casefold()
            if "has no adjustable reasoning effort" in lowered or lowered.startswith(
                "unknown effort"
            ):
                self._effort_note = line.strip().rstrip(".")
                if lowered.startswith("unknown effort"):
                    # 'Unknown effort "xhigh". Supported: low, high, max' --
                    # the levels this model takes, in the CLI's own words.
                    marker = lowered.find("supported:")
                    if marker >= 0:
                        rest = lowered[marker + len("supported:") :]
                        self._effort_supported = [
                            name.strip().strip(".")
                            for name in rest.split(",")
                            if name.strip().strip(".")
                        ]
                return self._effort_note
        return ""

    def _session_lost_line(self) -> str:
        """The stderr line saying the session to resume is gone, or "".

        A --resume whose session no longer exists -- cleaned up, or saved in a
        different project folder -- ends the run before it starts (measured at
        1.69.0: `No session "<id>" found to resume.` on stderr, empty stdout).
        Only a run that produced nothing qualifies, so a mid-turn mention can
        never spend the prompt on a second run.
        """
        if self._session_seen or self._assistant_parts:
            return ""
        with self._error_lock:
            lines = list(self._error_lines)
        for line in lines:
            if "No session" in line and "found to resume" in line:
                return line.strip()
        return ""

    def _read_stdout(self, proc: subprocess.Popen) -> None:
        stdout = proc.stdout
        if stdout is None:
            return
        for raw in stdout:
            if self._cancelled:
                break
            line = raw.strip()
            if not line:
                continue
            try:
                frame = json.loads(line)
            except ValueError:
                # Not protocol. It is not a reason to stop reading a stream
                # that is otherwise well-formed.
                continue
            if isinstance(frame, dict):
                self._handle_frame(frame)

    def _handle_frame(self, frame: dict) -> None:
        kind = str(frame.get("type") or "")
        if kind == "result":
            self._handle_result(frame)
            return
        if kind != "event":
            return
        event = frame.get("event")
        if isinstance(event, dict):
            self._handle_event(event)

    def _handle_event(self, event: dict) -> None:
        etype = str(event.get("type") or "")
        if etype == "run_start":
            session = str(event.get("sessionId") or "")
            if session:
                self._remember_session(session)
            self._notify_started()
        elif etype == "text_delta":
            delta = str(event.get("delta") or "")
            if delta:
                # Assistant answer text, held until it completes a sentence so
                # the screen reader never reads a torn word.
                self._assistant_parts.append(delta)
                self._message_streamed = True
                self._release_streamed()
        elif etype == "thinking_delta":
            # Held for thinking_end: a row per delta was a row per word.
            self._thinking_parts.append(str(event.get("delta") or ""))
        elif etype == "thinking_end":
            thought = str(event.get("text") or "") or "".join(self._thinking_parts)
            self._thinking_parts = []
            if thought.strip():
                self._on_activity("thinking", thought.strip())
        elif etype == "tool_queued":
            call_id = str(event.get("toolCallId") or "")
            if call_id:
                self._tool_names[call_id] = str(event.get("toolName") or tr("tool"))
                self._tool_subjects[call_id] = _tool_subject(event.get("input"))
                params = event.get("input")
                self._tool_inputs[call_id] = params if isinstance(params, dict) else {}
        elif etype == "tool_running":
            self._tool_running(event)
        elif etype == "tool_completed":
            self._tool_completed(event)
        elif etype == "tool_denied":
            self._tool_denied(event)
        elif etype in ("subagent_start", "subagent_progress", "subagent_stop"):
            self._subagent_event(etype, event)
        elif etype in ("tool_errored", "tool_hook_blocked"):
            if etype == "tool_errored":
                self._tool_ran = True
            call_id = str(event.get("toolCallId") or "")
            if call_id in self._subagent_calls:
                self._subagent_calls.discard(call_id)
                reason = subagent_line(event.get("error") or event.get("hookOutput"))
                self._on_subagent(call_id, "", SUBAGENT_FAILED, reason or tr("Failed"))
            self._tool_refused(event)
        elif etype == "message_end":
            self._end_message(event)
        elif etype == "tool_update":
            self._tool_ran = True
        elif etype == "model_request_end":
            self._note_context_usage(event.get("usage"))
        elif etype in (
            "turn_start",
            "message_start",
            "message_update",
            "model_request_start",
            "model_trace",
            "thinking_start",
            "turn_end",
            "run_end",
            # The result line, the exit code or the tool's own events say it.
            "run_error",
            "continuation_recovery",
            "tool_hooks",
            "tool_input_coerced",
            "tool_input_repaired",
            "subagent_backgrounded",
            "session_titled",
        ):
            # Bookkeeping and lifecycle frames: nothing to say about them that
            # the tool and text events have not already said.
            return
        elif etype == "api_retry":
            reason = str(event.get("error") or "").strip()
            line = tr(
                "Command Code is retrying (attempt {attempt})", attempt=event.get("attempt") or 1
            )
            self._on_activity("tool", f"{line}: {reason}" if reason else line)
        elif etype == "stream_restart":
            self._release_all()
            self._on_activity(
                "tool", tr("Command Code lost the connection and is starting this answer again")
            )
        elif etype == "notice" and str(event.get("message") or "").strip():
            self._on_activity("notice", str(event["message"]).strip())
        else:
            self._generic_event(etype, event)

    def _subagent_event(self, etype: str, event: dict) -> None:
        """A nested agent run by the agent tool, keyed by that tool call's id.

        subagent_start and subagent_stop bracket the run, and each tool call
        the child makes arrives as subagent_progress. The task the child was
        given is the agent tool's own input, remembered from tool_queued.
        """
        call_id = str(event.get("toolCallId") or "")
        if not call_id:
            return
        if etype in ("subagent_start", "subagent_progress"):
            self._tool_ran = True
        params = self._tool_inputs.get(call_id, {})
        kind = str(event.get("subagentType") or tr("agent"))
        if etype == "subagent_start":
            self._subagent_calls.add(call_id)
            name = subagent_line(params.get("description") or kind, 80)
            task = subagent_line(params.get("prompt") or params.get("task"))
            self._on_subagent(
                call_id, name, SUBAGENT_RUNNING, tr("Task: {task}", task=task) if task else ""
            )
        elif etype == "subagent_progress":
            tool = str(event.get("toolName") or tr("tool"))
            # The child's input arrives as its one telling value, a string.
            tool_input = event.get("toolInput")
            if not isinstance(tool_input, dict):
                keys = ("command", "file_path", "path", "pattern", "query")
                tool_input = dict.fromkeys(keys, str(tool_input or ""))
            self._on_subagent(
                call_id,
                "",
                "",
                _tool_label(tool, tool_input),
            )
        else:
            self._subagent_calls.discard(call_id)
            tokens = event.get("tokensUsed")
            line = (
                tr("Finished, {tokens} tokens", tokens=tokens)
                if isinstance(tokens, int) and tokens
                else tr("Finished")
            )
            self._on_subagent(call_id, "", SUBAGENT_COMPLETED, line)

    def _remember_session(self, session: str) -> None:
        if session and session != self._session_seen:
            self._session_seen = session
            if (
                self._session_retried
                or self._compact
                or self._free_fallback_retried
                or self._capacity_retried
            ):
                # A retry may replace the failed run's id; compaction replaces
                # the conversation. The caller must adopt the new id.
                self.session_replaced = True
            self._on_session(session)

    def _notify_started(self) -> None:
        if not self._started_notified:
            self._started_notified = True
            self._on_started()

    def _tool_running(self, event: dict) -> None:
        call_id = str(event.get("toolCallId") or "")
        name = str(event.get("toolName") or self._tool_names.get(call_id, tr("tool")))
        params = dict(self._tool_inputs.get(call_id, {}))
        # Usually null; when set it is the best detail for a tool with no
        # phrasing of its own.
        description = str(event.get("description") or "").strip()
        if description:
            params["description"] = description
        self._tool_ran = True
        self._on_activity("tool", _tool_label(name, params))

    def _tool_completed(self, event: dict) -> None:
        self._tool_ran = True
        result = _result_text(event.get("result")).strip()
        if result:
            # The output alone, as Claude and Codex show it: the step row above
            # already said which tool this was.
            self._on_activity("result", result)

    def _tool_denied(self, event: dict) -> None:
        """Say which tool was refused, and why bypass did not stop it.

        The event carries the call id and the tool name and nothing else --
        the reason goes to the model, in the tool result, not onto the stream
        -- so the name and the subject already remembered from ``tool_queued``
        are what a listener gets. Without this the refusal arrived as the bare
        word "tool_denied" through the unknown-event path, which says a tool
        was refused without saying which one.
        """
        call_id = str(event.get("toolCallId") or "")
        name = str(event.get("toolName") or self._tool_names.get(call_id, tr("tool")))
        subject = self._tool_subjects.get(call_id, "")
        line = (
            tr("Refused: {name}: {reason}", name=name, reason=subject)
            if subject
            else tr("Refused: {name}", name=name)
        )
        if name in _WITHHELD_HEADLESS_TOOLS:
            line += tr(" — Command Code withholds this tool from a headless run.")
        self._last_refusal = line
        self._on_activity("tool", line)
        self._say_bypass_gap()

    def _tool_refused(self, event: dict) -> None:
        """A tool that failed, or one a pre-tool hook blocked.

        Command Code's own print-mode permission gate is such a hook: outside
        bypass it blocks the file and shell tools and puts its reason in
        ``hookOutput``, which is the sentence worth repeating.
        """
        call_id = str(event.get("toolCallId") or "")
        name = str(event.get("toolName") or self._tool_names.get(call_id, tr("tool")))
        blocked = "hookOutput" in event
        detail = str(event.get("hookOutput") or event.get("error") or "").strip()
        first = detail.splitlines()[0][:200] if detail else ""
        print_mode = blocked and _PRINT_MODE_BLOCK in detail
        if print_mode:
            first = self._tool_subjects.get(call_id, "")
        if blocked:
            line = (
                tr("Blocked: {name}: {reason}", name=name, reason=first)
                if first
                else tr("Blocked: {name}", name=name)
            )
        else:
            line = (
                tr("Failed: {name}: {reason}", name=name, reason=first)
                if first
                else tr("Failed: {name}", name=name)
            )
        self._last_refusal = line
        self._on_activity("tool", line)
        if print_mode and not self._block_note_said:
            self._block_note_said = True
            self._on_activity("notice", tr(_PRINT_MODE_BLOCK_NOTE))
        if blocked:
            self._say_bypass_gap()

    def _say_bypass_gap(self) -> None:
        """Explain, once a turn, why a bypass run still refused something."""
        if self._gap_note_said or self._permission_mode != _BYPASS_MODE:
            return
        self._gap_note_said = True
        self._on_activity("tool", tr(_BYPASS_GAP_NOTE))

    def _say_capacity_no_retry(self) -> None:
        """Explain, once a turn, why a capacity stop could not switch models."""
        if self._capacity_note_said or not self._auto_free_fallback:
            return
        self._capacity_note_said = True
        self._on_activity("notice", tr(_CAPACITY_NO_RETRY))

    def _note_context_usage(self, usage: object) -> None:
        """Remember the context size the last model request carried.

        The request's input side is the conversation the next turn re-reads:
        uncached input plus the cache it hit and wrote. The CLI's
        print-mode stream reports no window size, so the pair carries 0
        there and the tab keeps the window it already knows.
        """
        if not isinstance(usage, dict):
            return
        used = sum(
            _as_int(usage.get(key))
            for key in ("inputTokens", "cacheReadTokens", "cacheWriteTokens")
        )
        if used > 0:
            self.context_tokens = (used, 0)

    def _end_message(self, event: dict) -> None:
        """Finish one model message before the next begins.

        A turn with tools is several messages, and their deltas arrive with no
        break between them, so "## Reading a.txt" and "## Editing a.txt" ran
        together into one line and waited for a sentence end that never came.
        Each message now ends its paragraph here, the way each of Claude's
        text blocks is its own. A message that came whole rather than as
        deltas is taken from its content.
        """
        if not self._message_streamed:
            text = _content_text(event.get("content"))
            if text.strip():
                self._assistant_parts.append(text)
        self._message_streamed = False
        self._release_all()
        text = "".join(self._assistant_parts)
        if text.strip() and not text.endswith("\n\n"):
            # Already said, so only the break is added — and it is marked
            # fed, so the streamer never says it either.
            self._assistant_parts.append("\n\n")
            self._fed_parts = len(self._assistant_parts)

    def _generic_event(self, etype: str, event: dict) -> None:
        """Say something for an event kind this file has never heard of.

        A newer Command Code that streams a kind we do not know about should
        still be visible in the transcript rather than silently swallowed.
        """
        detail = (
            str(event.get("description") or "")
            or _content_text(event.get("content"))
            or str(event.get("text") or "")
            or str(event.get("delta") or "")
            or str(event.get("message") or "")
            or str(event.get("error") or "")
        ).strip()
        first = detail.splitlines()[0][:120] if detail else ""
        self._on_activity("tool", f"{etype}: {first}" if first else etype)

    def _handle_result(self, frame: dict) -> None:
        if self._completed or self._failed:
            # The reader does not stop at a result line, so a second one must
            # not announce the finished turn again.
            return
        subtype = str(frame.get("subtype") or "")
        session = str(frame.get("sessionId") or "")
        if session:
            self._remember_session(session)
        self._release_all()
        if self.context_tokens is None:
            # A run whose stream carried no model_request_end still reports
            # its usage totals here; one request's totals ARE its context.
            self._note_context_usage(frame.get("usage"))
        if subtype not in ("success", "max_turns"):
            # Exit code decides whether an empty pre-start error can use the
            # one automatic free-model retry. Do not fail until _finish.
            # An unknown subtype lands here too: the protocol naming
            # something new must not be read as a finished answer.
            self._result_error = self._error_text(frame) or tr("Command Code reported an error.")
            return
        if subtype == "max_turns":
            # Out of turns, which is not the same as a failed turn: print mode
            # returns the partial answer in this result and exits 8, the way it
            # returns an answer cut off any other way. Reporting it as an error
            # threw away everything the turn had done - the files written, the
            # tests run - and left the user with a failure and no work to show.
            final = str(frame.get("finalText") or "").strip()
            text = final or "".join(self._assistant_parts).strip()
            if not text:
                self._fail(tr(_TURN_LIMIT_FAILURE, turns=COMMANDCODE_MAX_TURNS))
                return
            # Kept, not discarded, and said before the answer is settled so it
            # is not mistaken for a finished one - the same treatment a FreeBuff
            # turn cut off at its hour gets.
            self._on_activity("notice", tr(_TURN_LIMIT_NOTE, turns=COMMANDCODE_MAX_TURNS))
            self._completed = True
            self._on_complete(text)
            return
        if str(frame.get("stopReason") or "") == "permission_denied":
            self._permission_stopped(frame)
            return
        final = str(frame.get("finalText") or "").strip()
        text = final or "".join(self._assistant_parts).strip()
        self._completed = True
        self._on_complete(text or tr("Finished with nothing to say."))

    def _permission_stopped(self, frame: dict) -> None:
        """A refusal nobody could answer ended the run, and the answer it made
        is kept.

        Command Code hands a policy denial back to the model - a permissions.deny
        match, a mode gate, a tool name that does not exist - and the turn carries
        on. A denial from anywhere else ends the whole run instead, which is what
        a prompt becomes when there is nobody to answer it: a permissions.ask
        rule, the root and home deletion breaker, a hook, or a permission check
        that threw. Measured here: a bypass run with a permissions.ask rule that
        matched exits 0, carries the text the turn had produced, and stops. That
        text is an answer cut off, so it is kept and said to be partial, the same
        way a turn out of turns is - only a stop with nothing to hand back is the
        failure it used to be reported as every time.
        """
        self._say_bypass_gap()
        lead = tr("{refusal} — ", refusal=self._last_refusal) if self._last_refusal else ""
        final = str(frame.get("finalText") or "").strip()
        text = final or "".join(self._assistant_parts).strip()
        if not text:
            self._fail(lead + tr(_PERMISSION_STOP_FAILURE))
            return
        self._on_activity("notice", lead + tr(_PERMISSION_STOP_NOTE))
        self._completed = True
        self._on_complete(text)

    def _error_text(self, frame: dict) -> str:
        error = frame.get("error")
        if isinstance(error, dict):
            return str(error.get("message") or "").strip()
        return str(error or "").strip()

    def _finish(self, proc: subprocess.Popen) -> None:
        """Report the outcome once the stream has ended."""
        code: Optional[int] = None
        try:
            code = proc.wait(timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            # A pipe that never closes must not hold the turn open.
            end_process_group(proc)
            try:
                code = proc.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                code = None
        if self._cancelled:
            if not self._failed and not self._completed:
                self._release_all()
                text = "".join(self._assistant_parts).strip()
                self._completed = True
                self._on_complete(text or tr("Stopped"))
            return
        if code == 0 and self._run_model:
            try:
                record_model_outcome(self._run_model, success=True)
            except Exception:  # noqa: BLE001 - feedback must never mask a turn
                pass
        if code in (5, 10):
            # Record every real limit stop, even when replay is unsafe because
            # the turn already produced output or Auto fallback is disabled.
            if not record_limit_hit(code):
                # The lock timed out or the state file could not be written:
                # paid models are NOT withheld, and pretending otherwise
                # would walk straight back into the same stop.
                self._on_activity(
                    "notice",
                    tr(
                        "Command Code's cooldown could not be recorded; paid models "
                        "may be chosen again before the limit actually resets."
                    ),
                )
        if self._completed or self._failed:
            return
        # Whatever is decided next reads stderr, so the reader is joined
        # first: stdout can hit end-of-file while the refusal line is still
        # in the other pipe.
        reader = self._stderr_thread
        self._stderr_thread = None
        if reader is not None:
            reader.join(timeout=5)
        if self._effort_refusal_line() and not self._effort_retried:
            # The level died on this model before the turn started -- exit 1,
            # empty stdout, the reason on stderr -- so the turn is retried
            # bare rather than failed. Handled here, not in _do_run, because
            # only a run that produced nothing may be rerun silently.
            self._effort_refused = True
            return
        if self._allow_session_retry and self._session_lost_line() and not self._session_retried:
            # The saved conversation is gone; the turn is retried fresh the
            # same way, by _do_run. The caller's id is dead either way.
            self._session_lost = True
            self.lost_session = True
            return
        if self._capacity_stop(code):
            # The upstream is out of providers for this model. The stop is
            # recorded whether or not the turn may be replayed, the same way
            # a rate or credit stop is, so the next turn picks a model whose
            # providers are still up.
            record_capacity_hit(self._run_model)
            try:
                record_model_outcome(self._run_model, infra_failure=True)
            except Exception:  # noqa: BLE001 - feedback must never mask a turn
                pass
            if self._can_retry_after_capacity():
                target = self._paid_capacity_retry()
                if target is not None:
                    self._capacity_retry = target
                    self._capacity_failed_model = self._run_model
                    return
                # No other paid model in the tier: the confirmed-free path,
                # the same one a rate or credit stop falls back to.
                if not self._free_fallback_retried:
                    fallback = self._free_fallback_model()
                    if fallback is not None:
                        self._free_fallback = fallback
                        self._free_fallback_code = code or 0
                        return
                    self._on_activity(
                        "notice", tr("Auto free retry unavailable: no confirmed free model.")
                    )
            else:
                # Otherwise fall through: the stop is reported like any other
                # non-zero exit, with the server's own text on its tail -- but
                # not silently when Auto could have switched models and did not.
                self._say_capacity_no_retry()
        if self._can_retry_with_free_model(code):
            fallback = self._free_fallback_model()
            if fallback is not None:
                self._free_fallback = fallback
                self._free_fallback_code = code or 0
                return
            self._on_activity("notice", tr("Auto free retry unavailable: no confirmed free model."))
        elif self._auto_free_fallback and code in (5, 10) and not self._free_fallback_retried:
            self._on_activity(
                "notice",
                tr("Auto free retry skipped: this turn already ran a tool.")
                if self._tool_ran
                else tr("Auto free retry skipped: this turn already produced an answer."),
            )
        message = _EXIT_MESSAGES.get(code) if code is not None else None
        if message:
            message = tr(message, turns=COMMANDCODE_MAX_TURNS)
        if self._result_error:
            message = f"{message} {self._result_error}" if message else self._result_error
        if message is None:
            shutdown = windows_shutdown_words(code, "Command Code")
            if shutdown:
                message = shutdown
            else:
                message = tr("Command Code stopped before the turn completed")
                # A missing code and a clean exit 0 with no result line say
                # different things to whoever debugs them, so both are named.
                message += tr(" (exit code {code}).", code=code) if code is not None else "."
        detail = self._error_tail()
        if self._result_error and self._result_error in detail:
            detail = ""
        if detail:
            message = f"{message} {detail}"
        if self._free_fallback_retried:
            message = tr(
                "Command Code's free fallback {run_model} also failed: {message}",
                run_model=self._run_model,
                message=message,
            )
        self._fail(message[:600])

    def _safe_to_replay(self) -> bool:
        """Auto routing is on and the turn has produced nothing to keep.

        A mid-turn stop keeps whatever it made, so only a stop before any
        answer or tool may spend a prompt on a second run.
        """
        return self._auto_free_fallback and not self._assistant_parts and not self._tool_ran

    def _can_retry_with_free_model(self, code: Optional[int]) -> bool:
        """Whether a rate or credit stop is safe to replay once on free."""
        return self._safe_to_replay() and not self._free_fallback_retried and code in (5, 10)

    def _capacity_stop(self, code: Optional[int]) -> bool:
        """Whether this run died on a provider-capacity stop.

        Exit 1 with the server's own capacity text on stderr -- the CLI does
        not have an exit code of its own for it, so the text is the signal.
        """
        if code in (None, 0):
            return False
        with self._error_lock:
            lines = list(self._error_lines)
        return any(_CAPACITY_MARKERS.search(line) for line in lines)

    def _can_retry_after_capacity(self) -> bool:
        """Whether a capacity stop is safe to replay once on another model.

        The same guard as the free-model retry; only the kind-specific
        spent-shot check differs.
        """
        return self._safe_to_replay() and not self._capacity_retried

    def _paid_capacity_retry(self) -> Optional[Route]:
        """The next paid model of the same tier, excluding the one that failed.

        Free candidates are excluded from the ask: a QUICK task's normal
        pick is a free model, and a capacity retry must stay on paid while
        any paid candidate remains. Free stays the separate last-resort
        fallback when none does.
        """
        try:
            chosen = route(
                self._prompt,
                include_free=False,
                exclude_models={self._run_model},
                context_tokens=self.context_tokens[0] if self.context_tokens else None,
                cancel_event=self._cancel_event,
                leaderboard=commandcode_leaderboard_models(),
            )
        except Exception:  # noqa: BLE001 - optional routing must not mask the CLI failure
            return None
        # A free answer (or none at all) is the free fallback's job, not a
        # paid retry.
        if not chosen.model or not chosen.cost:
            return None
        if chosen.model.casefold() == self._run_model.casefold():
            return None
        return chosen

    def _free_fallback_model(self) -> Optional[Route]:
        """The best confirmed free model other than this run's model."""
        try:
            candidate = best_free_model(
                exclude_model=self._run_model, cancel_event=self._cancel_event
            )
        except Exception:  # noqa: BLE001 - optional routing must not mask the CLI failure
            return None
        if candidate is None or candidate.model.casefold() == self._run_model.casefold():
            return None
        return candidate

    def _close_process(self) -> None:
        proc = self._proc
        if proc is None:
            return
        if proc.poll() is None:
            end_process_group(proc)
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

    def _fail(self, message: str) -> None:
        if self._failed:
            return
        self._failed = True
        self._on_failed(message)

    # -- streaming helpers -------------------------------------------------

    def _emit_answer(self, text: str) -> None:
        self._on_activity("assistant", text)

    def _feed_streamer(self) -> None:
        """Hand the streamer only the parts it has not seen yet.

        Joining every part on every delta made a long answer cost the
        square of its length; the streamer keeps just the unreleased tail.
        """
        while self._fed_parts < len(self._assistant_parts):
            self._answer_streamer.feed(self._assistant_parts[self._fed_parts])
            self._fed_parts += 1

    def _release_streamed(self) -> None:
        self._feed_streamer()

    def _release_all(self) -> None:
        self._feed_streamer()
        self._answer_streamer.flush()


def _as_int(value: object) -> int:
    """A numeric field from the CLI's stream, or 0 when it is not one."""
    try:
        return int(value)  # type: ignore[call-overload]
    except (TypeError, ValueError):
        return 0


def _content_text(content: object) -> str:
    """The text blocks of a message content array, joined."""
    if not isinstance(content, list):
        return ""
    return "".join(
        str(block.get("text") or "")
        for block in content
        if isinstance(block, dict) and block.get("type") == "text"
    )


def _result_text(result: object) -> str:
    """The text of a tool result, which Command Code sends as content blocks."""
    if isinstance(result, list):
        return _content_text(result)
    if isinstance(result, str):
        return result
    return ""


def _tool_label(name: str, params: dict) -> str:
    """The spoken step for a tool call, phrased the way Claude's are."""
    if name == "read_directory":
        path = str(params.get("path") or "").rstrip("/\\")
        folder = os.path.basename(path)
        return tr("Listing {folder}", folder=folder) if folder else tr("Listing a folder")
    return _tool_use_label(_CLAUDE_TOOL_NAMES.get(name, name), params)


def _tool_subject(payload: object) -> str:
    """The readable part of a tool's input: a command, path or query."""
    if not isinstance(payload, dict):
        return ""
    for key in ("command", "file_path", "path", "pattern", "query", "url", "prompt", "description"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""
