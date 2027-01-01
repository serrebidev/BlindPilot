"""Past conversations: find them on disk, title them, and read them back.

Every backend BlindPilot drives already keeps its own transcript of each
conversation, and every one of them can be resumed by id — Claude Code with
``--resume``, Codex with the app-server's ``thread/resume``, FreeBuff with
``--continue``, opencode by asking its server for the session again, Hermes with
its gateway's ``session.resume``. What was missing was a way to *find* one
again, which is what this module provides: one list of past conversations across
every backend, each titled by its first message, plus a reader that turns any of
them back into prompt-and-response turns the GUI can put in its rows.

Where each backend keeps its history:

* Claude Code — ``~/.claude/projects/<slug>/<session-id>.jsonl``, one JSON
  record per line, where ``<slug>`` is the working directory with every
  non-alphanumeric character replaced by a dash.
* Codex — ``~/.codex/sessions/<year>/<month>/<day>/rollout-<stamp>-<id>.jsonl``,
  one JSON record per line, the first of which carries the session id and the
  working directory.
* FreeBuff — ``~/.config/manicode/projects/<project>/chats/<chat-id>/``, a
  directory per conversation holding ``chat-messages.json`` and a
  ``chat-meta.json`` that already stores the first prompt.
* opencode — ``~/.local/share/opencode/opencode.db``, one SQLite database for
  every conversation, with a row per session, message, and message part.
* Hermes — ``~/.hermes/state.db``, one SQLite database holding every session it
  has ever run, opened read-only. It is the odd one out even among these: there
  is no file per conversation, and Hermes titles its own, so nothing has to be
  scanned to build the list.
* Muse — ``session-index.db`` under its data directory
  (``~/.local/share/muse``), one row per conversation, plus a ``session.jsonl``
  event log per session under ``sessions/``. Windows uses the same layout
  under the user's profile.

Listing is deliberately cheap: it reads only as far into a transcript as it
takes to find the first real user message, because the newest conversations
have to appear the moment the dialog opens. Reading a conversation back
(:func:`load_turns`) parses the whole file, and only happens for the one the
user actually chose.

Deliberately GUI-agnostic and free of any wx dependency, like
``markdown_rows``, so it can be unit-tested on its own (see
``tests/test_session_history.py``).

Copyright (c) 2026 doubletaponair and BlindPilot contributors.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Callable, Iterator, List, Optional, Sequence

from agent_backends import (
    BACKEND_ANTIGRAVITY,
    BACKEND_CLAUDE,
    BACKEND_CODEX,
    BACKEND_COMMANDCODE,
    BACKEND_COPILOT,
    BACKEND_FREEBUFF,
    BACKEND_HERMES,
    BACKEND_IDS,
    BACKEND_MUSE,
    BACKEND_MUSEAI,
    BACKEND_OPENCODE,
    _freebuff_log_tail,
    _freebuff_whole_answer,
    normalize_backend,
)
from markdown_rows import strip_noise
from task_list import CLAUDE_TASK_TOOLS, TaskList
from localization import tr

# How long a title may be before it is cut. Long enough to tell two similar
# conversations apart when they are read out, short enough that arrowing
# through the list is not a chore.
TITLE_LIMIT = 90

# A conversation's first message is normally in the first few records. This
# caps how far the listing scan reads before giving up on a file, so one
# enormous transcript cannot stall the dialog.
_MAX_HEAD_LINES = 400

# Bound file-based transcript reads so a huge file cannot freeze the GUI.
# Codex rollouts can legitimately exceed this; its database reader does not
# read the rollout and applies this guard only when falling back to that file.
# Claude Code transcripts exceed it too, and are read in full: see load_turns.
_MAX_TRANSCRIPT_BYTES = 64 * 1024 * 1024

# The same guard for a backend that keeps every conversation in one store: how
# many message parts of one conversation are read back before stopping. A
# shared database's size says nothing about the size of any one conversation
# in it, so it is counted in rows rather than in bytes.
_MAX_TRANSCRIPT_PARTS = 20_000

# How many rows past the cap are inspected for visible text. A row left behind
# by the cap only makes a transcript partial if it held words someone would
# have heard, so the rows just past it are read; beyond this many, whether the
# rest hold words is unknown, and reporting partial is safer than risking a
# silent drop.
_PARTIAL_PROBE = 1_000

# How many conversations one backend contributes to the picker. Comfortably
# more than :func:`list_history` returns, so the cap that decides what is shown
# stays that one rather than this.
_MAX_HISTORY_ENTRIES = 1_000


@dataclass(frozen=True)
class HistoryEntry:
    """One past conversation, as far as the picker needs to know about it.

    ``session_id`` is what the backend is asked to resume. ``path`` is the
    transcript :func:`load_turns` reads back. ``cwd`` is the directory the
    conversation ran in where the backend records it — FreeBuff does not, so
    ``folder`` (which is always populated) is what the picker displays.
    """

    backend: str
    session_id: str
    title: str
    path: str
    modified: float
    cwd: str = ""
    folder: str = ""

    @property
    def resumable(self) -> bool:
        return not (self.backend == BACKEND_FREEBUFF and self.path.endswith(_FREEBUFF_DESKTOP_DB))


@dataclass
class HistoryTurn:
    """One exchange: what was asked, and the answer text it produced."""

    prompt: str = ""
    response: str = ""
    sequence: Optional[int] = None
    asked: int = 0  # muse.ai: the user's newest message in the chat
    message_id: str = ""
    turn_id: str = ""
    attachments: tuple[str, ...] = ()
    response_number: int = 0
    # The user message's own id (Claude), where Put Files Back rewinds to.
    prompt_id: str = ""
    # muse.ai: the choice still waiting for an answer, which ends `response`.
    decision: Optional[dict] = None


# Every CLI stuffs context of its own into the user side of the transcript —
# environment blocks, skills manifests, system reminders, plugin listings,
# slash-command wrappers — all of it wrapped in an XML-ish element. Removing
# whole elements leaves exactly what the person typed, which is what a title
# has to be and what a replayed conversation should show.
# One opening or closing tag. Elements are matched with a stack in a single
# pass over these (see `_without_injected_blocks`); a backreference pattern
# rescanned to the end of the text for every tag that was never closed.
_TAG = re.compile(r"<(/?)([A-Za-z][\w.:-]*)>")

# Injected preamble that is not wrapped in an element of its own. Codex writes
# this heading above the instructions it loaded from AGENTS.md.
_INJECTED_MARKERS = (re.compile(r"^#\s*AGENTS\.md instructions.*$", re.IGNORECASE | re.MULTILINE),)


def _home() -> Path:
    """The home directory the history stores hang off.

    A function rather than a constant so tests can point the whole module at a
    temporary directory.
    """
    return Path.home()


def _flat(text: str) -> str:
    return " ".join((text or "").split())


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def make_title(text: str, limit: int = TITLE_LIMIT) -> str:
    """Turn a first message into the one line that names the conversation.

    Flattened to a single line and stripped of emoji, because this is read
    aloud: a title is only useful if it is the words the person typed.
    """
    flat = _flat(strip_noise(text or ""))
    if len(flat) <= limit:
        return flat
    return flat[: limit - 1].rstrip() + "…"


def clean_user_text(text: str) -> str:
    """What the person actually typed, with the CLI's own additions removed.

    Returns "" for a message that was entirely injected — a plugin listing, an
    environment block, the wrapper around a slash command — which is how such
    records are recognised and skipped.
    """
    remainder = (text or "").strip()
    if not remainder:
        return ""
    remainder = _without_injected_blocks(remainder)
    for marker in _INJECTED_MARKERS:
        remainder = marker.sub(" ", remainder)
    return remainder.strip()


def _without_injected_blocks(text: str) -> str:
    """``text`` with every ``<name>...</name>`` element replaced by a space.

    One pass with a stack of open tags: a closing tag removes everything back
    to its nearest matching opener, nested elements included, and an opener
    that is never closed is left as the words it is ("what does <div> mean").
    Linear in the number of tags, so a pasted file full of generics or an
    HTML fragment costs milliseconds rather than seconds.
    """
    open_tags: List[tuple] = []  # (name, start offset), innermost last
    open_counts: dict = {}
    spans: List[tuple] = []  # (start, end) of elements to remove, in order
    for match in _TAG.finditer(text):
        closing, name = match.group(1), match.group(2)
        if not closing:
            open_tags.append((name, match.start()))
            open_counts[name] = open_counts.get(name, 0) + 1
            continue
        if not open_counts.get(name):
            continue
        depth = len(open_tags) - 1
        while open_tags[depth][0] != name:
            depth -= 1
        start = open_tags[depth][1]
        for popped, _offset in open_tags[depth:]:
            open_counts[popped] -= 1
        del open_tags[depth:]
        # An element that started inside this one is covered by it.
        while spans and spans[-1][0] >= start:
            spans.pop()
        spans.append((start, match.end()))
    if not spans:
        return text
    pieces: List[str] = []
    last = 0
    for start, end in spans:
        pieces.append(text[last:start])
        pieces.append(" ")
        last = end
    pieces.append(text[last:])
    return "".join(pieces)


def _content_text(content: object, kinds: Sequence[str]) -> str:
    """Pull the plain text out of one message's content.

    Content is either a bare string or a list of typed blocks; only the block
    types named in ``kinds`` contribute, so reasoning, tool calls and tool
    results stay out of the transcript the user reads back.
    """
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ""
    parts: List[str] = []
    for block in content:
        if not isinstance(block, dict) or block.get("type") not in kinds:
            continue
        piece = str(block.get("text") or "").strip()
        if piece.startswith("<system-reminder>") and piece.endswith("</system-reminder>"):
            # Told to the agent beside the message, by it or by BlindPilot.
            continue
        if piece:
            parts.append(piece)
    return "\n\n".join(parts)


def _iter_jsonl(path: Path, limit: Optional[int] = None) -> Iterator[dict]:
    """Yield the JSON objects in a JSONL transcript, skipping unreadable lines.

    A transcript being written to right now can end in a half-flushed line, and
    a crashed run can leave one in the middle, so a bad line is stepped over
    rather than allowed to lose the whole conversation.
    """
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for count, line in enumerate(handle):
                if limit is not None and count >= limit:
                    return
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if isinstance(record, dict):
                    yield record
    except OSError:
        return


def _with_attached(prompt: str, names: list[str]) -> str:
    """A replayed prompt with its file attachments named, if it had any."""
    if not names:
        return prompt
    suffix = f"[Attached: {', '.join(names)}]"
    return f"{prompt} {suffix}" if prompt else suffix


def _append(existing: str, addition: str) -> str:
    if not existing:
        return addition
    return f"{existing}\n\n{addition}"


def _folder_name(cwd: str) -> str:
    name = os.path.basename(os.path.normpath(cwd or ""))
    return name or cwd


def _same_dir(a: str, b: str) -> bool:
    if not a or not b:
        return False
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def _same_dir_across_wsl(recorded: str, wanted: str) -> bool:
    """Whether two working directories are the same place, across WSL.

    A Hermes running in WSL records ``/mnt/d/work``, while the folder picker in
    a Windows desktop produces ``D:\\work``. They are one directory, so
    comparing the strings hid every conversation from the folder filter -- the
    dialog said "No past conversations found here" beside three hundred of
    them. Both forms are normalised to the WSL one before comparing.
    """
    if _same_dir(recorded, wanted):
        return True
    from hermes_backend import windows_path_to_wsl

    left = windows_path_to_wsl(recorded)
    right = windows_path_to_wsl(wanted)
    if not left or not right:
        return False
    return left.rstrip("/").lower() == right.rstrip("/").lower()


# ----- JSONL transcripts -----
#
# Claude Code, Codex and Command Code each keep one conversation per file, one
# JSON record per line. Three things differ between them -- where the files
# are, which record says what the session is, and how a message's role and
# text are read -- and nothing else does. Each of the three is named once in
# `_JsonlFormat` below; the scanning and the replaying happen once, here.


@dataclass(frozen=True)
class _JsonlFormat:
    """What one backend's JSONL transcripts do differently from the others'."""

    backend: str

    # Every transcript worth looking at, given the directory being asked about
    # (``None`` for all of them). Claude Code's folder names *are* the working
    # directory, so it answers with one folder's files; the other two answer
    # with everything they have and are filtered by what they recorded.
    paths: Callable[[Optional[str]], List[Path]]

    # The session id and working directory this record gives, or ``None`` if
    # it is not a record that gives them. Handed the file as well, because
    # Claude Code has no header record at all: its file name is the id.
    session_of: Callable[[Path, dict], Optional[tuple[str, str]]]

    # The role ("user" or "assistant") and text of this record, or ("", "")
    # for anything else. This is where each CLI's own traffic -- tool calls,
    # reasoning, injected context, subagent chatter -- is left out.
    message_of: Callable[[dict], tuple[str, str]]

    # Whether a recorded working directory other than the one being asked
    # about hides the conversation. For Claude Code ``paths`` has already
    # answered that question, and the cwd in its records is only what the
    # picker displays.
    scoped_by_recorded_cwd: bool = True


def _globbed(root: Path, pattern: str) -> List[Path]:
    """Files matching ``pattern`` under ``root``, or none if it cannot be walked."""
    try:
        return list(root.glob(pattern))
    except OSError:
        return []


# Head-of-transcript reads already done, keyed by file and mtime.
_JSONL_HEAD_CACHE: dict[tuple[str, str, float], tuple[str, str, str]] = {}
_JSONL_HEAD_CACHE_MAX = 1024


def _jsonl_head(fmt: _JsonlFormat, path: Path, modified: float) -> tuple[str, str, str]:
    """The transcript's id, its recorded directory, and its first prompt.

    Empty strings when the head holds nothing offerable. Kept while the file's
    mtime stands still: the picker rebuilds its whole list on every filter
    keystroke, and each rebuild was re-reading the head of every transcript
    to derive the same three fields again. Capped rather than left to grow,
    since the transcripts a machine accumulates are never all of them seen.
    """
    key = (fmt.backend, str(path), modified)
    hit = _JSONL_HEAD_CACHE.get(key)
    if hit is not None:
        return hit
    session_id = ""
    session_cwd = ""
    title = ""
    for record in _iter_jsonl(path, _MAX_HEAD_LINES):
        said = fmt.session_of(path, record)
        if said is not None:
            # First answer wins: a later header missing a field must not wipe
            # what an earlier record already said.
            session_id = session_id or said[0]
            session_cwd = session_cwd or said[1]
        role, text = fmt.message_of(record)
        if role == "user":
            title = make_title(text)
            break
    if len(_JSONL_HEAD_CACHE) >= _JSONL_HEAD_CACHE_MAX:
        _JSONL_HEAD_CACHE.clear()
    _JSONL_HEAD_CACHE[key] = (session_id, session_cwd, title)
    return session_id, session_cwd, title


def _jsonl_entry(fmt: _JsonlFormat, path: Path, cwd: Optional[str]) -> Optional[HistoryEntry]:
    """One transcript as a listing entry, or ``None`` if it cannot be offered.

    Reads only as far as the first thing the person typed, because that is the
    title and the newest conversations have to appear the moment the dialog
    opens.
    """
    modified = _mtime(path)
    session_id, session_cwd, title = _jsonl_head(fmt, path, modified)
    if not session_id or not title:
        # Nothing was ever asked here, or there is no id to resume it by, so
        # there is nothing to carry on with either way.
        return None
    if fmt.scoped_by_recorded_cwd and cwd and not _same_dir(session_cwd, cwd):
        return None
    session_cwd = session_cwd or (cwd or "")
    return HistoryEntry(
        backend=fmt.backend,
        session_id=session_id,
        title=title,
        path=str(path),
        modified=modified,
        cwd=session_cwd,
        folder=_folder_name(session_cwd),
    )


def _jsonl_entries(fmt: _JsonlFormat, cwd: Optional[str]) -> List[HistoryEntry]:
    entries: List[HistoryEntry] = []
    for path in fmt.paths(cwd):
        entry = _jsonl_entry(fmt, path, cwd)
        if entry is not None:
            entries.append(entry)
    return entries


def _jsonl_turns(fmt: _JsonlFormat, entry: HistoryEntry) -> List[HistoryTurn]:
    """A whole transcript read back as prompt-and-answer turns."""
    turns: List[HistoryTurn] = []
    turn_id = ""
    for record in _iter_jsonl(Path(entry.path)):
        if fmt.backend == BACKEND_CODEX and record.get("type") == "turn_context":
            payload = record.get("payload")
            if isinstance(payload, dict):
                turn_id = str(payload.get("turn_id") or "")
        role, text = fmt.message_of(record)
        if role == "user":
            turns.append(
                HistoryTurn(prompt=text, turn_id=turn_id, prompt_id=str(record.get("uuid") or ""))
            )
        elif role == "assistant":
            if not turns:
                # An answer with nothing asked before it: a transcript that
                # begins mid-conversation, or one whose opening prompt was
                # entirely the CLI's own injected context.
                turns.append(HistoryTurn())
            turns[-1].response = _append(turns[-1].response, text)
            turns[-1].message_id = str(record.get("uuid") or "")
    return turns


# ----- Claude Code -----


def claude_project_slug(cwd: str) -> str:
    """Claude Code's directory name for a working directory."""
    return re.sub(r"[^A-Za-z0-9]", "-", cwd or "")


