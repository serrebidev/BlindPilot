"""Remote sessions over Brynify: what the two sides say to each other.

One computer (the host) listens for Brynify requests; another (the
controller) asks, through the account both are signed in to (brynify.py):

  list     its conversations
  watch    one conversation: what changed since what the controller has
           (new messages, the response streaming in, a question or
           permission prompt waiting, session details)
  send     a message, as if typed there
  stop     the response
  answer   a question or permission prompt waiting there
  message  one message's whole text, a piece at a time (watch cuts long ones)
  new      a new conversation there
  models   its backends, and one backend's models and efforts
  set      change a conversation: name, pinned, model, effort, permission
           mode, system prompt
  edit     delete messages from a point, edit and resend, regenerate, compact
  upload   a file for the next message, a piece at a time
  delete   a conversation
  account  the account and credits of a conversation's backend

Every answer stays under Brynify's 64 KB reply budget: long messages are
cut in watch replies and fetched whole through ``message`` pieces.
Requests from another account carry its access: "view" may only list,
watch and read whole messages; "control" and the computer's own account
("owner") may do everything.

Modelled on FastChat's remote protocol (masonasons/FastChat, src/core/
remote.h and remote.cpp): same action shapes, same budgets, same watch
state machine, with BlindPilot's message and question shapes in place of
FastChat's. No wx and no network here: pure functions over dicts, so the
host and the controller in this file's consumers stay testable alone.

Copyright (c) 2026 BlindPilot contributors.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

import questions

PROTOCOL = 1

ACTION_LIST = "blindpilot.list"
ACTION_WATCH = "blindpilot.watch"
ACTION_SEND = "blindpilot.send"
ACTION_STOP = "blindpilot.stop"
ACTION_ANSWER = "blindpilot.answer"
ACTION_MESSAGE = "blindpilot.message"
ACTION_NEW = "blindpilot.new"
ACTION_MODELS = "blindpilot.models"
ACTION_SET = "blindpilot.set"
ACTION_EDIT = "blindpilot.edit"
ACTION_UPLOAD = "blindpilot.upload"
ACTION_DELETE = "blindpilot.delete"
ACTION_ACCOUNT = "blindpilot.account"

_VIEW_ONLY_ACTIONS = frozenset({ACTION_LIST, ACTION_WATCH, ACTION_MESSAGE})

REPLY_BUDGET = 48 * 1024  # a reply's JSON, bytes
CONTENT_CAP = 12 * 1024  # a message's text in a watch reply, bytes
TOOL_CONTENT_CAP = 3 * 1024  # a tool row's text
REASONING_CAP = 4 * 1024
STREAM_CAP = 16 * 1024  # the response streaming in, per reply
CHUNK = 40 * 1024  # a whole message's text, per piece
WATCH_HOLD_SEC = 20  # a watch with nothing new waits this long
ASK_TIMEOUT_SEC = 30  # how long a controller waits for an answer
UPLOAD_PIECE = 36 * 1024  # a file's bytes per upload piece (base64 -> 48 KB)
MAX_UPLOAD = 20 * 1024 * 1024  # the largest file sent to another computer


def allowed(access: str, action: str) -> bool:
    """Whether ``access`` ("owner", "control", "view") may do ``action``."""
    if access in ("owner", "control"):
        return True
    return access == "view" and action in _VIEW_ONLY_ACTIONS


def _cut(text: str, cap: Optional[int]) -> tuple[str, bool]:
    """Text cut to at most ``cap`` UTF-8 bytes, never mid-character."""
    if cap is None:
        return text, False
    encoded = text.encode("utf-8", "replace")
    if len(encoded) <= cap:
        return text, False
    return encoded[:cap].decode("utf-8", "ignore"), True


def _json_str(payload: Any, key: str, fallback: str = "") -> str:
    if isinstance(payload, dict):
        value = payload.get(key)
        if isinstance(value, str):
            return value
    return fallback


def _json_bool(payload: Any, key: str, fallback: bool = False) -> bool:
    if isinstance(payload, dict):
        value = payload.get(key)
        if isinstance(value, bool):
            return value
    return fallback


def _json_int(payload: Any, key: str, fallback: int = 0) -> int:
    if isinstance(payload, dict):
        value = payload.get(key)
        if isinstance(value, bool):
            return fallback
        if isinstance(value, int):
            return value
        if isinstance(value, float):
            return int(value)
    return fallback


def _json_list(payload: Any, key: str) -> list:
    if isinstance(payload, dict):
        value = payload.get(key)
        if isinstance(value, list):
            return value
    return []


# -- messages ---------------------------------------------------------------------
#
# A message is a plain dict on both sides so a stand-in backend needs no
# BlindPilot types. The host produces them; the controller consumes the
# same shape back:
#
#   {"id": int, "role": "user"|"assistant"|"system"|"tool"|...,
#    "content": str, "reasoning": str, "name": str (tool name),
#    "state": "done"|"error"|"running", "questions": [[answers...]],
#    "cut": bool (content was cut for the reply budget)}
#
# ids are per conversation, from 1, in order, never reused.


def message_to_json(message: dict, assistant_name: str = "", full: bool = False) -> dict:
    """One message as a reply carries it, cut to its budget."""
    role = str(message.get("role") or "")
    cap = None if full else TOOL_CONTENT_CAP if role == "tool" else CONTENT_CAP
    content, cut = _cut(str(message.get("content") or ""), cap)
    reasoning, reasoning_cut = _cut(
        str(message.get("reasoning") or ""), None if full else REASONING_CAP
    )
    out: dict[str, Any] = {
        "id": _json_int(message, "id"),
        "role": role,
        "content": content,
        "reasoning": reasoning,
        "cut": cut or reasoning_cut,
    }
    name = str(message.get("name") or "")
    if name:
        out["name"] = name
    state = str(message.get("state") or "")
    if state:
        out["state"] = state
    answers = message.get("questions")
    if isinstance(answers, list) and answers:
        out["questions"] = answers
    if role == "assistant" and assistant_name:
        out["name"] = assistant_name
    return out


def message_from_json(payload: Any) -> dict:
    """One message as a controller reads it back, defaults filled."""
    return {
        "id": _json_int(payload, "id"),
        "role": _json_str(payload, "role"),
        "content": _json_str(payload, "content"),
        "reasoning": _json_str(payload, "reasoning"),
        "name": _json_str(payload, "name"),
        "state": _json_str(payload, "state"),
        "questions": _json_list(payload, "questions"),
        "cut": _json_bool(payload, "cut"),
    }


def questions_to_json(items: list[questions.Question]) -> list[dict]:
    """Pending questions as a watch reply carries them."""
    out: list[dict] = []
    for item in items:
        entry: dict[str, Any] = {
            "question": item.question,
            "header": item.header,
            "multiSelect": item.multi_select,
            "options": [
                {
                    "label": option.label,
                    "description": option.description,
                    "preview": option.preview,
                }
                for option in item.options
            ],
        }
        if item.id:
            entry["id"] = item.id
        out.append(entry)
    return out


def questions_from_json(payload: Any) -> list[questions.Question]:
    """Pending questions as the controller reads them back."""
    out: list[questions.Question] = []
    for entry in _json_list(payload, "questions"):
        if not isinstance(entry, dict):
            continue
        options = tuple(
            questions.QuestionOption(
                label=_json_str(option, "label"),
                description=_json_str(option, "description"),
                preview=_json_str(option, "preview"),
            )
            for option in _json_list(entry, "options")
            if isinstance(option, dict)
        )
        out.append(
            questions.Question(
                question=_json_str(entry, "question"),
                header=_json_str(entry, "header"),
                options=options,
                multi_select=_json_bool(entry, "multiSelect"),
                id=_json_str(entry, "id"),
            )
        )
    return out


def text_chunk(text: str, offset: int) -> tuple[str, int, bool]:
    """One piece of a whole message's text: (piece, next offset, more?).

    The offset is in UTF-8 bytes, which is how the far side counts too. A
    piece never ends mid-character: an incomplete trailing sequence is
    left for the next piece, because the receiver concatenates pieces.
    """
    encoded = text.encode("utf-8", "replace")
    offset = max(0, min(offset, len(encoded)))
    piece = encoded[offset : offset + CHUNK].decode("utf-8", "ignore")
    next_offset = offset + len(piece.encode("utf-8"))
    return piece, next_offset, next_offset < len(encoded)


# -- one conversation as the host sees it -------------------------------------------


@dataclass
class HostView:
    """One conversation, the way a watch reply describes it.

    The GUI adapter fills this from the live window on every request.
    ``stream`` is the text still arriving, whole (the reply cuts and the
    controller asks for the tail again); ``prompt``/``details`` are the
    question or permission dialog waiting, as remote_protocol dicts.
    """

    rev: str = ""
    title: str = ""
    folder: str = ""
    messages: list[dict] = field(default_factory=list)
    model: str = ""
    provider: str = ""
    provider_kind: str = ""
    status_bar: list[str] = field(default_factory=list)
    running: bool = False
    status: str = ""
    running_tool: str = ""
    turn: int = 0
    generation: int = 0
    stream_name: str = ""
    text: str = ""
    reasoning: str = ""
    prompt: Optional[dict] = None
    prompt_round: int = 1  # which prompt of this conversation's it is
    details: Optional[dict] = None
    outcome: str = ""
    error: str = ""

    def as_of(self) -> "HostView":
        """This view with rev computed from its contents, ready to differ."""
        self.rev = view_rev(self)
        return self


def view_rev(view: HostView) -> str:
    """A hash of everything a watch reply carries, so a controller can
    tell "nothing changed" from "something changed" in one string."""
    digest = hashlib.sha256()

    def put(text: str) -> None:
        digest.update(text.encode("utf-8", "replace"))
        digest.update(b"\0")

    put(view.title)
    put(view.folder)
    put(view.model)
    put(view.provider)
    put(view.provider_kind)
    put(str(view.turn))
    put(str(len(view.messages)))
    for bar in view.status_bar:
        put(bar)
    put("1" if view.running else "0")
    put(view.status)
    put(view.running_tool)
    put(view.stream_name)
    put(view.text)
    put(view.reasoning)
    # A prompt appearing or being answered changes the view even when the
    # conversation itself has not moved: the controller clears its prompt
    # off the back of a changed rev.
    put(json.dumps(view.prompt, sort_keys=True, ensure_ascii=False) if view.prompt else "")
    put(str(view.prompt_round) if view.prompt else "")
    put(json.dumps(view.details, sort_keys=True, ensure_ascii=False) if view.details else "")
    for message in view.messages[-3:]:
        put(str(message.get("content") or ""))
    return digest.hexdigest()[:16]


def history_mark(messages: list[dict]) -> str:
    """A hash of whole messages, so one edited or regenerated in place is
    noticed even though the count is the same."""
    digest = hashlib.sha256()
    for message in messages:
        for key in ("role", "content"):
            digest.update(str(message.get(key) or "").encode("utf-8", "replace"))
            digest.update(b"\0")
    return digest.hexdigest()[:16]


@dataclass
class WatchFrom:
    """What a controller already has: the previous reply's state."""

    rev: str = ""
    messages: int = 0  # how many messages it has
    stream: int = 0  # bytes of the streaming text it has (UTF-8)
    prompt_round: int = 0
    history: str = ""  # the reply's ``history``; "" from an older controller

    def to_json(self) -> dict:
        return {
            "rev": self.rev,
            "messages": self.messages,
            "stream": self.stream,
            "promptRound": self.prompt_round,
            "history": self.history,
        }

    @staticmethod
    def from_json(payload: Any) -> "WatchFrom":
        return WatchFrom(
            rev=_json_str(payload, "rev"),
            messages=max(0, _json_int(payload, "messages")),
            stream=max(0, _json_int(payload, "stream")),
            prompt_round=max(0, _json_int(payload, "promptRound")),
            history=_json_str(payload, "history"),
        )


