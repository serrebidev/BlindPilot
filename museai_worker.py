"""One muse.ai turn: send the message to the agent and wait for its reply.

The conversation is the main chat or a side chat. Selecting the backend opens
the main chat; a new conversation's first message opens a side chat
(``muse-cli session-start``) and reports its id as the session, so later
messages and a reopened conversation land in the same chat. The message goes
out with ``muse-cli send --thread <id> --wait <seconds>``, which watches the
chat's history and prints the agent's reply as JSON once it is complete.
While it waits, the chat is read every few seconds and each status update the
agent posts (``## Status ...``, progress notes) goes into the conversation as
it arrives, so the transcript holds everything the agent said, not only its
last word. Connection notices are left out. Alongside, ``muse-cli watch``
(patched by ``museai_cli_patch`` to subscribe like the web client) streams the
chat's live activity, and its text ("Fetching release") goes on the status
line as the web client shows it. The same watcher follows muse.ai's Activity
feed, so each task it starts and every command it runs or file it writes
becomes a row the moment muse.ai reports it, and a finished status message
reaches the conversation from the stream without waiting for the next read.

A message can also carry a decision: an option widget in its history payload
(the web app draws it as tappable options; its text holds only a placeholder
token). The options go to the panel as a "decision" activity, which shows
them as rows the user can pick from; picking one sends its text as an
ordinary message, the same thing the web app sends for a tap.

Never ``--wait 0``: the CLI closes the stream before the message is
delivered, and the message is lost without an error.

Cancelling stops the wait, not the agent: once a message is delivered,
muse.ai finishes the work on its own machine, and the reply turns up in the
muse.ai chat.

SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import datetime
import json
import re
import subprocess
import threading
import time
from typing import Optional

from owned_process import owned_popen
from agent_backends import (
    BACKEND_MUSEAI,
    _TurnWorker,
    find_backend_cli,
    subprocess_env,
)
from process_utils import (
    end_process_group,
    no_window_kwargs,
    own_group_kwargs,
)

# Real muse.ai work (browsing, connectors, SSH) takes minutes; an hour covers
# it. Past that the reply still lands in the chat, just not in this turn.
REPLY_WAIT_SECONDS = 3600
# How often the chat is read for status updates while the agent works.
# Two seconds keeps the wait for new content short: one read to see a
# message and one more to be sure its text has stopped growing (see
# `_steady`), so a status update lands within a few seconds of muse.ai
# posting it instead of ten.
STATUS_POLL_SECONDS = 2
# Approvals are checked on a turn's first history read and at most this
# often after that. The check is a muse-cli call of its own, and running
# it before every read made each relay wait on an unrelated call and
# doubled the calls the poll makes.
APPROVAL_CHECK_SECONDS = 15
# How far the PC's clock may run ahead of muse.ai's before a fresh status looks old.
STATUS_SKEW_SECONDS = 60
# A reply whose first status is stamped this much before the sent message
# still counts as its answer: the two clocks are the server's, but not one event.
REPLY_SLACK_MS = 2000
_TITLE_CHARS = 60
# The agent coming online is not something it said about the work.
_CONNECTION_NOTICES = (
    "connected",
    "reconnected",
    "online",
    "you're connected",
    "you are connected",
)


def _is_connection_notice(text: str) -> bool:
    return text.strip(" .!#\n").casefold() in _CONNECTION_NOTICES


# The placeholder the web app swaps for an inline widget. A message carrying
# a decision holds this token in its text in place of the choices themselves.
_WIDGET_TOKEN_RE = re.compile(r"[ \t]*\[\[?hatch_widget:[^\]\s]+\]\]?")


def message_choices(payload: dict) -> list[dict]:
    """The decision lines on one muse.ai message: the option widgets in its
    payload, each as {id, options, selected}, where `selected` is the option
    the user picked or None while the decision is still waiting. This is the
    same payload muse-cli's bridge turns into a message's choices; anything
    that is not an option widget with options is left out."""
    rows = []
    widgets = payload.get("widgets")
    for widget in widgets if isinstance(widgets, list) else []:
        if not isinstance(widget, dict) or widget.get("kind") != "option":
            continue
        data = widget.get("data")
        options = [
            option
            for option in (data.get("options") if isinstance(data, dict) else None) or []
            if isinstance(option, str) and option
        ]
        if not options:
            continue
        state = widget.get("state")
        inner = state.get("data") if isinstance(state, dict) else None
        picked = inner.get("selectedText") if isinstance(inner, dict) else None
        rows.append(
            {
                "id": str(widget.get("widget_id") or ""),
                "options": options,
                "selected": picked if isinstance(picked, str) and picked else None,
            }
        )
    return rows


def strip_widget_tokens(text: str) -> str:
    """The text with inline-widget placeholders removed: a widget's
    choices travel in the message payload, never in the token the text
    holds in their place."""
    return _WIDGET_TOKEN_RE.sub("", text)


def _plain(text: object) -> str:
    """muse.ai wraps names in Unicode isolates; a screen reader may read them out."""
    return " ".join(str(text or "").replace("⁨", "").replace("⁩", "").split())


def _epoch_ms(stamp: object) -> Optional[float]:
    try:
        when = datetime.datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=datetime.timezone.utc)
    return when.timestamp() * 1000


_FAILED = ("FAILED", "FAILURE", "ERROR", "ERRORED")


def activity_rows(
    payload: dict, agents: set[str], since_ms: float, said: dict[str, str]
) -> list[str]:
    """New rows from one `activity.updated` event: the task muse.ai started,
    what it says it is doing in it, and each tool call (the command it runs,
    the file it writes) as it starts and as it finishes.

    The event repeats the whole task each time, so `said` holds what has been
    said for each task and call, and only changes come back. Tasks of another
    chat's agent, and ones older than `since_ms`, are left out.
    """
    raw = payload.get("details")
    details: dict = raw if isinstance(raw, dict) else {}
    if str(details.get("activity_thread_agent_id") or "") not in agents:
        return []
    when = _epoch_ms(payload.get("timestamp"))
    if when is not None and when < since_ms:
        return []
    raw_goal = details.get("goal")
    goal: dict = raw_goal if isinstance(raw_goal, dict) else {}
    thread = str(payload.get("message_id") or goal.get("id") or "")
    rows = []
    task = _plain(goal.get("name") or payload.get("title"))
    if thread and task and thread not in said:
        said[thread] = ""
        rows.append(f"muse.ai started a task: {task}")
    step = _plain(payload.get("subtitle") or goal.get("subtitle"))
    finished = _plain(payload.get("status_title")) == "Finished activity"
    if thread and step and not finished and said.get(thread) != step:
        said[thread] = step
        rows.append(f"muse.ai: {step}")
    for action in details.get("goal_actions") or []:
        if not isinstance(action, dict) or not action.get("id"):
            continue
        key = str(action["id"])
        title = _plain(action.get("title"))
        report = _plain(action.get("report"))
        found = re.search(r"`([^`]+)`", report)
        command = found.group(1).strip() if found else ""
        status = str(action.get("status") or "").upper()
        before = said.get(key, "")
        if status in _FAILED:
            line = f"muse.ai: failed: {title or command}"
        elif status == "SUCCESS":
            line = f"muse.ai: {title or command}"
            if before.startswith(line):
                # Already said finished, with its command named.
                continue
            if command and not before and command not in line:
                line += f". Ran {command}"
        else:
            line = f"muse.ai is running {command}" if command else f"muse.ai: {title}"
        if line.rstrip(": ") != "muse.ai" and before != line:
            said[key] = line
            rows.append(line)
    return rows


def _json_from(text: str) -> Optional[dict]:
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        value = json.loads(text[start : end + 1])
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


class MuseAiWorker(_TurnWorker):
    """Run one muse.ai turn through ``muse-cli``."""

    _backend = BACKEND_MUSEAI

    def __init__(self, *args, follow_after: Optional[int] = None, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.follow_after = follow_after

    def _setup(self) -> None:
        self._proc: Optional[subprocess.Popen] = None
        # Each message's text as last read: muse.ai marks a message complete
        # while its text is still arriving, so one is taken only once two
        # reads in a row agree on it.
        self._last_text: dict[str, str] = {}
        # (seq, when) of every agent event last read, text or not: muse.ai's
        # working steps carry no text, but their count and time say it is busy.
        self._steps: list[tuple[int, int]] = []
        # The chat's messages as last read, steady or not. `_steady` keeps
        # it; `_watch` ends a follow with it when the live stream has
        # already relayed the answer the two-read rule is still waiting on.
        self._current_messages: list = []
        # The newest event seen in the chat, for the tab to watch past.
        self.last_seq = 0
        self.follow_after = None
        self._step_said = ""
        self._approval_seen: set[str] = set()
        self._approval_error_said = False
        # When approvals were last checked; 0 means not yet this turn, so
        # the first history read always checks.
        self._approvals_at = 0.0
        # `muse-cli watch`, streaming the chat's live status ("Fetching
        # release") while the turn runs; while it does, the step count is
        # left alone.
        self._watcher: Optional[subprocess.Popen] = None
        self._live_status = False
        # The newest event of any kind in the chat as last read: the message
        # this turn sends is the first user message past it. -1 until a read
        # succeeds: with no boundary, no status becomes a row.
        self._chat_seq = -1
        self._connected_said = False
        # The agent's messages already in the conversation, from the live
        # stream or a history read, whichever came first; only ones past
        # `_baseline` (the chat as it stood before this turn) count.
        self._relayed: set[str] = set()
        self._relay_lock = threading.Lock()
        self._baseline: Optional[int] = None
        # Decision widgets already shown, by id, with the pick last reported
        # for each: a decision is announced once, and once more when it is
        # answered on another client (the phone, the web) so the list can
        # mark it answered there too.
        self._choice_state: dict[str, Optional[str]] = {}

    def _check_approvals(self, binary: str) -> None:
        from museai_backend import (
            museai_result,
            museai_pending,
            museai_item_text,
            museai_decision_args,
            museai_allowed_decisions,
        )

        code, out, _err = self._run(binary, ["raw", "egress.approvals"], 60)
        try:
            pending = museai_pending(museai_result(_json_from(out) if code == 0 else None))
        except ValueError:
            if not self._approval_error_said:
                self._on_activity(
                    "tool",
                    "muse.ai approvals could not be checked. Open Model, muse.ai, Approvals to retry.",
                )
                self._approval_error_said = True
            return
        for approval in pending:
            approval_id = str(approval["approval_id"])
            if approval_id in self._approval_seen or self._cancelled:
                continue
            self._approval_seen.add(approval_id)
            try:
                allowed = museai_allowed_decisions(approval)
                request = museai_item_text("approvals", dict(approval, _pending=True))
            except ValueError:
                self._on_activity(
                    "tool",
                    "muse.ai returned unreadable approval details. Review the request in the muse.ai app.",
                )
                continue
            if self._on_permission is None or not {"allow_once", "deny"}.issubset(allowed):
                self._on_activity(
                    "tool",
                    "muse.ai needs an approval. Open Model, muse.ai, Approvals to review it.",
                )
                continue
            answer = self._on_permission(
                "Perform an action",
                {"Request": request},
                [],
            )
            if self._cancelled:
                return
            decision = "allow_once" if answer.get("behavior") == "allow" else "deny"
            args = museai_decision_args(approval_id, decision, str(answer.get("message") or ""))
            code, out, _err = self._run(binary, args, 60)
            try:
                museai_result(_json_from(out) if code == 0 else None)
            except ValueError:
                self._on_activity(
                    "tool",
                    "The muse.ai approval decision could not be sent. Open Model, muse.ai, Approvals to retry.",
                )

    def _start_status(self, binary: str, session: str) -> None:
        """Put what muse.ai says it is doing on the status line as it changes."""
        env = subprocess_env(binary)
        env["PYTHONIOENCODING"] = "utf-8"
        env["BLINDPILOT_MUSEAI_WATCH"] = session
        try:
            proc = owned_popen(  # noqa: S603 - fixed argv, no shell
                [binary, "watch"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                **own_group_kwargs(),
                **no_window_kwargs(),
            )
        except (OSError, ValueError):
            return
        self._watcher = proc
        threading.Thread(
            target=self._read_status, args=(proc, session, self._chat_seq), daemon=True
        ).start()

    def _read_status(self, proc: subprocess.Popen, session: str, boundary: int = -1) -> None:
        """`boundary` is the chat's newest event seq read before sending,
        taken when the watcher starts: later reads in the turn already
        include the sent message."""
        said = ""
        # The subscription replays from the start of what the server keeps; a
        # status older than this watcher (less a minute for clock skew) is
        # history, not current work.
        since_ms = (time.time() - STATUS_SKEW_SECONDS) * 1000
        # Rows are permanent, so they belong to this turn's work only. A sent
        # message is recognised when it comes through the stream, the first
        # user message past the chat as read before sending (a replayed copy
        # of the same words is older). The stream is not in order: the
        # reply's first status can arrive before the message's own echo. So
        # a reply is this turn's when its first status is stamped no earlier
        # than the message (a job left running after Stop started before it),
        # and steps that arrive ahead of the echo wait for it. Following sends
        # nothing, so the work under way is the work being followed.
        prompt = " ".join((self._prompt or "").split())
        anchored = not prompt
        sent_ms: Optional[float] = None
        first_seen: dict[str, float] = {}
        waiting: list[tuple[str, str]] = []
        listed = ""

        def ours(reply: str) -> bool:
            if not prompt:
                return True
            return sent_ms is not None and (
                not reply or first_seen.get(reply, sent_ms) >= sent_ms - REPLY_SLACK_MS
            )

        def add_row(reply: str, text: str) -> None:
            nonlocal listed
            if text != listed and ours(reply):
                listed = text
                self._on_activity("tool", text)

        # This chat's agents, from its own statuses: the activity feed is the
        # whole account's, and only work done here belongs in this tab.
        agents: set[str] = set()
        activity_said: dict[str, str] = {}
        for line in proc.stdout or ():
            event = _json_from(line) or {}
            raw = event.get("payload")
            body: dict = raw if isinstance(raw, dict) else {}
            name = event.get("event") or event.get("type")
            stamped = event.get("ts_ms")
            if name in ("agent.status", "task.status") and body.get("session_id") in (
                None,
                session,
            ):
                agents.update(str(body[k]) for k in ("agent_id", "root_agent_id") if body.get(k))
            if name == "activity.updated":
                if self._settled.is_set():
                    continue
                for text in activity_rows(body, agents, since_ms, activity_said):
                    if anchored:
                        add_row("", text)
                    else:
                        waiting.append(("", text))
                continue
            if isinstance(stamped, (int, float)) and stamped < since_ms:
                continue
            if name == "delta.message_done" and body.get("session_id") in (None, session):
                # A finished message, the moment it is finished: no waiting
                # for the next history read.
                self._relay_done(body)
                continue
            if name == "message.user" and not anchored:
                sent = body.get("content") or body.get("display_text") or ""
                seq = int(body.get("chat_event_seq") or event.get("seq") or 0)
                anchored = (
                    boundary >= 0 and seq > boundary and " ".join(str(sent).split()) == prompt
                )
                if anchored:
                    sent_ms = float(stamped) if isinstance(stamped, (int, float)) else 0.0
                    for reply, text in waiting:
                        add_row(reply, text)
                    waiting.clear()
                continue
            if name != "agent.status":
                continue
            if body.get("session_id") not in (None, session):
                continue
            reply = str(body.get("message_id") or "")
            if reply and reply not in first_seen:
                first_seen[reply] = (
                    float(stamped) if isinstance(stamped, (int, float)) else time.time() * 1000
                )
            text = " ".join(str(body.get("activity_text") or "").split())
            if not text or body.get("activity_code") == "online" or self._settled.is_set():
                continue
            generic = text.startswith("is ")
            text = f"muse.ai {text}" if generic else f"muse.ai: {text}"
            if text != said:
                said = text
                self._live_status = True
                self._on_activity("step", text)
            # What it is actually doing ("Fetching release") also stays in the
            # conversation; "is working"/"is responding" would only be noise,
            # and returning to the same work after one of them is no new step.
            if generic:
                continue
            if anchored:
                add_row(reply, text)
            else:
                waiting.append((reply, text))
        # The stream ended early, so the step count takes over again.
        self._live_status = False

    def _relay(self, seq: int, message_id: str, text: str) -> bool:
        """Put one of the agent's messages in the conversation, once, whether
        the live stream or a history read gets to it first."""
        with self._relay_lock:
            if self._baseline is None or seq <= self._baseline or message_id in self._relayed:
                return False
            self._relayed.add(message_id)
        self._on_activity("assistant", text)
        return True

    def _relay_choices(self, choices: list[dict]) -> None:
        """Show each decision line once, as a "decision" activity the panel
        turns into a lead row and one row per option. A decision is shown
        again only when its pick arrives, so the list can mark it answered."""
        for choice in choices:
            widget_id = str(choice.get("id") or "")
            if not widget_id:
                continue
            selected = choice.get("selected")
            selected = selected if isinstance(selected, str) and selected else None
            if widget_id in self._choice_state and self._choice_state[widget_id] == selected:
                continue
            self._choice_state[widget_id] = selected
            self._on_activity("decision", json.dumps({**choice, "selected": selected}))

    def _relay_done(self, body: dict) -> None:
        if body.get("status") != "completed":
            return
        transcript = body.get("transcript")
        messages = transcript.get("messages") if isinstance(transcript, dict) else None
        parts = [
            str(part.get("text") or "")
            for message in (messages if isinstance(messages, list) else [])
            if isinstance(message, dict)
            for part in message.get("content") or []
            if isinstance(part, dict) and part.get("type") == "text"
        ]
        text = "\n\n".join(p.strip() for p in parts if p.strip())
        message_id = str(body.get("message_id") or "")
        choices: list[dict] = []
        for message in messages if isinstance(messages, list) else []:
            if isinstance(message, dict):
                choices.extend(message_choices(message))
        for index, choice in enumerate(choices):
            if not choice["id"]:
                choice["id"] = f"{message_id}#{index}"
        if choices:
            # The text holds only the placeholder for the choices.
            text = _WIDGET_TOKEN_RE.sub("", text).strip()
        seq = int(body.get("message_seq") or 0)
        if text and message_id and not _is_connection_notice(text):
            self._relay(seq, message_id, text)
        # The stream carries this turn's messages only, but hold the choices
        # to the same boundary as the text: nothing from before the turn.
        if self._baseline is not None and seq > self._baseline:
            self._relay_choices(choices)

    def steer(self, text: str) -> bool:
        # The message is already with the agent; a second one waits its turn.
        return False

    def cancel(self) -> None:
        self._cancelled = True
        proc = self._proc
        if proc is not None:
            end_process_group(proc)

    def _run(
        self, binary: str, args: list[str], timeout: Optional[float], track: bool = False
    ) -> tuple[Optional[int], str, str]:
        """Run muse-cli once. `track` marks the send, the one Stop ends."""
        env = subprocess_env(binary)
        env["PYTHONIOENCODING"] = "utf-8"
        try:
            proc = owned_popen(  # noqa: S603 - fixed argv, no shell
                [binary, *args],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                **own_group_kwargs(),
                **no_window_kwargs(),
            )
        except (OSError, ValueError) as exc:
            return None, "", str(exc)
        if track:
            self._proc = proc
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            end_process_group(proc)
            # A child that survives the kill cannot be reaped here, and
            # waiting on it forever would keep the turn -- and Send --
            # stuck, so the second wait is bounded too.
            try:
                out, err = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                out, err = "", ""
        finally:
            if track:
                self._proc = None
        return proc.returncode, out or "", err or ""

    def _messages(self, binary: str, session: str) -> list[tuple[int, str, str, bool, list]]:
        """The chat's finished agent messages, oldest first, as (seq, message
        id, text, direct, choices). Direct means an answer to a message, rather
        than an update the agent posted on its own (those carry a reply-to id).
        Choices are the message's decision lines (see `message_choices`)."""
        now = time.monotonic()
        if now - self._approvals_at >= APPROVAL_CHECK_SECONDS:
            self._approvals_at = now
            self._check_approvals(binary)
        code, out, _err = self._run(
            binary, ["history", "--thread", session, "--limit", "40", "--raw"], 60
        )
        payload = _json_from(out) if code == 0 else None
        events = (payload or {}).get("chat_events") or []
        found = []
        steps = []
        newest = 0
        for event in events if isinstance(events, list) else []:
            if not isinstance(event, dict):
                continue
            raw = event.get("payload")
            body: dict = raw if isinstance(raw, dict) else {}
            newest = max(newest, int(body.get("seq") or event.get("seq") or 0))
            if event.get("event_name") != "message.assistant":
                continue
            steps.append(
                (
                    int(body.get("seq") or event.get("seq") or 0),
                    int(event.get("occurred_at_ms") or 0),
                )
            )
            text = str(body.get("content") or body.get("display_text") or "").strip()
            choices = message_choices(body)
            if choices:
                # The decision is the message's payload; its text holds only
                # the placeholder the web app swaps for the choices.
                text = _WIDGET_TOKEN_RE.sub("", text).strip()
            # No status yet means the agent is still writing it.
            if not body.get("status") or _is_connection_notice(text):
                continue
            if not text and not choices:
                continue
            seq = body.get("seq") or event.get("seq") or 0
            message_id = str(body.get("message_id") or event.get("message_id") or "")
            for index, choice in enumerate(choices):
                if not choice["id"]:
                    choice["id"] = f"{message_id}#{index}"
            direct = not (body.get("reply_to_message_id") or event.get("reply_to_message_id"))
            found.append((int(seq), message_id, text, direct, choices))
        if code == 0:
            if isinstance(payload, dict) and isinstance(events, list):
                self._chat_seq = max(self._chat_seq, newest)
                if not self._connected_said:
                    self._connected_said = True
                    self._on_activity("notice", "Connected to muse.ai.")
            self._steps = steps
            if steps:
                self.last_seq = max(self.last_seq, max(seq for seq, _when in steps))
        return sorted(found)

    def _report_steps(self, baseline: int) -> None:
        """Keep the tab's status line on how far muse.ai has got, quietly."""
        newer = [when for seq, when in self._steps if seq > baseline]
        if not newer or self._live_status:
            return
        latest = time.strftime("%I:%M:%S %p", time.localtime(max(newer) / 1000)).lstrip("0")
        count = len(newer)
        said = f"muse.ai is working: {count} step{'s' if count != 1 else ''} so far, latest at {latest}"
        if said != self._step_said:
            self._step_said = said
            self._on_activity("step", said)

    def _steady(
        self, binary: str, session: str, wait: bool = True
    ) -> list[tuple[int, str, str, bool, list]]:
        """The chat's messages whose text has stopped changing (all of them
        when `wait` is false, once the agent has answered and nothing more is
        coming)."""
        current = self._messages(binary, session)
        self._current_messages = current
        ready = [m for m in current if not wait or self._last_text.get(m[1]) == m[2]]
        self._last_text = {m[1]: m[2] for m in current}
        return ready

    def _do_run(self) -> None:
        if self._cancelled:
            return
        binary = find_backend_cli(BACKEND_MUSEAI)
        if not binary:
            self._fail("muse-cli is not installed. Run: uv tool install muse-cli")
            return
        session = self._session_id or ""
        if self._prompt:
            self._on_activity("notice", "Connecting to muse.ai.")
        if not session:
            title = " ".join((self._prompt or "").split())[:_TITLE_CHARS] or "BlindPilot"
            code, out, err = self._run(binary, ["session-start", "--title", title], 120)
            started = _json_from(out) if code == 0 else None
            session = str((started or {}).get("session_id") or "")
            if not session:
                self._fail(f"muse.ai did not open a chat. {(err or out).strip()[-300:]}".strip())
                return
            self._session_id = session
            self._on_session(session)
        if self._cancelled:
            return
        if not (self._prompt or "").strip():
            self._follow(binary, session)
            return
        self._on_started()
        # Everything the agent says in this chat from here on is part of the
        # turn: its status updates while it works as well as the answer.
        baseline = max((m[0] for m in self._messages(binary, session)), default=0)
        self._baseline = baseline
        self._on_activity("notice", "Sent to muse.ai. Waiting for its reply.")
        self._start_status(binary, session)
        if self._cancelled:
            return

        def relay(skip: str = "", wait: bool = True) -> list:
            skipped: list = []
            for seq, message_id, text, _direct, choices in self._steady(binary, session, wait):
                if message_id == skip:
                    # The caller puts the answer's own text in itself; its
                    # decision lines are handed back so they land after it.
                    skipped = choices
                    continue
                if text:
                    self._relay(seq, message_id, text)
                self._relay_choices(choices)
            return skipped

        sent: dict[str, tuple[Optional[int], str, str]] = {}
        args = ["send", "--thread", session, "--wait", str(REPLY_WAIT_SECONDS), self._prompt]
        sender = threading.Thread(
            target=lambda: sent.update(
                result=self._run(binary, args, REPLY_WAIT_SECONDS + 120, track=True)
            ),
            daemon=True,
        )
        sender.start()
        while sender.is_alive():
            sender.join(STATUS_POLL_SECONDS)
            if self._cancelled:
                break
            if sender.is_alive():
                relay()
                self._report_steps(baseline)
        sender.join(10)
        code, out, err = sent.get("result", (None, "", ""))
        if self._cancelled:
            if not self._settled.is_set():
                self._settled.set()
                self._on_complete(
                    "Stopped waiting. muse.ai keeps working, and its reply will be in the muse.ai chat."
                )
            return
        result = _json_from(out) if code == 0 else None
        if not result or not result.get("sent"):
            detail = (err or out).strip()[-400:]
            self._fail(f"muse.ai did not take the message. {detail}".strip())
            return
        reply = result.get("reply")
        text = str(reply.get("text") or "").strip() if isinstance(reply, dict) else ""
        final_id = str(reply.get("message_id") or "") if isinstance(reply, dict) else ""
        # Status updates posted just before the answer, in order, then the answer.
        final_choices = relay(skip=final_id, wait=False)
        if final_choices:
            # The reply's text holds only the placeholder for its choices.
            text = _WIDGET_TOKEN_RE.sub("", text).strip()
        if not text and not final_choices:
            self._fail(
                "muse.ai has the message but did not answer within an hour. "
                "Its reply will appear in the muse.ai chat."
            )
            return
        with self._relay_lock:
            fresh = not final_id or final_id not in self._relayed
            self._relayed.add(final_id)
        if fresh and text:
            self._on_activity("assistant", text)
        # The answer's decision lines, after the answer itself: the agent is
        # waiting on the user's pick, and the turn still ends here.
        self._relay_choices(final_choices)
        # The reply is the turn's answer, and the turn ends with it. muse.ai
        # often carries on after answering (background workers, follow-up
        # updates), but the window watches the chat while it is idle and
        # follows whatever arrives after the answer, so staying open for it
        # here would only hold the finished answer out of the list and keep
        # the tab in its responding state long after the reply completed.
        self._settled.set()
        self._on_complete(text)

    def _follow(self, binary: str, session: str) -> None:
        """Sit in on a chat whose last message has no answer yet.

        A reopened conversation can still be running on muse.ai's machine.
        Nothing is sent: every update it posts from here is relayed, and the
        turn ends once it has answered.
        """
        self._on_started()
        self._on_activity("notice", "muse.ai is still working on this. Following it.")
        messages = self._messages(binary, session)
        # This read is the two-read rule's first look: prime it, so the
        # follow's first `_steady` is the agreeing second read for a message
        # that is already finished, instead of spending a whole poll cycle
        # discovering it and another agreeing on it. A message whose text
        # is still arriving differs on the next read and is held as before.
        self._last_text = {m[1]: m[2] for m in messages}
        baseline = (
            self.follow_after
            if self.follow_after is not None
            else max((m[0] for m in messages), default=0)
        )
        self._baseline = baseline
        # A decision the agent is still waiting on belongs to whoever opens
        # the chat: show the newest unanswered one even though it predates
        # the follow, and end there — the agent cannot go on until it is
        # answered, so there is nothing more to follow.
        for _seq, _message_id, _text, _direct, choices in reversed(messages):
            waiting = [choice for choice in choices if not choice.get("selected")]
            if waiting:
                self._relay_choices(waiting)
                self._settled.set()
                self._on_complete("")
                return
        self._start_status(binary, session)
        answer = self._watch(binary, session, baseline)
        if self._cancelled:
            self._settled.set()
            self._on_complete("Stopped following. muse.ai keeps working on its own machine.")
            return
        if answer is not None:
            self._settled.set()
            self._on_complete(answer)
            return
        self._fail(
            "muse.ai is still working after an hour. Reopen the chat later to read its answer."
        )

    def _watch(self, binary: str, session: str, baseline: int, answer: str = "") -> Optional[str]:
        """Relay what the agent posts until it has answered.

        Its latest direct answer is the turn's answer, and the turn ends the
        moment that answer has been relayed: steps or follow-up updates the
        agent posts afterwards are the window idle watch's to follow, and
        waiting here for the chat to go quiet first kept a finished answer
        out of the list and the tab in its responding state. A direct
        message carrying a decision is an answer too — the agent is waiting
        on the user — and ends the turn with whatever text it had, possibly
        none. Returns None if Stop was pressed or the wait ran out with no
        answer.
        """
        answered = bool(answer)
        deadline = time.monotonic() + REPLY_WAIT_SECONDS
        while time.monotonic() < deadline:
            ready = self._steady(binary, session)
            self._report_steps(baseline)
            for seq, message_id, text, direct, choices in ready:
                if seq <= baseline:
                    continue
                # The live stream may have put it in the conversation already;
                # it is still the answer.
                if text:
                    self._relay(seq, message_id, text)
                self._relay_choices(choices)
                if direct:
                    if text:
                        answer = text
                    if text or choices:
                        answered = True
            if answered:
                return answer
            # The live stream relays a message only once it is complete,
            # so a direct answer it has already put in the conversation
            # needs no second read: it is the answer now. Waiting for the
            # poll to agree kept a followed turn open for a full poll cycle
            # or two after its answer was already on screen.
            for seq, message_id, text, direct, choices in self._current_messages:
                if seq <= baseline or not direct:
                    continue
                if message_id in self._relayed and (text or choices):
                    return text
            for _ in range(int(STATUS_POLL_SECONDS * 10) or 1):
                if self._cancelled:
                    return None
                time.sleep(0.1)
        return answer if answered else None

    def _teardown(self) -> None:
        for proc in (self._proc, self._watcher):
            if proc is not None and proc.poll() is None:
                end_process_group(proc)
        self._proc = None
        self._watcher = None