def _claude_project_dirs(cwd: Optional[str]) -> List[Path]:
    root = Path(os.environ.get("CLAUDE_CONFIG_DIR") or _home() / ".claude") / "projects"
    if cwd:
        exact = root / claude_project_slug(cwd)
        return [exact] if exact.is_dir() else []
    try:
        found = sorted(path for path in root.iterdir() if path.is_dir())
    except OSError:
        found = []
    # Claude Desktop's Cowork sessions run Claude Code in a sandbox folder of
    # their own, with their own config dir, so their transcripts sit inside
    # the desktop app's data rather than ~/.claude. They belong to no folder
    # of the user's, so they join only the all-folders list. (Its ordinary
    # chats live on claude.ai, not on this machine.)
    return found + _globbed(
        _claude_desktop_dir(), "local-agent-mode-sessions/*/*/local_*/.claude/projects/*"
    )


def _claude_entries(cwd: Optional[str]) -> List[HistoryEntry]:
    """Claude Code's conversations, Cowork ones labelled as Claude Desktop's."""
    return [
        replace(entry, folder="Claude Desktop")
        if "local-agent-mode-sessions" in entry.path
        else entry
        for entry in _jsonl_entries(_CLAUDE, cwd)
    ]


def _claude_desktop_dir() -> Path:
    if os.name == "nt":
        # From the home folder rather than %APPDATA%, the one place a test or
        # a relocated profile can point the whole history search.
        return _home() / "AppData" / "Roaming" / "Claude"
    if sys.platform == "darwin":
        return _home() / "Library" / "Application Support" / "Claude"
    return _home() / ".config" / "Claude"


def _claude_paths(cwd: Optional[str]) -> List[Path]:
    return [path for folder in _claude_project_dirs(cwd) for path in _globbed(folder, "*.jsonl")]


