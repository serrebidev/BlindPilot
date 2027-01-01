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
last word. ``send`` returns the first thing the agent says, which may be only
what it is about to do (commentary); the turn then goes on until it answers
or the live stream says it is idle. Connection notices are left out. Alongside, ``muse-cli watch``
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

Stop ends the wait and tells muse.ai to stop working (``stop_work``). Closing
the tab only ends the wait: muse.ai finishes on its own machine, and the reply
turns up in the muse.ai chat.

SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import datetime
import json
import os
import re
import subprocess
import threading
import time
from typing import Callable, Optional, Sequence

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
from localization import tr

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
# One failed approvals check says nothing: a muse-cli hiccup (a cookie
# refresh, a dropped connection) heals by the next poll. Only this many
# failures in a row are reported, and with the failure's own detail, which
# the check used to throw away.
APPROVAL_FAILURE_LIMIT = 3
# How far the PC's clock may run ahead of muse.ai's before a fresh status looks old.
STATUS_SKEW_SECONDS = 60
# A reply whose first status is stamped this much before the sent message
# still counts as its answer: the two clocks are the server's, but not one event.
REPLY_SLACK_MS = 2000
# With no live status to go by, a chat this quiet has nothing more coming.
QUIET_SECONDS = 600
# Windows starts no process with more than 32,767 characters of arguments, so
# a longer message goes to muse-cli on standard input (see museai_cli_patch).
_MAX_ARGUMENTS = 30_000
# muse-cli sends a message as one encrypted frame of at most 65,535 bytes.
MAX_MESSAGE_BYTES = 60_000
# shortcut: a file goes up in 40 KB pieces, a frame each, so a larger one would
# take minutes; raise this once muse-cli can send bigger frames.
MAX_FILE_BYTES = 25_000_000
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


# The line muse.ai adds to a message for each file sent with it.
_UPLOAD_TOKEN_RE = re.compile(r"\s*\[(?:image|video|audio|file|document):[^\]\s]+ [^\]]+\]")


def typed_text(body: dict) -> str:
    """What the user typed, without the lines muse.ai adds for its files."""
    text = str(body.get("content") or body.get("display_text") or "")
    return _UPLOAD_TOKEN_RE.sub("", text).strip()


def user_text(body: dict) -> str:
    """One of the user's messages as shown: the words, then its files by name."""
    metadata = body.get("metadata")
    sent = metadata.get("attachments") if isinstance(metadata, dict) else None
    names = [
        str(a.get("filename") or str(a.get("path") or "").rsplit("/", 1)[-1])
        for a in (sent if isinstance(sent, list) else [])
        if isinstance(a, dict)
    ]
    if not any(names):
        # No names to give, so the lines themselves are all there is to show.
        return str(body.get("content") or body.get("display_text") or "").strip()
    return (
        f"{typed_text(body)}\n" + tr("Attached: {names}", names=", ".join(n for n in names if n))
    ).strip()


def is_commentary(body: dict) -> bool:
    """ "Let me look at that", said before the work: part of the turn, never
    its answer."""
    metadata = body.get("metadata")
    return isinstance(metadata, dict) and metadata.get("message_kind") == "commentary"


def is_finished(body: dict) -> bool:
    """A message being written has no status yet. A notice of the chat's own
    (a connected service) never gets one."""
    metadata = body.get("metadata")
    kind = metadata.get("message_kind") if isinstance(metadata, dict) else None
    return bool(body.get("status")) or kind not in (None, "message", "commentary")


def sent_file(event: dict, body: dict) -> str:
    """What to say for a file or picture the agent posted; "" for anything
    else. It comes as an event of its own, with no message text."""
    if event.get("event_name") != "delta.presentation":
        return ""
    kind = body.get("kind")
    name = str(body.get("display_text") or "").strip()
    if kind not in ("image", "file", "video", "audio") or not name:
        return ""
    return tr(
        {
            "image": "muse.ai sent an image: {name}",
            "file": "muse.ai sent a file: {name}",
            "video": "muse.ai sent a video: {name}",
            "audio": "muse.ai sent an audio: {name}",
        }[kind],
        name=name,
    )


def _seq(event: dict, body: dict) -> int:
    try:
        return int(body.get("seq") or event.get("seq") or 0)
    except (TypeError, ValueError):
        return 0