def build_watch_reply(
    view: HostView,
    frm: WatchFrom,
    name_of: Optional[Callable[[int], str]] = None,
) -> dict:
    """What changed since ``frm``, as one watch reply (the host side).

    ``name_of`` names the assistant message at an id, for rows that carry
    the model's name instead of a generic one. Everything is budgeted:
    the whole reply stays under REPLY_BUDGET, messages first (they replace
    the stream), then the streaming tail, and ``hasMore`` says the rest
    arrives on the next watch -- which the caller sends at once when it
    sees the flag, so a big conversation opens in a burst of replies the
    controller stitches together without being told to.
    """
    reply: dict[str, Any] = {"protocol": PROTOCOL, "rev": view.rev}
    budget = REPLY_BUDGET

    def room(key: str, value: Any) -> bool:
        # The JSON a reply carries, roughly: controllers reject anything
        # over the server's 64 KB, and escaping can double a char's cost,
        # so count bytes of the encoded text, not characters.
        cost = len(json.dumps(value, ensure_ascii=False).encode("utf-8")) + len(key) + 16
        return cost <= budget

    def spend(key: str, value: Any) -> None:
        nonlocal budget
        budget -= len(json.dumps(value, ensure_ascii=False).encode("utf-8")) + len(key) + 16

    same = frm.rev and frm.rev == view.rev
    if not same:
        reply["title"] = view.title
        reply["folder"] = view.folder
        reply["model"] = view.model
        reply["provider"] = view.provider
        reply["providerKind"] = view.provider_kind
        reply["statusBar"] = list(view.status_bar)
        reply["turn"] = view.turn
        reply["generation"] = view.generation
        reply["outcome"] = view.outcome
        reply["error"] = view.error
        for key in (
            "title",
            "folder",
            "model",
            "provider",
            "providerKind",
            "statusBar",
            "turn",
            "generation",
            "outcome",
            "error",
        ):
            spend(key, reply[key])

    messages: list[dict] = []
    has_more = False
    sent = frm.messages
    if sent > len(view.messages) or (
        frm.history and frm.history != history_mark(view.messages[:sent])
    ):
        sent = 0
    index = sent
    while index < len(view.messages):
        name = name_of(view.messages[index].get("id", 0)) if name_of else ""
        entry = message_to_json(view.messages[index], name)
        if index > sent and not room("messages", entry):
            has_more = True
            break
        messages.append(entry)
        spend("messages", entry)
        index += 1
    if index < len(view.messages):
        has_more = True
    if messages or len(view.messages) < frm.messages:
        reply["messages"] = messages
        reply["messageCount"] = len(view.messages)
        reply["messagesFrom"] = sent
    reply["history"] = history_mark(view.messages[:index])

    text = view.text
    reasoning = view.reasoning
    caught_up = frm.stream == len(text.encode("utf-8"))
    if not same or not caught_up:
        if not messages:
            if caught_up and not reasoning:
                reply["running"] = view.running
                reply["status"] = view.status
                reply["runningTool"] = view.running_tool
            elif room("text", text):
                reply["text"] = text
                spend("text", text)
                if not room("reasoning", reasoning):
                    reasoning, _ = _cut(reasoning, REASONING_CAP)
                reply["reasoning"] = reasoning
                reply["streamName"] = view.stream_name
                reply["running"] = view.running
                reply["status"] = view.status
                reply["runningTool"] = view.running_tool
                spend("reasoning", reasoning)
            else:
                # ``frm.stream`` counts UTF-8 bytes, so the tail is cut in
                # bytes; a character split by the cut stays for the next
                # piece, because the offset advances by whole characters.
                encoded = text.encode("utf-8", "replace")
                start = min(frm.stream, len(encoded))
                piece = encoded[start : start + STREAM_CAP].decode("utf-8", "ignore")
                reply["text"] = piece
                reply["stream"] = start + len(piece.encode("utf-8"))
                reply["streamName"] = view.stream_name
                reply["running"] = view.running
                reply["status"] = view.status
                reply["runningTool"] = view.running_tool
                has_more = has_more or reply["stream"] < len(encoded)
        else:
            reply["running"] = view.running
            reply["status"] = view.status
            reply["runningTool"] = view.running_tool
    elif view.running or view.text or view.reasoning:
        reply["running"] = view.running
        reply["status"] = view.status
        reply["runningTool"] = view.running_tool

    if view.prompt is not None and room("prompt", view.prompt):
        reply["prompt"] = view.prompt
        reply["promptRound"] = view.prompt_round
        spend("prompt", view.prompt)
    if view.details is not None and room("details", view.details):
        reply["details"] = view.details
        spend("details", view.details)
    reply["hasMore"] = has_more
    return reply