def _claude_session(path: Path, record: dict) -> tuple[str, str]:
    """Claude Code writes no header record: the file name is the session id.

    The working directory is repeated on every record instead, so whichever
    record is read first answers for the session.
    """
    return path.stem, str(record.get("cwd") or "")


def _claude_user_text(record: dict) -> str:
    """The typed text of a user record, or "" if it is not one."""
    if record.get("type") != "user" or record.get("isMeta") or record.get("isSidechain"):
        return ""
    if record.get("isCompactSummary"):
        # The "this session is being continued" summary Claude Code writes
        # after compaction. It is a user record, but nobody typed it.
        return ""
    message = record.get("message")
    if not isinstance(message, dict):
        return ""
    return clean_user_text(_content_text(message.get("content"), ("text",)))


def _claude_assistant_text(record: dict) -> str:
    if record.get("type") != "assistant" or record.get("isSidechain"):
        return ""
    message = record.get("message")
    if not isinstance(message, dict):
        return ""
    return _content_text(message.get("content"), ("text",))


def _claude_message(record: dict) -> tuple[str, str]:
    """(role, text) for a Claude Code transcript record, or ("", "").

    Two tests rather than one, because the two sides of a Claude Code
    transcript are recognised by different fields.
    """
    typed = _claude_user_text(record)
    if typed:
        return "user", typed
    answer = _claude_assistant_text(record)
    if answer:
        return "assistant", answer
    return "", ""


_CLAUDE = _JsonlFormat(
    backend=BACKEND_CLAUDE,
    paths=_claude_paths,
    session_of=_claude_session,
    message_of=_claude_message,
    scoped_by_recorded_cwd=False,
)


# ----- Codex -----


def _codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or _home() / ".codex")


def _codex_paths(_cwd: Optional[str]) -> List[Path]:
    # A folder per year, per month and per day, so the search goes all the
    # way down rather than one level.
    return _globbed(_codex_home() / "sessions", "**/*.jsonl")


def _codex_session(_path: Path, record: dict) -> Optional[tuple[str, str]]:
    if record.get("type") != "session_meta":
        return None
    payload = record.get("payload")
    if not isinstance(payload, dict):
        return None
    return (
        str(payload.get("session_id") or payload.get("id") or ""),
        str(payload.get("cwd") or ""),
    )


def _codex_message(record: dict) -> tuple[str, str]:
    """(role, text) for a Codex transcript record, or ("", "")."""
    if record.get("type") != "response_item":
        return "", ""
    payload = record.get("payload")
    if not isinstance(payload, dict) or payload.get("type") != "message":
        return "", ""
    role = str(payload.get("role") or "")
    if role not in ("user", "assistant"):
        # "developer" is Codex's own instruction channel, never the person.
        return "", ""
    text = _content_text(payload.get("content"), ("input_text", "output_text", "text"))
    if role == "user":
        text = clean_user_text(text)
    if not text:
        return "", ""
    return role, text


_CODEX = _JsonlFormat(
    backend=BACKEND_CODEX,
    paths=_codex_paths,
    session_of=_codex_session,
    message_of=_codex_message,
)


# ----- Command Code -----
#
# Command Code keeps one JSONL transcript per conversation under a per-project
# folder: ``~/.commandcode/projects/<project-slug>/<session-id>.jsonl``. The
# slug is derived from the working directory, but it is never decoded here --
# the transcript's own first record is a header carrying the session id and
# the working directory, so the file is read rather than the folder name
# guessed. Its headless sessions are hidden from Command Code's own /resume
# picker, but they resume by id, which is exactly what this list needs.
#
# The first record is the session header; every one after it is a message
# (``{"type": "message", "message": {"role": ..., "content": [...]}}``), with
# content blocks in the same shape Claude Code uses.

# Sidecars that sit beside a transcript and are not a conversation of their own.
_COMMANDCODE_SIDECARS = (".checkpoints", ".prompts")


def _commandcode_transcript(path: Path) -> bool:
    """Whether a ``.jsonl`` file under the projects folder is a transcript."""
    name = path.name
    if not name.endswith(".jsonl"):
        return False
    return not any(name.endswith(f"{side}.jsonl") for side in _COMMANDCODE_SIDECARS)


def _commandcode_paths(_cwd: Optional[str]) -> List[Path]:
    root = _home() / ".commandcode" / "projects"
    return [path for path in _globbed(root, "*/*.jsonl") if _commandcode_transcript(path)]


def _commandcode_session(_path: Path, record: dict) -> Optional[tuple[str, str]]:
    if record.get("type") != "session":
        return None
    return str(record.get("id") or ""), str(record.get("cwd") or "")


def _commandcode_message(record: dict) -> tuple[str, str]:
    """(role, text) for a Command Code message record, or ("", "")."""
    if record.get("type") != "message":
        return "", ""
    message = record.get("message")
    if not isinstance(message, dict):
        return "", ""
    role = str(message.get("role") or "")
    if role not in ("user", "assistant"):
        return "", ""
    text = _content_text(message.get("content"), ("text",))
    if role == "user":
        text = clean_user_text(text)
    if not text:
        return "", ""
    return role, text


_COMMANDCODE = _JsonlFormat(
    backend=BACKEND_COMMANDCODE,
    paths=_commandcode_paths,
    session_of=_commandcode_session,
    message_of=_commandcode_message,
)


# ----- GitHub Copilot CLI -----
#
# One folder per conversation, ``~/.copilot/session-state/<id>/``, its events
# in ``events.jsonl`` -- the same envelope the live stream uses. ``session.start``
# names the id and folder; ``user.message`` and ``assistant.message`` are the
# conversation. A subagent's messages carry ``parentToolCallId`` and stay out.


def _copilot_paths(_cwd: Optional[str]) -> List[Path]:
    home = os.environ.get("COPILOT_HOME", "").strip()
    root = Path(home) if home else _home() / ".copilot"
    return _globbed(root / "session-state", "*/events.jsonl")


def _copilot_session(_path: Path, record: dict) -> Optional[tuple[str, str]]:
    if record.get("type") != "session.start":
        return None
    data = record.get("data")
    if not isinstance(data, dict):
        return None
    context = data.get("context")
    cwd = context.get("cwd") if isinstance(context, dict) else ""
    return str(data.get("sessionId") or ""), str(cwd or "")


def _copilot_message(record: dict) -> tuple[str, str]:
    """(role, text) for a Copilot session event, or ("", "")."""
    data = record.get("data")
    if not isinstance(data, dict) or record.get("agentId") or data.get("parentToolCallId"):
        return "", ""
    kind = record.get("type")
    text = data.get("content")
    if not isinstance(text, str):
        return "", ""
    if kind == "user.message":
        text = clean_user_text(text)
        return ("user", text) if text else ("", "")
    if kind == "assistant.message" and text.strip():
        return "assistant", text
    return "", ""


_COPILOT = _JsonlFormat(
    backend=BACKEND_COPILOT,
    paths=_copilot_paths,
    session_of=_copilot_session,
    message_of=_copilot_message,
)


# ----- Hermes -----
#
# Hermes is the one backend that does not keep a file per conversation: every
# session it has ever run lives in one SQLite database. Two consequences shape
# the code below.
#
# First, the database is opened read-only and queried, rather than parsed. It
# is Hermes' own live store — the file a running Hermes is writing to — so this
# never opens it for writing and never runs anything that could block a writer.
#
# Second, ``path`` on a Hermes entry is that shared database, so the size guard
# in ``load_turns`` cannot apply to it: a busy Hermes' store passes tens of
# megabytes quickly (2 GB is ordinary on a machine that has run it for months),
# and applying a per-transcript limit to a shared store would silently hide
# every Hermes conversation. The equivalent protection here is a row limit on
# the query, which bounds the work regardless of how large the store has grown.

# Rows read back for one conversation. Comfortably more than any conversation a
# person scrolls through, and it keeps a runaway session from freezing the GUI.
_HERMES_MAX_ROWS = 4000

# Rows Hermes marks as not for replay.
_HERMES_HIDDEN_KIND = "hidden"


def _hermes_default_home() -> Path:
    """Hermes' home with no HERMES_HOME set: the one hermes_backend uses.

    It was ``~/.hermes`` here even on Windows, where Hermes' default is
    ``%LOCALAPPDATA%\\hermes``, so a fresh Windows install had no history.
    """
    from hermes_backend import hermes_home

    return hermes_home()


def _hermes_db_path() -> Path:
    """Hermes' session store on this side of the machine, if there is one."""
    override = os.environ.get("HERMES_HOME", "").strip()
    root = Path(override).expanduser() if override else _hermes_default_home()
    return root / "state.db"


def _hermes_query(sql: str, params: Sequence = ()) -> List[dict]:
    """Run one read-only query against Hermes' store, wherever it lives.

    Two routes, because Hermes keeps its store in WAL mode and that decides
    which one works:

    * a store on this machine is opened directly, read-only;
    * a store belonging to a Hermes in WSL is read *through* WSL. It is also
      visible to Windows under \\\\wsl.localhost, but WAL needs shared memory
      that a network share cannot provide, so SQLite refuses with "database is
      locked" -- measured, and the reason the dialog reported no conversations
      at all. Asking WSL to run the query sidesteps that entirely.

    Returns a list of plain dicts so the caller never holds a connection.
    """
    path = _hermes_db_path()
    if path.is_file():
        # A gateway that has just exited leaves the WAL mid-reset, and the
        # next read fails with "disk I/O error" for a moment (measured right
        # after a catalog query): every Hermes conversation vanished from
        # Recent Conversations. This only ever runs off the GUI thread.
        for attempt in range(3):
            connection = _hermes_connect(path)
            if connection is None:
                return []
            try:
                return [dict(row) for row in connection.execute(sql, tuple(params)).fetchall()]
            except sqlite3.OperationalError as exc:
                if "I/O" not in str(exc) or attempt == 2:
                    return []
            except Exception:  # noqa: BLE001 - an older schema is not a crash
                return []
            finally:
                connection.close()
            time.sleep(0.3 * (attempt + 1))
        return []

    if os.environ.get("HERMES_HOME", "").strip():
        # An explicit home names one store. If it is not there, that is the
        # answer -- reaching into WSL would return a different Hermes' history
        # than the one the user pointed at.
        return []

    from hermes_backend import wsl_sqlite_query

    return wsl_sqlite_query(sql, params)