def seen_seq(events: object) -> int:
    """How far the agent's side of a chat has been read. A message still being
    written keeps its number when it is finished, so reading stops short of
    it: counted as read now, its finished text would never be shown."""
    newest, writing = 0, []
    fresh = (time.time() - QUIET_SECONDS) * 1000
    for event in events if isinstance(events, list) else []:
        if not isinstance(event, dict):
            continue
        raw = event.get("payload")
        body: dict = raw if isinstance(raw, dict) else {}
        if event.get("event_name") != "message.assistant" and not sent_file(event, body):
            continue
        seq = _seq(event, body)
        newest = max(newest, seq)
        if (
            event.get("event_name") == "message.assistant"
            and not is_finished(body)
            and (body.get("content") or body.get("display_text"))
            and (event.get("occurred_at_ms") or 0) > fresh
        ):
            writing.append(seq)
    return min([newest, *(seq - 1 for seq in writing)])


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
    """New lines from one `activity.updated` event: the task muse.ai started,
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
        rows.append(tr("muse.ai started a task: {task}", task=task))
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
            line = tr("muse.ai: failed: {command}", command=title or command)
        elif status == "SUCCESS":
            line = f"muse.ai: {title or command}"
            if before.startswith(line):
                # Already said finished, with its command named.
                continue
            if command and not before and command not in line:
                line += tr(". Ran {command}", command=command)
        else:
            line = (
                tr("muse.ai is running {command}", command=command)
                if command
                else f"muse.ai: {title}"
            )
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


def _cannot_attach(path: str) -> str:
    """Why a file cannot go to muse.ai, or "" when it can."""
    name = os.path.basename(path)
    try:
        size = os.path.getsize(path)
        if not os.path.isfile(path):
            return tr("{name} is not a file.", name=name)
        with open(path, "rb"):
            pass
    except OSError as exc:
        return tr("{name} could not be read: {error}.", name=name, error=exc.strerror or exc)
    if size > MAX_FILE_BYTES:
        return tr(
            "{name} is too large for muse.ai: the most is {limit} MB.",
            name=name,
            limit=MAX_FILE_BYTES // 1_000_000,
        )
    return ""


class MuseAiWorker(_TurnWorker):
    """Run one muse.ai turn through ``muse-cli``."""

    _backend = BACKEND_MUSEAI

    def __init__(
        self,
        *args,
        follow_after: Optional[int] = None,
        user_after: Optional[int] = None,
        on_call: Optional[Callable[[], bool]] = None,
        attachments: Optional[Sequence[str]] = None,
        reply_to: Optional[str] = None,
        **kwargs,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._attachments = list(attachments or [])
        self._reply_to = reply_to
        if self._attachments and not (self._prompt or "").strip():
            self._prompt = "Please look at what I attached."
        self.follow_after = follow_after
        self.user_after = user_after
        self._on_call = on_call or (lambda: False)
        # Following a voice call: the live stream fills the list, because the
        # chat's history holds nothing of an answer until it has been spoken.
        self._call = on_call is not None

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
        # The newest of the user's messages in the list, for the next follow.
        self.last_user = 0
        self._step_said = ""
        self._approval_seen: set[str] = set()
        self._approval_error_said = False
        # Consecutive approvals-check failures and the last one's detail:
        # a run of them is a fault worth a row, a single one is not (see
        # APPROVAL_FAILURE_LIMIT).
        self._approval_failures = 0
        self._approval_error_detail = ""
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
        # The newest message from the user, here or on another client.
        self._user_seq = -1
        self._read_error = ""
        # Whether the live stream says the agent has nothing left to do.
        self._idle = False
        self._connected_said = False
        # The agent's messages already in the conversation, from the live
        # stream or a history read, whichever came first; only ones past
        # `_baseline` (the chat as it stood before this turn) count.
        self._relayed: set[str] = set()
        # Held while showing too, so the stream and the history reads cannot
        # both add the same words.
        self._relay_lock = threading.RLock()
        self._baseline: Optional[int] = None
        # Decision widgets already shown, by id, with the pick last reported
        # for each: a decision is announced once, and once more when it is
        # answered on another client (the phone, the web) so the list can
        # mark it answered there too.
        self._choice_state: dict[str, Optional[str]] = {}
        # The user's messages as last read, by event number: (message id,
        # text). A message this window sent is put in the list by the
        # window itself, but one spoken on a call, or sent from another
        # client, exists only here, and a follow shows it from this.
        self._user_messages: dict[int, tuple[str, str]] = {}
        # Event numbers of the user's messages a follow has already shown.
        self._user_shown: set[int] = set()
        # How much of a message's text a follow has already shown while
        # the message was still being written, by message id: when the
        # message settles, only the rest of it is new.
        self._streamed: dict[str, str] = {}
        # Each spoken answer's text so far, joined from the live stream.
        self._spoken: dict[str, str] = {}
        # The agent's messages still being written as last read, as
        # (seq, message id, text): not settled messages yet, but a follow
        # shows them growing instead of waiting for them to finish.
        self._writing: list[tuple[int, str, str]] = []

    @staticmethod
    def _failure_detail(code: Optional[int], err: str, exc: ValueError) -> str:
        """Why a muse-cli call failed, in one short line.

        The exit code and stderr used to be discarded, so a failed check
        could only ever say that it failed. A call that never started says
        so; a non-zero exit speaks in stderr's first line; a call that ran
        but answered badly is described by the envelope error itself.
        """
        lines = [line.strip() for line in (err or "").splitlines() if line.strip()]
        detail = lines[0] if lines else ""
        if len(detail) > 200:
            detail = detail[:197] + "..."
        if code is None:
            return (
                tr("muse-cli could not start: {detail}", detail=detail)
                if detail
                else tr("muse-cli could not start")
            )
        if code != 0:
            if detail:
                return tr("exit {code}: {detail}", code=code, detail=detail)
            return tr("exit {code}", code=code)
        return str(exc)

    def _check_approvals(self, binary: str) -> None:
        from museai_backend import (
            museai_result,
            museai_pending,
            museai_item_text,
            museai_decision_args,
            museai_allowed_decisions,
        )

        code, out, err = self._run(binary, ["raw", "egress.approvals"], 60)
        try:
            pending = museai_pending(museai_result(_json_from(out) if code == 0 else None))
        except ValueError as exc:
            self._approval_failures += 1
            self._approval_error_detail = self._failure_detail(code, err, exc)
            if self._approval_failures >= APPROVAL_FAILURE_LIMIT and not self._approval_error_said:
                self._on_activity(
                    "tool",
                    tr(
                        "muse.ai approvals could not be checked "
                        "({approval_error_detail}). "
                        "Open Model, muse.ai, Approvals to retry.",
                        approval_error_detail=self._approval_error_detail,
                    ),
                )
                self._approval_error_said = True
            return
        self._approval_failures = 0
        self._approval_error_said = False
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
                    tr(
                        "muse.ai returned unreadable approval details. Review the request in the muse.ai app."
                    ),
                )
                continue
            if self._on_permission is None or not {"allow_once", "deny"}.issubset(allowed):
                self._on_activity(
                    "tool",
                    tr("muse.ai needs an approval. Open Model, muse.ai, Approvals to review it."),
                )
                continue
            answer = self._on_permission(
                tr("Perform an action"),
                {"Request": request},
                [],
            )
            if self._cancelled:
                return
            decision = "allow_once" if answer.get("behavior") == "allow" else "deny"
            args = museai_decision_args(approval_id, decision, str(answer.get("message") or ""))
            code, out, err = self._run(binary, args, 60)
            try:
                museai_result(_json_from(out) if code == 0 else None)
            except ValueError as exc:
                self._on_activity(
                    "tool",
                    tr(
                        "The muse.ai approval decision could not be sent "
                        "({failure_detail}). "
                        "Open Model, muse.ai, Approvals to retry.",
                        failure_detail=self._failure_detail(code, err, exc),
                    ),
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
        # A notice is spoken once, for this turn's work only. A sent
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
        announced = ""

        def ours(reply: str) -> bool:
            if not prompt:
                return True
            return sent_ms is not None and (
                not reply or first_seen.get(reply, sent_ms) >= sent_ms - REPLY_SLACK_MS
            )

        def announce(reply: str, text: str) -> None:
            # Backend activity lines (what muse.ai says it is doing, the
            # commands it runs) are BlindPilot speaking for the work, not
            # conversation: like the connection and progress lines they are
            # notices, spoken and never rows in the list.
            nonlocal announced
            if text != announced and ours(reply):
                announced = text
                self._on_activity("notice", text)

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
            if name == "agent.status" and body.get("session_id") in (None, session):
                self._idle = body.get("activity_code") == "online"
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
                        announce("", text)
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
            if self._call and body.get("session_id") in (None, session):
                if name == "delta.text_append":
                    self._relay_spoken(body)
                    continue
                if name == "message.user":
                    self._show_user(
                        int(body.get("seq") or 0),
                        user_text(body),
                    )
                    continue
            if name == "message.user" and not anchored:
                sent = typed_text(body)
                seq = int(body.get("chat_event_seq") or event.get("seq") or 0)
                anchored = boundary >= 0 and seq > boundary and " ".join(sent.split()) == prompt
                if anchored:
                    self.last_user = seq
                    sent_ms = float(stamped) if isinstance(stamped, (int, float)) else 0.0
                    for reply, text in waiting:
                        announce(reply, text)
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
            if generic:
                text = {
                    "is working": tr("muse.ai is working"),
                    "is responding": tr("muse.ai is responding"),
                }.get(text, f"muse.ai {text}")
            else:
                text = f"muse.ai: {text}"
            if text != said:
                said = text
                self._live_status = True
                self._on_activity("step", text)
            # What it is actually doing ("Fetching release") is also spoken,
            # as a notice; "is working"/"is responding" would only be noise,
            # and returning to the same work after one of them is no new step.
            if generic:
                continue
            if anchored:
                announce(reply, text)
            else:
                waiting.append((reply, text))
        # The stream ended early, so the step count takes over again.
        self._live_status = self._idle = False

    def _relay(self, seq: int, message_id: str, text: str) -> bool:
        """Put one of the agent's messages in the conversation, once, whether
        the live stream or a history read gets to it first. A follow may
        already have shown the message's first pieces while it was still
        being written; then only the rest of it is new, and only the rest
        is added, so the list ends up holding the message exactly once."""
        with self._relay_lock:
            if self._baseline is None or seq <= self._baseline or message_id in self._relayed:
                return False
            self._relayed.add(message_id)
            self.last_seq = max(self.last_seq, seq)
            shown = self._streamed.pop(message_id, "").rstrip()
            if text.startswith(shown):
                text = text[len(shown) :]
            elif shown.startswith(text):
                # Cut short by the user speaking: all of it is there already.
                text = ""
            if text.strip():
                self._on_activity("assistant", text)
        return True

    def _show_user(self, seq: int, text: str) -> None:
        """Show one of the user's messages, once, whichever read has it first."""
        with self._relay_lock:
            after = self._baseline if self.user_after is None else self.user_after
            if not text or after is None or seq <= after or seq in self._user_shown:
                return
            if self._settled.is_set():
                return
            self._user_shown.add(seq)
            self._user_seq = max(self._user_seq, seq)
            self.last_user = max(self.last_user, seq)
            self._on_activity("you", text)

    def _relay_spoken(self, body: dict) -> None:
        """Show the words of an answer as they are spoken on a call."""
        message_id = str(body.get("message_id") or "")
        with self._relay_lock:
            if self._settled.is_set():
                return
            text = (self._spoken.get(message_id, "") + str(body.get("text") or "")).lstrip()
            self._spoken[message_id] = text
            self._show_growing(int(body.get("message_seq") or 0), message_id, text)

    def _show_growing(self, seq: int, message_id: str, text: str) -> bool:
        """Show the new part of a message that is still being written.

        A spoken answer reaches the chat a piece at a time, over as long
        as the speaking takes, and waiting for the finished message left
        the list empty for all of it. So a follow shows what has arrived
        since the last read, as streamed activity, the way a typed turn's
        answer streams in; `_relay` adds only the remainder once the
        message settles. Returns True when something was shown. A message
        rewritten rather than extended cannot be added to, so its pieces
        stop here and the settled message is shown whole instead.
        """
        with self._relay_lock:
            if (
                not message_id
                or self._baseline is None
                or seq <= self._baseline
                or message_id in self._relayed
            ):
                return False
            shown = self._streamed.get(message_id, "")
            if not text.startswith(shown) or not text[len(shown) :].strip():
                return False
            self._streamed[message_id] = text
            self._on_activity("assistant", text[len(shown) :])
        return True

    def _relay_message(self, message: tuple[int, str, str, bool, list]) -> None:
        """One message as read from the history: its text, then its choices.
        Of the messages from before this turn only the picks are news, for the
        decisions already in the list."""
        seq, message_id, text, _answers, choices = message
        if seq < self._user_seq:
            # Answered in the user's own words, here or on another client:
            # muse.ai never marks such a question answered.
            choices = [c if c.get("selected") else {**c, "replaced": True} for c in choices]
        if self._baseline is None or seq <= self._baseline:
            settled = [c for c in choices if c.get("selected") or c.get("replaced")]
            self._relay_choices([{**c, "earlier": True} for c in settled])
            return
        if text:
            self._relay(seq, message_id, text)
        self._relayed.add(message_id)
        self._relay_choices(choices)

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
            state = selected or ("" if choice.get("replaced") else None)
            if widget_id in self._choice_state and self._choice_state[widget_id] == state:
                continue
            self._choice_state[widget_id] = state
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

    def stop_work(self) -> bool:
        """End the turn and the work itself, as Stop does in the web client.
        False when muse.ai could not be told, so it may still be working."""
        self.cancel()
        session, binary = self._session_id, find_backend_cli(BACKEND_MUSEAI)
        if not session or not binary or self._on_call():
            return True
        import museai_backend

        # The web client names the chat only when it is a side chat.
        main = session == museai_backend.museai_main_session_id()
        body = json.dumps({} if main else {"session_id": session})
        code, _out, _err = self._run(binary, ["raw", "chat.cancel", "--body", body], 30)
        return code == 0

    def _run(
        self,
        binary: str,
        args: list[str],
        timeout: Optional[float],
        track: bool = False,
        text: Optional[str] = None,
        with_message: str = "",
        _allow_refresh: bool = True,
    ) -> tuple[Optional[int], str, str]:
        """Run muse-cli once. `track` marks the send, the one Stop ends.
        `text` is a message too long to be an argument, and `with_message` is
        what goes with it, for the hook in museai_cli_patch."""
        env = subprocess_env(binary)
        env["PYTHONIOENCODING"] = "utf-8"
        if text is not None:
            env["BLINDPILOT_MUSEAI_STDIN"] = "1"
        if with_message:
            env["BLINDPILOT_MUSEAI_EXTRA"] = with_message
        try:
            proc = owned_popen(  # noqa: S603 - fixed argv, no shell
                [binary, *args],
                stdin=subprocess.DEVNULL if text is None else subprocess.PIPE,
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
            out, err = proc.communicate(input=text, timeout=timeout)
        except subprocess.TimeoutExpired:
            end_process_group(proc)
            # A child that survives the kill cannot be reaped here, and
            # waiting on it forever would keep the turn -- and Send --
            # stuck, so the second wait is bounded too.
            try:
                out, err = proc.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                out, err = "", ""
        finally:
            if track:
                self._proc = None
        code, out_s, err_s = proc.returncode, out or "", err or ""
        # A send may have delivered its message before the sign-in ran out, so
        # `_send` decides whether that one is run again.
        if _allow_refresh and not track and self._refreshed(binary, code, err_s or out_s):
            return self._run(binary, args, timeout, text=text, _allow_refresh=False)
        return code, out_s, err_s

    def _refreshed(self, binary: str, code: Optional[int], output: str) -> bool:
        """Whether a call failed on the sign-in, and the sign-in works again."""
        import museai_backend

        if self._cancelled or not museai_backend.is_museai_auth_error(code, output):
            return False
        refreshed, message = museai_backend.maybe_refresh_museai_cookies(binary=binary)
        if refreshed and message:
            self._on_activity("tool", message)
        return refreshed

    def _send(
        self, binary: str, session: str, args: list[str], boundary: int, **extra
    ) -> tuple[Optional[int], str, str]:
        """Send the message, and once more if the sign-in had run out, but only
        when the chat shows that the first try never arrived."""
        result = self._run(binary, args, REPLY_WAIT_SECONDS + 120, track=True, **extra)
        code, out, err = result
        if (_json_from(out) or {}).get("sent") or not self._refreshed(binary, code, err or out):
            return result
        code, out, _err = self._run(
            binary, ["history", "--thread", session, "--limit", "40", "--raw"], 60
        )
        events = (_json_from(out) or {}).get("chat_events") if code == 0 else None
        if self._cancelled or not isinstance(events, list):
            return result
        for event in events:
            if isinstance(event, dict) and event.get("event_name") == "message.user":
                body = event.get("payload")
                if _seq(event, body if isinstance(body, dict) else {}) > boundary:
                    return result
        return self._run(binary, args, REPLY_WAIT_SECONDS + 120, track=True, **extra)

    def _messages(self, binary: str, session: str) -> list[tuple[int, str, str, bool, list]]:
        """The chat's finished agent messages, oldest first, as (seq, message
        id, text, answers, choices). Everything the agent says answers, quoting
        an earlier message or not, except its commentary before the work and
        the files it sends. Choices are the message's decision lines (see
        `message_choices`)."""
        now = time.monotonic()
        if now - self._approvals_at >= APPROVAL_CHECK_SECONDS:
            self._approvals_at = now
            self._check_approvals(binary)
        code, out, err = self._run(
            binary, ["history", "--thread", session, "--limit", "40", "--raw"], 60
        )
        payload = _json_from(out) if code == 0 else None
        events = (payload or {}).get("chat_events") or []
        found: list[tuple[int, str, str, bool, list]] = []
        steps = []
        writing: list[tuple[int, str, str]] = []
        newest = 0
        for event in events if isinstance(events, list) else []:
            if not isinstance(event, dict):
                continue
            raw = event.get("payload")
            body: dict = raw if isinstance(raw, dict) else {}
            seq = _seq(event, body)
            newest = max(newest, seq)
            message_id = str(body.get("message_id") or event.get("message_id") or "")
            if event.get("event_name") == "message.user":
                self._user_seq = max(self._user_seq, seq)
                shown = user_text(body)
                if shown:
                    self._user_messages[seq] = (message_id, shown)
                    if typed_text(body).split() == (self._prompt or "").split():
                        self.last_user = max(self.last_user, seq)
            posted = sent_file(event, body)
            if posted:
                found.append((seq, message_id, posted, False, []))
            if event.get("event_name") != "message.assistant":
                continue
            steps.append((seq, int(event.get("occurred_at_ms") or 0)))
            text = str(body.get("content") or body.get("display_text") or "").strip()
            choices = message_choices(body)
            if choices:
                # The decision is the message's payload; its text holds only
                # the placeholder the web app swaps for the choices.
                text = _WIDGET_TOKEN_RE.sub("", text).strip()
            if not is_finished(body):
                # Still being written: not a settled message, and the
                # settled reads below never carry it, but a follow shows
                # it growing, so its text is kept for that.
                if text and not _is_connection_notice(text):
                    writing.append((seq, message_id, text))
                continue
            if _is_connection_notice(text):
                continue
            if not text and not choices:
                continue
            for index, choice in enumerate(choices):
                if not choice["id"]:
                    choice["id"] = f"{message_id}#{index}"
            found.append((seq, message_id, text, not is_commentary(body), choices))
        if payload is None:
            self._read_error = (err or out).strip()[-300:]
        if code == 0:
            if isinstance(payload, dict) and isinstance(events, list):
                self._chat_seq = max(self._chat_seq, newest)
                if not self._connected_said:
                    self._connected_said = True
                    self._on_activity("notice", tr("Connected to muse.ai."))
            self._steps = steps
            self._writing = writing
            self.last_seq = max(self.last_seq, seen_seq(events))
        return sorted(found)

    def _report_steps(self, baseline: int) -> None:
        """Keep the tab's status line on how far muse.ai has got, quietly."""
        newer = [when for seq, when in self._steps if seq > baseline]
        if not newer or self._live_status:
            return
        latest = time.strftime("%I:%M:%S %p", time.localtime(max(newer) / 1000)).lstrip("0")
        count = len(newer)
        if count == 1:
            said = tr("muse.ai is working: 1 step so far, latest at {latest}", latest=latest)
        else:
            said = tr(
                "muse.ai is working: {count} steps so far, latest at {latest}",
                count=count,
                latest=latest,
            )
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

    def _finish(self, text: str) -> None:
        """End the turn. What was read but not yet shown is left for the
        window's idle watch, so it must not count as seen."""
        for seq, message_id, *_rest in self._current_messages:
            if self._baseline is not None and seq > self._baseline:
                if message_id not in self._relayed:
                    self.last_seq = min(self.last_seq, seq - 1)
        with self._relay_lock:
            self._settled.set()
        self._on_complete(text)

    def _do_run(self) -> None:
        if self._cancelled:
            return
        binary = find_backend_cli(BACKEND_MUSEAI)
        if not binary:
            self._fail(tr("muse-cli is not installed. Run: uv tool install muse-cli"))
            return
        size = len(json.dumps(self._prompt or ""))
        if size > MAX_MESSAGE_BYTES:
            self._fail(
                tr(
                    "This message is too long for muse.ai: about {size} KB, and the most "
                    "it takes at once is {limit} KB. It was not sent. Send it in parts.",
                    size=size // 1000,
                    limit=MAX_MESSAGE_BYTES // 1000,
                )
            )
            return
        for path in self._attachments:
            problem = _cannot_attach(path)
            if problem:
                self._fail(tr("{problem} The message was not sent.", problem=problem))
                return
        session = self._session_id or ""
        if self._prompt:
            self._on_activity("notice", tr("Connecting to muse.ai."))
        if not session:
            title = " ".join((self._prompt or "").split())[:_TITLE_CHARS] or "BlindPilot"
            code, out, err = self._run(binary, ["session-start", f"--title={title}"], 120)
            started = _json_from(out) if code == 0 else None
            session = str((started or {}).get("session_id") or "")
            if not session:
                self._fail(
                    tr(
                        "muse.ai did not open a chat. {value}", value=(err or out).strip()[-300:]
                    ).strip()
                )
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
        before = self._messages(binary, session)
        if self._chat_seq < 0:
            before = self._messages(binary, session)
        if self._cancelled:
            return
        if self._chat_seq < 0:
            # Without it, everything already in the chat would come in as new.
            self._fail(
                tr(
                    "muse.ai's chat could not be read, so the message was not sent. {read_error}",
                    read_error=self._read_error,
                ).strip()
            )
            return
        baseline = max((m[0] for m in before), default=0)
        boundary = self._chat_seq
        self.last_user = self._user_seq
        self._baseline = baseline
        if self._attachments:
            count = len(self._attachments)
            self._on_activity(
                "notice",
                tr("Sending 1 file to muse.ai.")
                if count == 1
                else tr("Sending {count} files to muse.ai.", count=count),
            )
        else:
            self._on_activity("notice", tr("Sent to muse.ai. Waiting for its reply."))
        self._start_status(binary, session)
        if self._cancelled:
            return

        def follow_on() -> None:
            """The message is with the agent, but what came back is not its answer."""
            self._watch_to_end(binary, session, max(baseline, self._user_seq))

        sent: dict[str, tuple[Optional[int], str, str]] = {}
        # After "--", a message that starts with a dash is not taken for an option.
        args = ["send", "--thread", session, "--wait", str(REPLY_WAIT_SECONDS), "--"]
        extra: dict = {}
        if len(subprocess.list2cmdline([binary, *args, self._prompt])) > _MAX_ARGUMENTS:
            extra["text"] = self._prompt
            args.append("(on standard input)")
        else:
            args.append(self._prompt)
        with_message: dict = {}
        if self._attachments:
            with_message["files"] = self._attachments
        if self._reply_to:
            with_message["in_reply_to"] = self._reply_to
        if with_message:
            extra["with_message"] = json.dumps(with_message)
        sender = threading.Thread(
            target=lambda: sent.update(result=self._send(binary, session, args, boundary, **extra)),
            daemon=True,
        )
        sender.start()
        while sender.is_alive():
            sender.join(STATUS_POLL_SECONDS)
            if self._cancelled:
                break
            if sender.is_alive():
                for message in self._steady(binary, session):
                    self._relay_message(message)
                self._report_steps(baseline)
                if self._user_seq > boundary and any(
                    m[3] and m[0] > self._user_seq and m[1] in self._relayed
                    for m in self._current_messages
                ):
                    # Already answered: muse-cli lost its connection, which it
                    # would go on asking about for the rest of the hour.
                    proc = self._proc
                    if proc is not None:
                        end_process_group(proc)
                    sender.join(10)
                    follow_on()
                    return
        sender.join(10)
        code, out, err = sent.get("result", (None, "", ""))
        if self._cancelled:
            if not self._settled.is_set():
                self._settled.set()
                self._on_complete(tr("Stopped."))
            return
        result = _json_from(out) if code == 0 else None
        if not result or not result.get("sent"):
            self._steady(binary, session)
            if self._user_seq > boundary:
                # It arrived all the same. Reported as not taken, it would be
                # sent twice.
                follow_on()
                return
            detail = (err or out).strip()[-400:]
            self._fail(tr("muse.ai did not take the message. {detail}", detail=detail).strip())
            return
        reply = result.get("reply")
        text = str(reply.get("text") or "").strip() if isinstance(reply, dict) else ""
        final_id = str(reply.get("message_id") or "") if isinstance(reply, dict) else ""
        if isinstance(reply, dict):
            self.last_seq = max(self.last_seq, _seq(reply, {}))
        current = self._steady(binary, session, wait=False)
        answered = [m for m in current if final_id and m[1] == final_id]
        if answered and not answered[0][3]:
            follow_on()
            return
        # Everything posted up to now, in the order it was said: more may have
        # come after the reply by the time the chat is read.
        for message in current:
            self._relay_message(message)
        if answered:
            said = [m[2] for m in current if m[3] and m[0] >= answered[0][0] and m[2]][-1:]
            self._finish(said[0] if said else "")
            return
        if not text:
            self._fail(
                tr(
                    "muse.ai has the message but did not answer within an hour. "
                    "Its reply will appear in the muse.ai chat."
                )
            )
            return
        with self._relay_lock:
            fresh = not final_id or final_id not in self._relayed
            self._relayed.add(final_id)
        if fresh:
            self._on_activity("assistant", strip_widget_tokens(text).strip())
        # The reply is the turn's answer, and the turn ends with it. muse.ai
        # often carries on after answering (background workers, follow-up
        # updates), but the window watches the chat while it is idle and
        # follows whatever arrives after the answer, so staying open for it
        # here would only hold the finished answer out of the list and keep
        # the tab in its responding state long after the reply completed.
        self._finish(text)

    def _follow(self, binary: str, session: str) -> None:
        """Sit in on a chat whose last message has no answer yet.

        A reopened conversation can still be running on muse.ai's machine.
        Nothing is sent: every update it posts from here is relayed, and the
        turn ends once it has answered.
        """
        self._on_started()
        messages = self._messages(binary, session)
        if self._chat_seq < 0 and self.follow_after is None:
            self._fail(
                tr(
                    "muse.ai's chat could not be read. {read_error}", read_error=self._read_error
                ).strip()
            )
            return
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
        self.last_user = self.user_after or 0
        # A decision the agent is still waiting on belongs to whoever opens
        # the chat: show the newest unanswered one even though it predates
        # the follow, and end there — the agent cannot go on until it is
        # answered, so there is nothing more to follow. One the user has
        # written past is not waiting any more, and with anything new in the
        # chat it is the new messages that are wanted.
        if not self._call and not any(m[0] > baseline for m in messages):
            for seq, _message_id, _text, _answers, choices in reversed(messages):
                waiting = [choice for choice in choices if not choice.get("selected")]
                if waiting and seq > self._user_seq:
                    self._relay_choices(waiting)
                    self._finish("")
                    return
        if self._call:
            # What was said before the stream is joined comes first.
            self._relay_chat_order(baseline, messages, True)
        self._start_status(binary, session)
        # With the user's last message answered already, whatever comes next
        # is all there is to wait for.
        owed = not any(m[3] and self._user_seq < m[0] <= baseline for m in messages)
        self._watch_to_end(binary, session, baseline, owed, sit_in=True)

    def _watch_to_end(
        self, binary: str, session: str, baseline: int, owed: bool = True, sit_in: bool = False
    ) -> None:
        answer = self._watch(binary, session, baseline, owed, sit_in)
        if self._cancelled:
            self._settled.set()
            self._on_complete(tr("Stopped."))
            return
        if answer is not None:
            self._finish(answer)
            return
        self._fail(
            tr("muse.ai is still working after an hour. Reopen the chat later to read its answer.")
        )

    def _relay_chat_order(self, baseline: int, ready: list, owed: bool) -> tuple[str, bool]:
        """Show one read of a chat being sat in on, in the order it happened.

        Sitting in is the one run where both sides of the conversation are
        news: the user's messages were never sent by this window, so
        nothing else puts them in the list, and the agent's are still
        being written as they are spoken. Everything new in this read -
        the user's messages, the settled answers, and the new pieces of
        answers still growing - is shown in event order, so the list
        reads as the conversation happened, first message included.
        Returns the latest answer's text and whether an answer has come.
        """
        answer = ""
        answered = False
        ready_ids = {m[1] for m in ready}
        items: list[tuple[int, str, tuple]] = [(m[0], "agent", m) for m in ready]
        for seq, (message_id, text) in self._user_messages.items():
            items.append((seq, "user", (seq, message_id, text)))
        for m in self._current_messages:
            if m[1] not in ready_ids:
                items.append((m[0], "growing", (m[0], m[1], m[2])))
        items += [(seq, "growing", (seq, mid, text)) for seq, mid, text in self._writing]
        answered_at: Optional[int] = None
        for _seq, kind, item in sorted(items, key=lambda entry: entry[0]):
            if kind == "user":
                self._show_user(item[0], item[2])
            elif kind == "growing":
                # A message past the answer this follow was waiting for is
                # the start of a later turn, not this one growing: showing
                # its pieces here would put words in the list that the
                # follow then ends without finishing.
                if answered_at is None or item[0] < answered_at:
                    self._show_growing(item[0], item[1], item[2])
            else:
                self._relay_message(item)
                if item[0] > baseline:
                    answer = item[2] or answer
                    answered = answered or item[3] or not owed
                    if answered and answered_at is None:
                        answered_at = item[0]
        return answer, answered

    def _watch(
        self, binary: str, session: str, baseline: int, owed: bool = True, sit_in: bool = False
    ) -> Optional[str]:
        """Relay what the agent posts until it has answered.

        Its latest answer past `baseline` is the turn's answer, and the turn
        ends the moment that answer has been relayed: steps or follow-up
        updates the agent posts afterwards are the window idle watch's to
        follow, and waiting here for the chat to go quiet first kept a
        finished answer out of the list and the tab in its responding state.
        A message carrying a decision is an answer too — the agent is waiting
        on the user — and ends the turn with whatever text it had, possibly
        none. When no answer is `owed`, any message ends it. It also ends when
        the agent has nothing left to do, with the last thing it said.
        Returns None if Stop was pressed or the wait ran out with no answer.

        A voice call is one long follow: nothing ends it while the call is on.
        """
        answer = ""
        answered = called = False
        idle_reads = 0
        newest, moved = self._chat_seq, time.monotonic()
        deadline = time.monotonic() + REPLY_WAIT_SECONDS
        while time.monotonic() < deadline:
            calling = self._on_call()
            if calling:
                called = True
                deadline = time.monotonic() + REPLY_WAIT_SECONDS
            idle_reads = idle_reads + 1 if self._idle else 0
            ready = self._steady(binary, session)
            self._report_steps(baseline)
            if sit_in:
                latest, came = self._relay_chat_order(baseline, ready, owed)
                answer = latest or answer
                answered = answered or came
            else:
                for message in ready:
                    # The live stream may have put it in the conversation already;
                    # it is still the answer.
                    self._relay_message(message)
                    seq, _message_id, text, answers, _choices = message
                    if seq > baseline:
                        answer = text or answer
                        answered = answered or answers or not owed
            if calling:
                if self._pause():
                    return None
                continue
            if called:
                # Hung up. An answer cut off halfway is finished first, or the
                # next follow would show it all over again.
                spoken = max((m[0] for m in self._current_messages), default=baseline)
                if not self._streamed and (answered or self._user_seq <= spoken):
                    return answer
            elif answered:
                return answer
            if self._chat_seq != newest:
                newest, moved = self._chat_seq, time.monotonic()
            # Three reads, so that a last message has been read twice.
            if idle_reads >= 3 or (
                not self._live_status and time.monotonic() - moved > QUIET_SECONDS
            ):
                return answer
            # The live stream relays a message only once it is complete,
            # so an answer it has already put in the conversation
            # needs no second read: it is the answer now. Waiting for the
            # poll to agree kept a followed turn open for a full poll cycle
            # or two after its answer was already on screen.
            for seq, message_id, text, answers, choices in self._current_messages:
                if called or seq <= baseline or not (answers or not owed):
                    continue
                if message_id in self._relayed and (text or choices):
                    return text
            if self._pause():
                return None
        return None

    def _pause(self) -> bool:
        """Wait for the next history read; True if Stop was pressed."""
        for _ in range(int(STATUS_POLL_SECONDS * 10) or 1):
            if self._cancelled:
                return True
            time.sleep(0.1)
        return False

    def _teardown(self) -> None:
        for proc in (self._proc, self._watcher):
            if proc is not None and proc.poll() is None:
                end_process_group(proc)
        self._proc = None
        self._watcher = None
