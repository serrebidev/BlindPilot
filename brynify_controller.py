"""A controller's view of one conversation on another computer.

This is the receiving half of remote_protocol: watch replies are merged
into a local model a window (or the Android app, which mirrors this logic)
can show. The merge rules are the protocol's contract:

* ``messages`` in a reply are the next slice after what the host was told
  the controller has, or all of them again when the conversation shrank or
  an earlier message changed; ``messagesFrom`` is where the slice starts;
  ``messageCount`` is the host's total, so the two stitch without gaps.
* A streaming response arrives either whole (``text`` replaces the local
  stream) or as a byte-counted tail (``stream`` offset: keep the local
  prefix of that many UTF-8 bytes, append the piece). A message that
  lands replaces the stream: the answer is in the list now.
* ``prompt``/``details`` are present on every reply while one waits, and
  absent once it is answered; ``promptRound`` changes each time so a
  window can tell a re-asked prompt from the same one still waiting.

No wx, no network: callers fetch replies however they like and hand them
to apply_watch. ``next_from`` is what the next watch sends back.

Copyright (c) 2026 BlindPilot contributors.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

import remote_protocol as rp


def _slice_bytes(text: str, count: int) -> str:
    """The first ``count`` UTF-8 bytes of text, whole characters only."""
    encoded = text.encode("utf-8", "replace")
    return encoded[:count].decode("utf-8", "ignore")


@dataclass
class RemoteConversation:
    """One conversation, as this computer sees it through watch replies."""

    conversation_id: str = ""
    title: str = ""
    folder: str = ""
    model: str = ""
    provider: str = ""
    provider_kind: str = ""
    status_bar: list[str] = field(default_factory=list)
    turn: int = 0
    generation: int = 0
    outcome: str = ""
    error: str = ""
    messages: list[dict] = field(default_factory=list)
    stream_text: str = ""
    stream_reasoning: str = ""
    running: bool = False
    status: str = ""
    running_tool: str = ""
    prompt: Optional[dict] = None
    prompt_round: int = 0
    details: Optional[dict] = None
    _watch: rp.WatchFrom = field(default_factory=rp.WatchFrom)

    def next_from(self) -> rp.WatchFrom:
        """What the next watch sends: everything this view already has."""
        return rp.WatchFrom(
            rev=self._watch.rev,
            messages=len(self.messages),
            stream=self._watch.stream,
            prompt_round=self._watch.prompt_round,
            history=self._watch.history,
        )

    def apply_watch(self, reply: Any) -> None:
        """Merge one watch reply into this view."""
        if not isinstance(reply, dict):
            return
        changed = str(reply.get("rev") or "") != self._watch.rev
        if changed:
            for key, attr in (
                ("title", "title"),
                ("folder", "folder"),
                ("model", "model"),
                ("provider", "provider"),
                ("providerKind", "provider_kind"),
                ("statusBar", "status_bar"),
                ("turn", "turn"),
                ("generation", "generation"),
                ("outcome", "outcome"),
                ("error", "error"),
            ):
                if key in reply:
                    setattr(self, attr, reply[key])
            if "prompt" not in reply:
                self.prompt = None
            if "details" not in reply:
                self.details = None
        self._apply_messages(reply)
        self._watch.history = str(reply.get("history") or "")
        self._apply_stream(reply)
        if "running" in reply:
            self.running = bool(reply["running"])
        if "status" in reply:
            self.status = str(reply["status"])
        if "runningTool" in reply:
            self.running_tool = str(reply["runningTool"])
        if isinstance(reply.get("prompt"), dict):
            self.prompt = reply["prompt"]
            if isinstance(reply.get("promptRound"), int):
                self.prompt_round = reply["promptRound"]
        if isinstance(reply.get("details"), dict):
            self.details = reply["details"]
        self._watch.rev = str(reply.get("rev") or self._watch.rev)
        self._watch.prompt_round = self.prompt_round

    def _apply_messages(self, reply: dict) -> None:
        incoming = reply.get("messages")
        if not isinstance(incoming, list):
            return
        fresh = [rp.message_from_json(entry) for entry in incoming]
        count = reply.get("messageCount")
        count = count if isinstance(count, int) else len(self.messages) + len(fresh)
        start = reply.get("messagesFrom")
        if isinstance(start, int) and start >= 0:
            self.messages = self.messages[:start] + fresh
        elif count < len(self.messages) or count <= len(fresh):
            self.messages = fresh
        else:
            keep = count - len(fresh)
            self.messages = self.messages[:keep] + fresh
        # The answer is in the list now; the stream was its preview.
        if fresh:
            self.stream_text = ""
            self.stream_reasoning = ""
            self._watch.stream = 0

    def _apply_stream(self, reply: dict) -> None:
        if not isinstance(reply.get("text"), str):
            return
        if isinstance(reply.get("stream"), int):
            # A tail: keep our prefix of that many bytes, append the piece.
            # The reply's stream is the next absolute offset, not a length.
            self.stream_text = _slice_bytes(self.stream_text, reply["stream"]) + reply["text"]
            self._watch.stream = reply["stream"]
            return
        self.stream_text = reply["text"]
        if isinstance(reply.get("reasoning"), str):
            self.stream_reasoning = reply["reasoning"]
        self._watch.stream = len(self.stream_text.encode("utf-8"))


def parse_conversations(reply: Any) -> list[dict]:
    """The conversations of a list reply, as plain dicts."""
    if not isinstance(reply, dict):
        return []
    entries = reply.get("conversations")
    if not isinstance(entries, list):
        return []
    out: list[dict] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        out.append(
            {
                "id": str(entry.get("id") or ""),
                "title": str(entry.get("title") or ""),
                "folder": str(entry.get("folder") or ""),
                "running": bool(entry.get("running")),
            }
        )
    return [entry for entry in out if entry["id"]]


def parse_devices(result_data: Any) -> list[dict]:
    """Device dicts from a Brynify devices/gate reply's data section."""
    if not isinstance(result_data, dict):
        return []
    entries = result_data.get("devices")
    if not isinstance(entries, list):
        return []
    out: list[dict] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        device_id = str(entry.get("device_id") or "")
        if not device_id:
            continue
        out.append(
            {
                "id": device_id,
                "name": str(entry.get("name") or device_id),
                "platform": str(entry.get("platform") or ""),
                "online": bool(entry.get("online")),
                "this_device": bool(entry.get("this_device")),
                "shared": bool(entry.get("shared")),
                "owner": str(entry.get("owner") or ""),
                "access": str(entry.get("access") or ""),
            }
        )
    return out