def _hermes_connect(path: Path):
    """Open one shared SQLite store read-only, or return None if it cannot be read.

    Read-only matters: this is the database a running Hermes owns. The URI form
    fails outright rather than creating an empty file when the path is wrong,
    which is what a plain connect() would do. `as_uri` escapes the path: a
    `#`, `?` or `%` in it would otherwise be read as URI syntax, dropping
    both the rest of the path and the read-only flag.
    """
    try:
        uri = f"{path.absolute().as_uri()}?mode=ro"
        connection = sqlite3.connect(uri, uri=True, timeout=5.0)
        connection.row_factory = sqlite3.Row
        return connection
    except Exception:  # noqa: BLE001 - a locked or corrupt store is just absent
        return None


# The conversations Hermes itself would list: not hidden ones, and not the
# sessions of subagents, one-shot runs and other machinery. An untitled one
# brings its first prompt along to be named by.
_HERMES_LIST_SQL = """
SELECT id, title, cwd, started_at, last_activity_at, message_count,
       CASE WHEN COALESCE(title, '') = '' THEN (
           SELECT content FROM messages
           WHERE session_id = sessions.id AND role = 'user' AND COALESCE(display_kind, '') = ''
           ORDER BY id LIMIT 1
       ) END AS first_prompt
FROM sessions
WHERE COALESCE(archived, 0) = 0 AND COALESCE(message_count, 0) > 0
  AND COALESCE(hidden, 0) = 0
  AND COALESCE(source, '') NOT IN ('subagent', 'oneshot', 'kanban', 'tool')
ORDER BY COALESCE(last_activity_at, started_at) DESC
"""
# The same for a store from before those columns existed.
_HERMES_LIST_SQL_OLD = """
SELECT id, title, cwd, started_at, last_activity_at, message_count
FROM sessions
WHERE COALESCE(archived, 0) = 0 AND COALESCE(message_count, 0) > 0
ORDER BY COALESCE(last_activity_at, started_at) DESC
"""

# What Hermes shows of a conversation, newest first: live rows and the ones a
# compaction archived, but not rewound ones. A compaction writes the rows it
# keeps a second time under the same display_order, so the first row of each
# is the one to show.
_HERMES_TURNS_SQL = """
SELECT role, content, display_kind, COALESCE(display_order, id) AS slot
FROM messages
WHERE session_id = ? AND role IN ('user', 'assistant')
  AND (active = 1 OR compacted = 1) AND COALESCE(_compressed_summary, 0) = 0
ORDER BY slot DESC, active DESC, id DESC
LIMIT ?
"""
_HERMES_TURNS_SQL_OLD = """
SELECT role, content, display_kind, id AS slot
FROM messages
WHERE session_id = ? AND role IN ('user', 'assistant')
ORDER BY id DESC
LIMIT ?
"""

# How Hermes stores a message made of parts, such as text with a picture.
_HERMES_PARTS_PREFIX = "\x00json:"
# User rows a person did write; every other display kind on a user row is
# Hermes talking to its model (a model switch, a finished background process).
_HERMES_PERSON_KINDS = ("", "steer", "skill_invocation", "content_refused")
_HERMES_STEER = re.compile(
    r"\[OUT-OF-BAND USER MESSAGE[^\]]*\]\s*(.*?)\s*\[/OUT-OF-BAND USER MESSAGE\]", re.DOTALL
)


def _hermes_text(content: object) -> str:
    """The words of one stored Hermes message."""
    text = str(content or "")
    if text.startswith(_HERMES_PARTS_PREFIX):
        try:
            parts = json.loads(text[len(_HERMES_PARTS_PREFIX) :])
        except ValueError:
            return ""
        if isinstance(parts, str):
            return parts.strip()
        text = "\n\n".join(
            str(part.get("text") or "")
            for part in (parts if isinstance(parts, list) else [parts])
            if isinstance(part, dict)
        )
    return text.strip()


def _hermes_entries(cwd: Optional[str]) -> List[HistoryEntry]:
    path = _hermes_db_path()
    modified = _mtime(path) if path.is_file() else 0.0
    # Hermes titles its own conversations, so unlike the other backends there is
    # no transcript to scan for a first message. Sessions with no messages are
    # skipped: they are starts that never went anywhere.
    rows = _hermes_query(_HERMES_LIST_SQL) or _hermes_query(_HERMES_LIST_SQL_OLD)
    entries: List[HistoryEntry] = []

    for row in rows:
        # Counted here, not in the query: a limit there would count the
        # conversations of every other folder too.
        if len(entries) >= _MAX_HISTORY_ENTRIES:
            break
        session_id = str(row.get("id") or "")
        if not session_id:
            continue
        session_cwd = str(row.get("cwd") or "")
        if cwd and not _same_dir_across_wsl(session_cwd, cwd):
            continue
        title = make_title(
            clean_user_text(str(row.get("title") or "") or _hermes_text(row.get("first_prompt")))
        )
        if not title:
            title = session_id
        # Prefer the session's own last-activity time over the file's mtime:
        # one shared store means every conversation would otherwise appear to
        # have been touched at the same moment, and the list is sorted by this.
        stamp = row.get("last_activity_at") or row.get("started_at") or modified
        try:
            # A query answered through WSL arrives as JSON, where a timestamp
            # can come back as text.
            stamp = float(stamp)
        except (TypeError, ValueError):
            stamp = modified
        entries.append(
            HistoryEntry(
                backend=BACKEND_HERMES,
                session_id=session_id,
                title=title,
                path=str(path),
                modified=stamp,
                cwd=session_cwd,
                folder=_folder_name(session_cwd),
            )
        )
    return entries


def _hermes_turns_for(session_id: str) -> List[HistoryTurn]:
    """Read one Hermes conversation back as prompt-and-response turns.

    Which store is consulted is decided by :func:`_hermes_query`, so this does
    not need to know whether Hermes runs here or in WSL.
    """
    params = (session_id, _HERMES_MAX_ROWS)
    rows = _hermes_query(_HERMES_TURNS_SQL, params) or _hermes_query(_HERMES_TURNS_SQL_OLD, params)
    shown = {row.get("slot"): row for row in reversed(rows)}

    turns: List[HistoryTurn] = []
    for row in shown.values():
        role = str(row.get("role") or "")
        kind = str(row.get("display_kind") or "")
        if kind == _HERMES_HIDDEN_KIND:
            continue
        if role == "user" and kind not in _HERMES_PERSON_KINDS:
            continue
        text = _hermes_text(row.get("content"))
        steered = _HERMES_STEER.search(text) if kind == "steer" else None
        if steered:
            text = steered.group(1)
        if not text:
            # A turn that only called tools has no text of its own; the tool
            # rows themselves are Hermes' bookkeeping, not the conversation.
            continue
        if role == "user":
            turns.append(HistoryTurn(prompt=clean_user_text(text)))
        elif role == "assistant":
            if not turns:
                turns.append(HistoryTurn())
            turns[-1].response = _append(turns[-1].response, text)
    return turns


def _hermes_turns(entry: HistoryEntry) -> List[HistoryTurn]:
    """Reader signature the public API uses. See :func:`load_turns`.

    Hermes' entries all share one store, so the session id has to come from the
    entry rather than the path -- the same shape opencode needs.
    """
    return _hermes_turns_for(entry.session_id)


# ----- Muse -----
#
# Muse keeps both shapes at once: a session-index.db row per conversation for
# the listing (title, workspace, recency -- no transcript scan), and a
# session.jsonl event log per session for the replay. The log's run events
# carry the conversation; the parser lives in muse_backend next to the store
# layout, so this section only folds rows into entries.

_MUSE_LIST_SQL = """
SELECT session_id, title, first_user_prompt, workspace_root, updated_at_us,
       session_log_path, prompt_count
FROM sessions
WHERE COALESCE(prompt_count, 0) > 0
ORDER BY COALESCE(updated_at_us, 0) DESC
LIMIT 500
"""


def _muse_query() -> List[dict]:
    """Every conversation Muse's index knows, newest first.

    The store on this machine is opened directly, read-only.
    """
    from muse_backend import muse_index_db

    path = muse_index_db()
    if path is None:
        return []
    connection = _hermes_connect(path)
    if connection is None:
        return []
    try:
        return [dict(row) for row in connection.execute(_MUSE_LIST_SQL).fetchall()]
    except Exception:  # noqa: BLE001 - an older schema is not a crash
        return []
    finally:
        connection.close()


def _muse_entries(cwd: Optional[str]) -> List[HistoryEntry]:
    entries: List[HistoryEntry] = []
    for row in _muse_query():
        session_id = str(row.get("session_id") or "")
        if not session_id:
            continue
        session_cwd = str(row.get("workspace_root") or "")
        if cwd and not _same_dir_across_wsl(session_cwd, cwd):
            continue
        title = make_title(
            clean_user_text(str(row.get("title") or row.get("first_user_prompt") or ""))
        )
        if not title:
            title = session_id
        try:
            # Microsecond stamps, possibly stored as text.
            stamp = float(row.get("updated_at_us") or 0) / 1_000_000
        except (TypeError, ValueError):
            stamp = 0.0
        entries.append(
            HistoryEntry(
                backend=BACKEND_MUSE,
                session_id=session_id,
                title=title,
                path=str(row.get("session_log_path") or ""),
                modified=stamp,
                cwd=session_cwd,
                folder=_folder_name(session_cwd),
            )
        )
    return entries


def _muse_turns(entry: HistoryEntry) -> List[HistoryTurn]:
    """One Muse conversation read back as prompt-and-response turns."""
    from muse_backend import muse_session_log_text, parse_muse_transcript

    if not entry.path:
        return []
    return [
        HistoryTurn(prompt=clean_user_text(prompt), response=response)
        for prompt, response in parse_muse_transcript(muse_session_log_text(entry.path))
    ]


# ----- Codex's own databases -----
#
# Codex moved its conversations out of ~/.codex/sessions/*.jsonl into SQLite:
# `state_5.sqlite` lists the threads and `thread_history_1.sqlite` holds every
# item of every turn (measured 2026-10-08; the old rollout files are gone once
# Codex migrates them). The Codex desktop app writes the same databases, its
# threads marked `vscode`, so reading them brings in both. Subagent threads
# (a JSON `source`) are the agent's own helpers and are left out.

_CODEX_STATE_DB = "state_5.sqlite"
_CODEX_HISTORY_DB = "thread_history_1.sqlite"


def _codex_db_entries(cwd: Optional[str]) -> List[HistoryEntry]:
    path = _codex_home() / _CODEX_STATE_DB
    connection = _hermes_connect(path) if path.is_file() else None
    if connection is None:
        return []
    try:
        rows = connection.execute(
            "SELECT id, title, first_user_message, cwd, updated_at, rollout_path, source "
            "FROM threads WHERE archived = 0 AND source NOT LIKE '{%'"
        ).fetchall()
    except Exception:  # noqa: BLE001 - another schema is not a crash
        return []
    finally:
        connection.close()
    entries: List[HistoryEntry] = []
    for row in rows:
        session_cwd = str(row["cwd"] or "").removeprefix("\\\\?\\")
        if cwd and not _same_dir(session_cwd, cwd):
            continue
        title = make_title(clean_user_text(str(row["title"] or row["first_user_message"] or "")))
        entries.append(
            HistoryEntry(
                backend=BACKEND_CODEX,
                session_id=str(row["id"]),
                title=title or str(row["id"]),
                path=str(row["rollout_path"] or ""),
                modified=float(row["updated_at"] or 0),
                cwd=session_cwd,
                folder=_folder_name(session_cwd),
            )
        )
    return entries


def _codex_db_turns(entry: HistoryEntry) -> List[HistoryTurn]:
    path = _codex_home() / _CODEX_HISTORY_DB
    connection = _hermes_connect(path) if path.is_file() else None
    if connection is None:
        return []
    try:
        rows = connection.execute(
            "SELECT turn_id, item_type, item_json FROM thread_items "
            "WHERE thread_id = ? AND item_type IN ('userMessage', 'agentMessage') "
            "ORDER BY rollout_ordinal",
            (entry.session_id,),
        ).fetchall()
    except Exception:  # noqa: BLE001
        return []
    finally:
        connection.close()
    turns: dict[str, HistoryTurn] = {}
    for row in rows:
        try:
            item = json.loads(row["item_json"])
        except ValueError:
            continue
        turn = turns.setdefault(str(row["turn_id"]), HistoryTurn(turn_id=str(row["turn_id"])))
        if row["item_type"] == "userMessage":
            parts = item.get("content") if isinstance(item.get("content"), list) else []
            text = "\n".join(
                str(p.get("text") or "") for p in parts if isinstance(p, dict) and p.get("text")
            )
            turn.prompt = (turn.prompt + "\n\n" + clean_user_text(text)).strip()
        else:
            turn.response = (turn.response + "\n\n" + str(item.get("text") or "")).strip()
    return list(turns.values())


def _codex_entries(cwd: Optional[str]) -> List[HistoryEntry]:
    """Codex conversations from its databases, plus any older JSONL rollouts."""
    entries = _codex_db_entries(cwd)
    known = {entry.session_id for entry in entries}
    return entries + [e for e in _jsonl_entries(_CODEX, cwd) if e.session_id not in known]


def _codex_turns(entry: HistoryEntry) -> List[HistoryTurn]:
    turns = _codex_db_turns(entry)
    if turns:
        return turns
    if (
        entry.path
        and Path(entry.path).is_file()
        and Path(entry.path).stat().st_size <= _MAX_TRANSCRIPT_BYTES
    ):
        return _jsonl_turns(_CODEX, entry)
    return []


# ----- muse.ai -----


def _museai_entries(cwd: Optional[str]) -> List[HistoryEntry]:
    """muse.ai's main chat and side chats, wherever they were started.

    They live on the agent's own machine and belong to no folder here, so they
    are listed whatever folder the picker is limited to: a chat started from
    the muse.ai app is as much a conversation to reopen as one started here.
    """
    # No muse-cli sign-in, no chats to ask for: don't start the CLI (and its
    # network round trip) for someone who never set muse.ai up.
    if not (_home() / ".config" / "muse-cli" / "config.json").is_file():
        return []
    from museai_backend import museai_chats

    entries: List[HistoryEntry] = []
    for chat in museai_chats():
        try:
            stamp = time.mktime(time.strptime(str(chat.get("updated") or ""), "%Y-%m-%d %H:%M"))
        except (ValueError, OverflowError):
            stamp = 0.0
        session_id = str(chat["session_id"])
        entries.append(
            HistoryEntry(
                backend=BACKEND_MUSEAI,
                session_id=session_id,
                title=(
                    tr("Main chat")
                    if chat.get("thread") is False
                    else make_title(str(chat.get("title") or "")) or tr("Untitled muse.ai chat")
                ),
                path="",
                modified=stamp,
                folder="muse.ai",
            )
        )
    return entries


def _museai_turns(entry: HistoryEntry) -> List[HistoryTurn]:
    from museai_backend import museai_chat_snapshot

    pairs, sequence, asked, waiting = museai_chat_snapshot(entry.session_id)
    turns = [
        HistoryTurn(prompt=prompt, response=response, sequence=sequence or None, asked=asked)
        for prompt, response in pairs
    ]
    if waiting:
        turns[-1].decision = waiting
    return turns


# ----- FreeBuff -----


def _git_root_name(cwd: str) -> str:
    """The name FreeBuff files a directory's chats under.

    FreeBuff buckets a conversation by the *repository* it was started in, not
    by the directory given to ``--cwd``, so a session started in a subfolder is
    filed under the repository's name.
    """
    try:
        current = Path(cwd).resolve()
    except (OSError, ValueError):
        return ""
    for candidate in (current, *current.parents):
        if (candidate / ".git").exists():
            return candidate.name
    return ""


def _freebuff_chat_buckets(cwd: Optional[str]) -> List[Path]:
    root = _home() / ".config" / "manicode" / "projects"
    if cwd:
        names = [name for name in (Path(cwd).name, _git_root_name(cwd)) if name]
        buckets = [root / name / "chats" for name in names]
        buckets.append(root / "chats")
        return [path for path in buckets if path.is_dir()]
    try:
        return sorted(path for path in [root / "chats", *root.glob("*/chats")] if path.is_dir())
    except OSError:
        return []


def _freebuff_messages(chat: Path) -> List[dict]:
    try:
        payload = json.loads((chat / "chat-messages.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(payload, list):
        return []
    return [item for item in payload if isinstance(item, dict)]


def _freebuff_first_prompt(chat: Path) -> str:
    """The chat's first typed message, from its metadata where possible.

    FreeBuff writes the first prompt into ``chat-meta.json`` itself, so the
    common case costs one small read instead of parsing the whole conversation.
    """
    try:
        meta = json.loads((chat / "chat-meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = {}
    if isinstance(meta, dict):
        first = str(meta.get("firstPrompt") or "").strip()
        if first:
            # FreeBuff's own preview is already elided; drop its ellipsis so the
            # title is not cut twice.
            return first[:-3].rstrip() if first.endswith("...") else first
    for message in _freebuff_messages(chat):
        if message.get("variant") == "user":
            text = str(message.get("content") or "").strip()
            if text:
                return text
    return ""


def _freebuff_entry(chat: Path, bucket_folder: str) -> Optional[HistoryEntry]:
    first = _freebuff_first_prompt(chat)
    if not first:
        return None
    return HistoryEntry(
        backend=BACKEND_FREEBUFF,
        session_id=chat.name,
        title=make_title(first),
        path=str(chat),
        modified=_mtime(chat / "chat-messages.json") or _mtime(chat),
        cwd="",
        folder=bucket_folder,
    )


def _freebuff_entries(cwd: Optional[str]) -> List[HistoryEntry]:
    entries: List[HistoryEntry] = []
    seen: set[str] = set()
    for bucket in _freebuff_chat_buckets(cwd):
        # ".../projects/<project>/chats" — the project is what to display.
        bucket_folder = bucket.parent.name if bucket.parent.name != "manicode" else ""
        try:
            chats = list(bucket.iterdir())
        except OSError:
            continue
        for chat in chats:
            if not chat.is_dir() or chat.name in seen:
                continue
            entry = _freebuff_entry(chat, bucket_folder)
            if entry is not None:
                seen.add(chat.name)
                entries.append(entry)
    return entries


_FREEBUFF_DESKTOP_DB = "desktop-v2.db"


def _freebuff_desktop_entries(cwd: Optional[str]) -> List[HistoryEntry]:
    """FreeBuff Desktop's threads: one SQLite store per project it has opened.

    The desktop app does not use the CLI's chat folders; each project gets
    ``~/.config/freebuff-desktop/projects/<name>-<uuid>/desktop-v2.db``
    (measured 2026-10-08). Archived threads are left out, as the app hides them.
    """
    root = _home() / ".config" / "freebuff-desktop" / "projects"
    entries: List[HistoryEntry] = []
    for db in _globbed(root, f"*/{_FREEBUFF_DESKTOP_DB}"):
        connection = _hermes_connect(db)
        if connection is None:
            continue
        try:
            # Older stores predate the archive columns, so read whole rows.
            rows = connection.execute("SELECT * FROM threads").fetchall()
        except Exception:  # noqa: BLE001 - an older schema is not a crash
            rows = []
        finally:
            connection.close()
        for row in rows:
            keys = row.keys()
            if any(k in keys and row[k] for k in ("archived_at", "sidebar_archived_at")):
                continue
            session_cwd = str(row["project_path"] or "")
            if cwd and not _same_dir(session_cwd, cwd):
                continue
            entries.append(
                HistoryEntry(
                    backend=BACKEND_FREEBUFF,
                    session_id=str(row["id"]),
                    title=make_title(str(row["title"] or "")) or tr("FreeBuff Desktop thread"),
                    path=str(db),
                    modified=float(row["updated_at"] or 0) / 1000,
                    cwd=session_cwd,
                    folder=_folder_name(session_cwd),
                )
            )
    return entries


def _desktop_row_text(role: str, parts_json: Optional[str]) -> str:
    """The words a Desktop message was written to be read for.

    Only text parts count: reasoning and tool parts are the store's
    bookkeeping for work the conversation did, and an image part carries
    nothing a person can read aloud. A user row is cleaned like every other
    backend's prompt, so a wholly injected block leaves no visible text.
    """
    try:
        parts = json.loads(parts_json or "[]")
    except (TypeError, ValueError):
        return ""
    texts = [
        str(part.get("text") or "").strip()
        for part in (parts if isinstance(parts, list) else [])
        if isinstance(part, dict) and part.get("kind") == "text"
    ]
    text = "\n\n".join(t for t in texts if t)
    if role == "user":
        return clean_user_text(text)
    return text


def load_desktop_import(entry: HistoryEntry) -> tuple[List[HistoryTurn], bool]:
    """Read Desktop messages and report whether the cap omitted a spoken one.

    The cap counts user and assistant messages only: tool rows are the store's
    bookkeeping for work the conversation did, and a thread cannot lose a turn
    to them.
    """
    connection = _hermes_connect(Path(entry.path))
    if connection is None:
        return [], False
    try:
        rows = connection.execute(
            "SELECT role, parts_json FROM messages"
            " WHERE thread_id = ? AND role IN ('user', 'assistant')"
            " ORDER BY seq LIMIT ?",
            (entry.session_id, _MAX_TRANSCRIPT_PARTS + _PARTIAL_PROBE + 1),
        ).fetchall()
    except Exception:  # noqa: BLE001
        return [], False
    finally:
        connection.close()
    # A row beyond the cap only makes the transcript partial if it held words a
    # person would have heard: the cap is on what was said, not on rows. Only a
    # probe's worth past the cap is inspected; if there are more rows than that,
    # words may still be past the probe, so report partial rather than drop them
    # silently.
    beyond = rows[_MAX_TRANSCRIPT_PARTS:]
    partial = (
        any(_desktop_row_text(row["role"], row["parts_json"]) for row in beyond[:_PARTIAL_PROBE])
        or len(beyond) > _PARTIAL_PROBE
    )
    turns: List[HistoryTurn] = []
    for row in rows[:_MAX_TRANSCRIPT_PARTS]:
        text = _desktop_row_text(row["role"], row["parts_json"])
        if not text:
            continue
        if row["role"] == "user":
            turns.append(HistoryTurn(prompt=text))
        else:
            if not turns:
                turns.append(HistoryTurn())
            turns[-1].response = (turns[-1].response + "\n\n" + text).strip()
    return [turn for turn in turns if turn.prompt.strip() or turn.response.strip()], partial


def _freebuff_desktop_turns(entry: HistoryEntry) -> List[HistoryTurn]:
    return load_desktop_import(entry)[0]


def _freebuff_all_entries(cwd: Optional[str]) -> List[HistoryEntry]:
    return _freebuff_entries(cwd) + _freebuff_desktop_entries(cwd)


def _freebuff_any_turns(entry: HistoryEntry) -> List[HistoryTurn]:
    if entry.path.endswith(_FREEBUFF_DESKTOP_DB):
        return _freebuff_desktop_turns(entry)
    return _freebuff_turns(entry)


def _freebuff_message_time(message: dict) -> float:
    """When a message was started, from the milliseconds in its id, or 0."""
    match = re.match(r"[a-z]+-(\d{13})\b", str(message.get("id") or ""))
    return int(match.group(1)) / 1000 if match else 0.0


def _freebuff_turn_log(log: str, start: float, end: float) -> str:
    """The log lines of one finished turn, or "" while it has not finished."""
    lines = []
    finished = False
    for line in log.splitlines():
        # The two kinds of line that matter, before paying to parse any.
        if '"End agent ' not in line and "Main prompt finished" not in line:
            continue
        try:
            entry = json.loads(line)
            stamp = str(entry["timestamp"]).replace("Z", "+00:00")
            when = datetime.fromisoformat(stamp).timestamp()
        except (ValueError, TypeError, KeyError):
            continue
        if start <= when < end:
            lines.append(line)
            finished = finished or str(entry.get("msg")).startswith("Main prompt finished")
    return "\n".join(lines) if finished else ""


def _freebuff_turns(entry: HistoryEntry) -> List[HistoryTurn]:
    chat = Path(entry.path)
    turns: List[HistoryTurn] = []
    log: Optional[str] = None
    messages = _freebuff_messages(chat)
    for index, message in enumerate(messages):
        variant = message.get("variant")
        if variant == "user":
            text = str(message.get("content") or "").strip()
            if text:
                turns.append(HistoryTurn(prompt=text))
            continue
        if variant != "ai":
            continue
        blocks = message.get("blocks")
        if not isinstance(blocks, list):
            continue
        answer: List[str] = []
        for block in blocks:
            if not isinstance(block, dict) or block.get("type") != "text":
                continue
            # Reasoning is FreeBuff thinking aloud, not its answer.
            if block.get("textType") == "reasoning":
                continue
            content = str(block.get("content") or "").strip()
            if content:
                answer.append(content)
        said = "\n\n".join(answer)
        started = _freebuff_message_time(message)
        if started and not message.get("isComplete"):
            # FreeBuff's last save of this turn failed or never came, so the
            # chat stops partway through the answer. Its log has the rest.
            if log is None:
                log = _freebuff_log_tail(chat)
            later = (_freebuff_message_time(m) for m in messages[index + 1 :])
            end = next((when for when in later if when > started + 1), float("inf"))
            said = _freebuff_whole_answer(_freebuff_turn_log(log, started, end), said)
        if not said:
            continue
        if not turns:
            turns.append(HistoryTurn())
        turns[-1].response = _append(turns[-1].response, said)
    return turns


# ----- opencode -----


def _opencode_db() -> Path:
    """opencode's database file.

    opencode keeps every conversation in one SQLite database rather than in a
    file per conversation, so this is both the listing and the transcript.
    """
    override = os.environ.get("OPENCODE_DATA")
    if override:
        folder = Path(override)
    else:
        base = os.environ.get("XDG_DATA_HOME")
        folder = (Path(base) if base else _home() / ".local" / "share") / "opencode"
    # opencode 2 reads OPENCODE_DB as the database's own name, relative to
    # that folder unless it is absolute.
    named = os.environ.get("OPENCODE_DB", "").strip()
    if named and named != ":memory:":
        return folder / named
    return folder / "opencode.db"


def _opencode_tables(connection: "sqlite3.Connection") -> set[str]:
    try:
        rows = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        return {str(row[0]) for row in rows}
    except sqlite3.Error:
        return set()


def _opencode_connect() -> Optional["sqlite3.Connection"]:
    """A read-only connection, or None when there is no database to read.

    Opened by URI so that opening it can never create one, and so a database
    the running opencode is writing to is never written to from here.
    """
    path = _opencode_db()
    if not path.is_file():
        return None
    try:
        connection = sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro", uri=True, timeout=5)
    except sqlite3.Error:
        return None
    return connection


# The name opencode gives a conversation nobody has titled yet. It is a
# timestamp, which tells the user nothing the age column does not already say,
# so the first message is used instead.
_OPENCODE_UNTITLED = re.compile(r"^(?:new session\b|untitled\b)", re.IGNORECASE)


def _opencode_first_prompt(connection: "sqlite3.Connection", session_id: str) -> str:
    """The first thing typed into a conversation, for titling it.

    Whose message a part belongs to is decided from the message record rather
    than by matching on the JSON it is stored as: a role is a field, not a
    substring, and reading it as one is what survives opencode reformatting
    what it writes.
    """
    try:
        rows = connection.execute(
            "SELECT m.data, p.data FROM part p JOIN message m ON m.id = p.message_id "
            "WHERE p.session_id = ? ORDER BY p.time_created LIMIT 20",
            (session_id,),
        ).fetchall()
    except sqlite3.Error:
        return ""
    for message_data, part_data in rows:
        try:
            message = json.loads(message_data)
            part = json.loads(part_data)
        except ValueError:
            continue
        if not isinstance(message, dict) or message.get("role") != "user":
            continue
        if isinstance(part, dict) and part.get("type") == "text":
            text = clean_user_text(str(part.get("text") or ""))
            if text:
                return text
    return ""


# First prompts already read, kept only while the database they came from
# stands still. The picker rebuilds its whole list on every filter keystroke,
# and every untitled conversation used to pay its own twenty-row query and
# JSON parse to be named again on each one.
_FIRST_PROMPT_CACHE: dict[str, str] = {}
_FIRST_PROMPT_CACHE_AT: tuple[str, float] = ("", 0.0)


def _opencode_first_prompt_cached(connection: "sqlite3.Connection", session_id: str) -> str:
    """The first prompt, read once per session per database state."""
    global _FIRST_PROMPT_CACHE_AT
    db = _opencode_db()
    at = (str(db), _mtime(db))
    if at != _FIRST_PROMPT_CACHE_AT:
        _FIRST_PROMPT_CACHE.clear()
        _FIRST_PROMPT_CACHE_AT = at
    if session_id in _FIRST_PROMPT_CACHE:
        return _FIRST_PROMPT_CACHE[session_id]
    text = _opencode_first_prompt(connection, session_id)
    _FIRST_PROMPT_CACHE[session_id] = text
    return text


def _opencode2_first_prompt(connection: "sqlite3.Connection", session_id: str) -> str:
    """The first thing typed into an opencode 2 conversation.

    opencode 2 keeps a person's message whole, as the ``text`` of a ``user``
    row in ``session_message``, rather than as parts.
    """
    try:
        rows = connection.execute(
            "SELECT data FROM session_message WHERE session_id = ? AND type = 'user' "
            "ORDER BY seq LIMIT 20",
            (session_id,),
        ).fetchall()
    except sqlite3.Error:
        return ""
    for (data,) in rows:
        try:
            record = json.loads(data)
        except ValueError:
            continue
        if isinstance(record, dict):
            text = clean_user_text(str(record.get("text") or ""))
            if text:
                return text
    return ""


def _opencode_entries(cwd: Optional[str]) -> List[HistoryEntry]:
    connection = _opencode_connect()
    if connection is None:
        return []
    entries: List[HistoryEntry] = []
    # opencode 2 upgrades the database in place: it renames opencode 1's
    # ``session`` table to ``session_v2`` and keeps conversations there, so a
    # database has one or the other. Both are read when both are present, a
    # conversation found in both counted once.
    tables = _opencode_tables(connection)
    sources: list[tuple[str, bool]] = []
    if "session_v2" in tables:
        sources.append(("session_v2", True))
    if "session" in tables:
        sources.append(("session", False))
    seen: set[str] = set()
    try:
        for table, v2 in sources:
            _opencode_collect(connection, table, v2, cwd, entries, seen)
    except sqlite3.Error:
        return entries
    finally:
        connection.close()
    if len(sources) > 1:
        entries.sort(key=lambda entry: entry.modified, reverse=True)
        del entries[_MAX_HISTORY_ENTRIES:]
    return entries


def _opencode_collect(
    connection: "sqlite3.Connection",
    table: str,
    v2: bool,
    cwd: Optional[str],
    entries: List[HistoryEntry],
    seen: set[str],
) -> None:
    """Add the conversations in one of opencode's session tables."""
    found = 0
    # Subagents get sessions of their own, hung off the one that started
    # them. Only the conversations a person actually had belong in the
    # picker, which is what a null parent means here.
    #
    # Read one row at a time, newest first, and stop once there are enough
    # to fill the picker. A limit in the query would be a limit on rows
    # *scanned*, and the conversations for one directory can sit anywhere
    # in a database shared by every directory — so asking for the newest
    # few hundred rows would quietly hide older ones from this project.
    # The table name is one of two constants, never anything read.
    rows = connection.execute(
        f"SELECT id, title, directory, time_updated FROM {table} "
        "WHERE parent_id IS NULL AND time_archived IS NULL "
        "ORDER BY time_updated DESC"
    )
    for session_id, title, directory, updated in rows:
        if found >= _MAX_HISTORY_ENTRIES:
            break
        if str(session_id) in seen:
            continue
        directory = str(directory or "")
        if cwd and not _same_dir(directory, cwd):
            continue
        title = str(title or "").strip()
        if not title or _OPENCODE_UNTITLED.match(title):
            title = (
                _opencode2_first_prompt(connection, str(session_id))
                if v2
                else _opencode_first_prompt_cached(connection, str(session_id))
            )
        if not title:
            continue
        seen.add(str(session_id))
        found += 1
        try:
            modified = float(updated or 0) / 1000.0
        except (TypeError, ValueError):
            modified = 0.0
        entries.append(
            HistoryEntry(
                backend=BACKEND_OPENCODE,
                session_id=str(session_id),
                title=make_title(title),
                # opencode's transcript is a row set, not a file, so the
                # session id is what identifies it and the path is only
                # here so the picker has something to show.
                path=str(_opencode_db()),
                modified=modified,
                cwd=directory,
                folder=_folder_name(directory),
            )
        )


def _opencode2_turns(connection: "sqlite3.Connection", session_id: str) -> List[HistoryTurn]:
    """An opencode 2 conversation's turns, from ``session_message`` and ``session_part``.

    A person's message is a ``user`` row whose ``text`` is the whole message
    (attached files listed by ``name``); an answer is an ``assistant`` row
    whose words are the ``text`` parts in its own ``content`` list, or in
    ``session_part`` for a version that kept them there. Everything else -- reasoning, tools,
    compaction summaries, idle markers -- is working, not conversation.
    """
    turns: List[HistoryTurn] = []
    answers: dict[str, list[str]] = {}
    for message_id, data in connection.execute(
        "SELECT message_id, data FROM session_part WHERE session_id = ? AND type = 'text' "
        "ORDER BY message_id, ordinal LIMIT ?",
        (session_id, _MAX_TRANSCRIPT_PARTS),
    ):
        try:
            part = json.loads(data)
        except ValueError:
            continue
        text = str(part.get("text") or "").strip() if isinstance(part, dict) else ""
        if text:
            answers.setdefault(str(message_id), []).append(text)
    for message_id, kind, data in connection.execute(
        "SELECT id, type, data FROM session_message WHERE session_id = ? "
        "AND type IN ('user', 'assistant') ORDER BY seq",
        (session_id,),
    ):
        try:
            record = json.loads(data)
        except ValueError:
            record = None
        if not isinstance(record, dict):
            record = {}
        if kind == "assistant":
            content = record.get("content")
            texts = [
                str(part.get("text") or "").strip()
                for part in (content if isinstance(content, list) else [])
                if isinstance(part, dict) and part.get("type") == "text"
            ]
            for text in texts if any(texts) else answers.get(str(message_id), []):
                if not text:
                    continue
                if not turns:
                    turns.append(HistoryTurn())
                turns[-1].response = _append(turns[-1].response, text)
            continue
        files = [
            str(item.get("name") or "").strip()
            for item in record.get("files") or []
            if isinstance(item, dict) and str(item.get("name") or "").strip()
        ]
        prompt = _with_attached(clean_user_text(str(record.get("text") or "")), files)
        if prompt:
            turns.append(HistoryTurn(prompt=prompt))
    return turns


def _opencode_turns(entry: HistoryEntry) -> List[HistoryTurn]:
    connection = _opencode_connect()
    if connection is None:
        return []
    try:
        if "session_v2" in _opencode_tables(connection):
            try:
                v2 = connection.execute(
                    "SELECT 1 FROM session_v2 WHERE id = ?", (entry.session_id,)
                ).fetchone()
                if v2:
                    turns = _opencode2_turns(connection, entry.session_id)
                    # A conversation opencode 2 took over from opencode 1 may
                    # still have its words only in opencode 1's tables.
                    if turns or "message" not in _opencode_tables(connection):
                        return turns
            except sqlite3.Error:
                return []
        return _opencode1_turns(connection, entry)
    finally:
        connection.close()


def _opencode1_turns(connection: "sqlite3.Connection", entry: HistoryEntry) -> List[HistoryTurn]:
    """An opencode 1 conversation's turns, from its ``message`` and ``part`` rows."""
    turns: List[HistoryTurn] = []
    try:
        roles = {}
        for message_id, data in connection.execute(
            "SELECT id, data FROM message WHERE session_id = ? ORDER BY time_created",
            (entry.session_id,),
        ):
            try:
                record = json.loads(data)
            except ValueError:
                continue
            if isinstance(record, dict):
                roles[str(message_id)] = str(record.get("role") or "")
        # File names per user message, in first-seen order. A file part can
        # arrive before or after its message's text, so the names are gathered
        # first and the turns folded second; a message of bare files still
        # reads back as a turn, the way a paths-in-text backend replays one.
        names: dict[str, list[str]] = {}
        texts: list[tuple[str, str, str]] = []
        for message_id, data in connection.execute(
            "SELECT message_id, data FROM part WHERE session_id = ? ORDER BY time_created LIMIT ?",
            (entry.session_id, _MAX_TRANSCRIPT_PARTS),
        ):
            role = roles.get(str(message_id))
            if role not in ("user", "assistant"):
                continue
            try:
                part = json.loads(data)
            except ValueError:
                continue
            if not isinstance(part, dict):
                continue
            if part.get("type") == "file" and role == "user":
                name = str(part.get("filename") or "").strip()
                if name:
                    names.setdefault(str(message_id), []).append(name)
                continue
            # Reasoning is opencode thinking aloud, and tool calls are its
            # working; neither is part of the conversation being replayed.
            if part.get("type") != "text":
                continue
            text = str(part.get("text") or "").strip()
            if text:
                texts.append((str(message_id), role, text))
        mentioned: set[str] = set()
        for message_id, role, text in texts:
            if role == "user":
                cleaned = clean_user_text(text)
                cleaned = _with_attached(cleaned, names.get(message_id, []))
                mentioned.add(message_id)
                if cleaned:
                    turns.append(HistoryTurn(prompt=cleaned))
                continue
            if not turns:
                turns.append(HistoryTurn())
            turns[-1].response = _append(turns[-1].response, text)
        for message_id, files in names.items():
            if message_id not in mentioned and files:
                turns.append(HistoryTurn(prompt=_with_attached("", files)))
    except sqlite3.Error:
        return turns
    return turns


# ----- Public API -----


def _antigravity_entries(cwd: Optional[str]) -> list[HistoryEntry]:
    from google_worker import read_antigravity_history

    sessions, _ = read_antigravity_history()
    entries = []
    for session in sessions:
        if not isinstance(session, dict) or not session.get("sessionId"):
            continue
        folder = str(session.get("cwd") or "")
        if cwd and not _same_dir(folder, cwd):
            continue
        try:
            modified = datetime.fromisoformat(
                str(session.get("updatedAt")).replace("Z", "+00:00")
            ).timestamp()
        except (ValueError, OverflowError, OSError):
            modified = 0.0
        entries.append(
            HistoryEntry(
                BACKEND_ANTIGRAVITY,
                str(session["sessionId"]),
                make_title(str(session.get("title") or session["sessionId"])),
                "",
                modified,
                cwd=folder,
                folder=_folder_name(folder) if folder else "",
            )
        )
    return entries


def _antigravity_turns(entry: HistoryEntry) -> list[HistoryTurn]:
    from google_worker import read_antigravity_history

    _, chunks = read_antigravity_history(entry.session_id, entry.cwd)
    turns: list[HistoryTurn] = []
    for user, text in chunks:
        if not turns or (user and turns[-1].response):
            turns.append(HistoryTurn())
        if user:
            turns[-1].prompt += text
        else:
            turns[-1].response += text
    return turns


_LISTERS: dict[str, Callable[[Optional[str]], List[HistoryEntry]]] = {
    BACKEND_ANTIGRAVITY: _antigravity_entries,
    BACKEND_CLAUDE: _claude_entries,
    BACKEND_CODEX: _codex_entries,
    BACKEND_FREEBUFF: _freebuff_all_entries,
    BACKEND_OPENCODE: _opencode_entries,
    BACKEND_HERMES: _hermes_entries,
    BACKEND_MUSE: _muse_entries,
    BACKEND_MUSEAI: _museai_entries,
    BACKEND_COMMANDCODE: partial(_jsonl_entries, _COMMANDCODE),
    BACKEND_COPILOT: partial(_jsonl_entries, _COPILOT),
}

# Readers are given the whole entry rather than its path, because opencode and
# Hermes each keep every conversation in one database: what identifies their
# transcript is the session id, not a file of its own.
_READERS: dict[str, Callable[[HistoryEntry], List[HistoryTurn]]] = {
    BACKEND_ANTIGRAVITY: _antigravity_turns,
    BACKEND_CLAUDE: partial(_jsonl_turns, _CLAUDE),
    BACKEND_CODEX: _codex_turns,
    BACKEND_FREEBUFF: _freebuff_any_turns,
    BACKEND_OPENCODE: _opencode_turns,
    BACKEND_HERMES: _hermes_turns,
    BACKEND_MUSE: _muse_turns,
    BACKEND_MUSEAI: _museai_turns,
    BACKEND_COMMANDCODE: partial(_jsonl_turns, _COMMANDCODE),
    BACKEND_COPILOT: partial(_jsonl_turns, _COPILOT),
}


def list_history(
    backend: Optional[str] = None,
    cwd: Optional[str] = None,
    limit: int = 300,
) -> List[HistoryEntry]:
    """Past conversations, newest first.

    ``backend`` limits the list to one provider; ``None`` returns them all.
    ``cwd`` limits it to conversations that ran in that directory; ``None``
    returns every directory. ``limit`` caps how many are returned, after
    sorting, so a machine with years of history still opens the picker fast.
    """
    if backend is None:
        backends = list(BACKEND_IDS)
    else:
        backends = [normalize_backend(backend)]

    entries: List[HistoryEntry] = []

    def load(lister: Callable[[Optional[str]], List[HistoryEntry]]) -> List[HistoryEntry]:
        try:
            return lister(cwd)
        except Exception:
            # One provider's damaged file must not hide every other provider's history.
            logging.getLogger(__name__).exception("Could not list past conversations")
            return []

    listers = [_LISTERS[name] for name in backends if name in _LISTERS]
    if len(listers) == 1:
        entries.extend(load(listers[0]))
    elif listers:
        with ThreadPoolExecutor(max_workers=min(4, len(listers))) as executor:
            for result in executor.map(load, listers):
                entries.extend(result)
    entries.sort(key=lambda entry: entry.modified, reverse=True)
    return entries[: max(0, limit)]


def load_turns(entry: HistoryEntry) -> List[HistoryTurn]:
    """Read one past conversation back as prompt-and-response turns.

    Turns with neither a prompt nor an answer are dropped, so an aborted run
    does not leave an empty response in the list.
    """
    backend = normalize_backend(entry.backend)
    reader = _READERS.get(backend)
    if reader is None:
        return []
    # opencode's and Hermes' path is the database every conversation shares, so
    # its size is no measure of this one -- and on a machine that has used
    # Hermes for a while the shared store passes this limit, which would hide
    # every conversation at once. Both cap themselves, in rows, while reading.
    # Codex also reads a shared database first. Its rollout may be hundreds of
    # megabytes of tool output even when the messages in the database are small.
    # Let its reader apply the file guard only if it needs the rollout fallback.
    # Claude Code keeps every image and request it sent in the transcript, so a
    # few hours of screenshots pass the limit around a short conversation. It is
    # read a line at a time, on a worker thread.
    if (
        backend not in (BACKEND_OPENCODE, BACKEND_HERMES, BACKEND_CODEX, BACKEND_CLAUDE)
        and entry.resumable
    ):
        try:
            path = Path(entry.path)
            if path.is_file() and path.stat().st_size > _MAX_TRANSCRIPT_BYTES:
                return []
        except OSError:
            # A path this process cannot look at is not a conversation too big
            # to read. A reader that cannot open its file says so
            # below.
            pass
    try:
        turns = reader(entry)
    except OSError:
        return []
    return [turn for turn in turns if turn.prompt.strip() or turn.response.strip()]


def restore_tasks(entry: HistoryEntry) -> TaskList:
    """The task list a past conversation left, replayed from its transcript.

    Claude Code's task tools (tool_use, then the tool_result that gives
    TaskCreate its id) and Copilot's update_todo checklists. Other backends
    give an empty list. Reads the whole transcript, so call it on a worker.
    """
    tasks = TaskList()
    backend = normalize_backend(entry.backend)
    if backend not in (BACKEND_CLAUDE, BACKEND_COPILOT):
        return tasks
    calls: dict[str, tuple[str, dict]] = {}
    for record in _iter_jsonl(Path(entry.path)):
        if backend == BACKEND_COPILOT:
            data = record.get("data")
            if record.get("type") == "tool.execution_start" and isinstance(data, dict):
                arguments = data.get("arguments")
                if data.get("toolName") == "update_todo" and isinstance(arguments, dict):
                    tasks.apply_checklist(arguments.get("todos"))
            continue
        message = record.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        for block in content if isinstance(content, list) else ():
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use" and block.get("name") in CLAUDE_TASK_TOOLS:
                params = block.get("input")
                calls[str(block.get("id"))] = (
                    str(block["name"]),
                    params if isinstance(params, dict) else {},
                )
            elif block.get("type") == "tool_result" and not block.get("is_error"):
                call = calls.pop(str(block.get("tool_use_id")), None)
                if call is not None:
                    result = _content_text(block.get("content"), ("text",))
                    if isinstance(block.get("content"), str):
                        result = block["content"]
                    tasks.apply_claude(call[0], call[1], result)
    return tasks


def message_time(timestamp: float, mode: str) -> str:
    if not timestamp or mode == "off":
        return ""
    if mode == "relative":
        return ", " + describe_age(timestamp)
    stamp = datetime.fromtimestamp(timestamp)
    return stamp.strftime(
        ", %H:%M" if stamp.date() == datetime.now().date() else ", %Y-%m-%d %H:%M"
    )


def describe_age(modified: float, now: Optional[float] = None) -> str:
    """When a conversation was last touched, said the way a person would.

    Spoken by a screen reader, so it avoids clock arithmetic the listener would
    have to do: "12 minutes ago" rather than a timestamp, and a real date only
    once the relative form stops being useful.
    """
    if not modified:
        return tr("unknown")
    now = time.time() if now is None else now
    seconds = now - modified
    if seconds < 60:
        return tr("just now")
    minutes = int(seconds // 60)
    if minutes < 60:
        return tr("1 minute ago") if minutes == 1 else tr("{count} minutes ago", count=minutes)
    hours = int(seconds // 3600)
    if hours < 24:
        return tr("1 hour ago") if hours == 1 else tr("{count} hours ago", count=hours)
    days = int(seconds // 86400)
    if days == 1:
        return tr("yesterday")
    if days < 7:
        return tr("{count} days ago", count=days)
    return time.strftime("%d %B %Y", time.localtime(modified))
