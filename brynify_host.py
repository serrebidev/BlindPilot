"""Listening for Brynify requests and answering them from this computer.

One thread long-polls the account inbox, dispatches each action to the
backend (the window, through an adapter that marshals calls onto the GUI
thread), and replies. A watch whose answer would be "nothing changed"
waits instead of replying at once: the controller asked to be held, and
re-asking it in a tight loop is how accounts get rate-limited. Held
watches are re-checked every inbox tick and answered the moment their
conversation changes, or when their wait runs out.

Backend errors are the reply's error, word for word: they must
already be sentences a person can act on. They travel in English, and the
controller looks them up in its own language.

Copyright (c) 2026 BlindPilot contributors.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import base64
import binascii
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional, Protocol

import remote_protocol as rp
from brynify import BrynifyClient
from remote_protocol import HostView
from localization import tr

_UPLOAD_ID = re.compile(r"^[A-Za-z0-9]{16,64}$")


class HostBackend(Protocol):
    """What the host needs from the window. Conversation ids are strings."""

    def conversations(self) -> list[dict]:
        """Each: id, title, folder, running, and whatever list shows."""
        ...

    def view(self, conversation: str) -> tuple[Optional[HostView], Optional[str]]:
        """The conversation's view, or (None, error) when there is none."""
        ...

    def send(
        self, conversation: str, text: str, attachments: list[tuple[str, bytes]]
    ) -> tuple[bool, bool, str]:
        """Queue/send a message. (sent, queued, error)."""
        ...

    def stop(self, conversation: str) -> bool: ...

    def answer(self, conversation: str, payload: dict) -> str:
        """Answer the waiting prompt. "" when answered, else why not."""
        ...

    def message_text(self, conversation: str, message_id: int) -> Optional[str]: ...

    def new_conversation(self, data: dict) -> tuple[Optional[str], str]:
        """(new id, error)."""
        ...

    def models(self, data: dict) -> dict: ...

    def set_conversation(self, conversation: str, data: dict) -> str: ...

    def edit_conversation(self, conversation: str, data: dict) -> str: ...

    def delete_conversation(self, conversation: str) -> bool: ...

    def account(self, conversation: str) -> dict: ...

    def assistant_name(self, conversation: str, message_id: int) -> str: ...


class _HeldWatch:
    __slots__ = ("request_id", "conversation", "frm", "deadline")

    def __init__(
        self, request_id: str, conversation: str, frm: rp.WatchFrom, deadline: float
    ) -> None:
        self.request_id = request_id
        self.conversation = conversation
        self.frm = frm
        self.deadline = deadline


class BrynifyHost:
    """The listening side. Start it on a worker thread; stop() ends it."""

    def __init__(
        self,
        client: BrynifyClient,
        backend: HostBackend,
        upload_dir: Path,
        on_status: Optional[Callable[[str], None]] = None,
        device_name: str = "this computer",
    ) -> None:
        self._client = client
        self._backend = backend
        self._upload_dir = upload_dir
        self._on_status = on_status
        self._device_name = device_name
        self._cancel = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._held: list[_HeldWatch] = []

    # -- lifecycle ------------------------------------------------------------

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._cancel.clear()
        self._thread = threading.Thread(target=self._run, name="brynify-host", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._cancel.set()

    def join(self, timeout: Optional[float] = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def is_alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _status(self, text: str) -> None:
        if self._on_status is not None:
            try:
                self._on_status(text)
            except Exception:
                pass

    # -- the loop ---------------------------------------------------------------

    def _run(self) -> None:
        self._upload_dir.mkdir(parents=True, exist_ok=True)
        self._status(tr("Listening as {device_name}", device_name=self._device_name))
        while not self._cancel.is_set():
            self._tick_held()
            wait = 1 if self._held else 20
            result = self._client.inbox(wait, cancel=self._cancel)
            if self._cancel.is_set():
                break
            if not result.ok:
                if result.signed_out:
                    self._status(tr("BlindPilot remote sign-in expired. Sign in again to listen."))
                    return
                # A dropped connection is not fatal: wait a breath and retry.
                self._cancel.wait(3)
                continue
            requests = result.data.get("requests") if isinstance(result.data, dict) else None
            if isinstance(requests, list):
                for request in requests:
                    if self._cancel.is_set():
                        break
                    if isinstance(request, dict):
                        self._dispatch(request)
        self._status(tr("Not listening"))

    def _tick_held(self) -> None:
        if not self._held:
            return
        still: list[_HeldWatch] = []
        for held in self._held:
            try:
                view, error = self._backend.view(held.conversation)
                if error is not None or view is None:
                    self._reply_error(
                        held.request_id, error or "That conversation is not open here."
                    )
                    continue
                reply = self._watch_reply(held.conversation, view.as_of(), held.frm)
            except Exception as exc:
                # As in _dispatch: one bad watch must not end the listening thread.
                self._reply_error(held.request_id, f"This BlindPilot could not do that: {exc}")
                continue
            if self._is_quiet(reply, held.frm) and time.monotonic() < held.deadline:
                still.append(held)
                continue
            self._client.reply(held.request_id, reply, cancel=self._cancel)
        self._held = still

    def _watch_reply(self, conversation: str, view: HostView, frm: rp.WatchFrom) -> dict:
        return rp.build_watch_reply(
            view, frm, lambda mid: self._backend.assistant_name(conversation, mid)
        )

    @staticmethod
    def _is_quiet(reply: dict, frm: rp.WatchFrom) -> bool:
        """A watch reply that says nothing changed (so the watch waits)."""
        if reply.get("rev") != frm.rev:
            return False
        if reply.get("prompt") and reply.get("promptRound") != frm.prompt_round:
            return False
        for key in ("messages", "text", "details", "error", "outcome"):
            if reply.get(key):
                return False
        return True

    # -- replies -------------------------------------------------------------------

    def _reply_error(self, request_id: str, error: str) -> None:
        self._client.reply(request_id, {}, ok=False, error=error, cancel=self._cancel)

    def _refuse_unless(self, request_id: str, access: str, action: str) -> bool:
        if rp.allowed(access, action):
            return True
        self._reply_error(
            request_id,
            "That is not allowed from here. On "
            + self._device_name
            + ", share this computer as Control to change things from another computer.",
        )
        return False

    # -- dispatch ---------------------------------------------------------------------

    def _dispatch(self, request: dict) -> None:
        request_id = str(request.get("id") or "")
        action = str(request.get("action") or "")
        data = request.get("data")
        data = data if isinstance(data, dict) else {}
        access = str(request.get("access") or "owner") or "owner"
        if not self._refuse_unless(request_id, access, action):
            return
        handlers = {
            rp.ACTION_LIST: self._do_list,
            rp.ACTION_WATCH: self._do_watch,
            rp.ACTION_SEND: self._do_send,
            rp.ACTION_STOP: self._do_stop,
            rp.ACTION_ANSWER: self._do_answer,
            rp.ACTION_MESSAGE: self._do_message,
            rp.ACTION_NEW: self._do_new,
            rp.ACTION_MODELS: self._do_models,
            rp.ACTION_SET: self._do_set,
            rp.ACTION_EDIT: self._do_edit,
            rp.ACTION_UPLOAD: self._do_upload,
            rp.ACTION_DELETE: self._do_delete,
            rp.ACTION_ACCOUNT: self._do_account,
        }
        handler = handlers.get(action)
        if handler is None:
            self._reply_error(request_id, "This BlindPilot does not know that request.")
            return
        try:
            handler(request_id, access, data)
        except Exception as exc:  # a backend fault must not kill listening
            self._reply_error(request_id, f"This BlindPilot could not do that: {exc}")

    # -- one action each -------------------------------------------------------------

    def _do_list(self, request_id: str, _access: str, _data: dict) -> None:
        self._client.reply(
            request_id,
            {"protocol": rp.PROTOCOL, "conversations": self._backend.conversations()},
            cancel=self._cancel,
        )

    def _view_or_refuse(self, request_id: str, conversation: str) -> Optional[HostView]:
        if not conversation:
            self._reply_error(request_id, "Say which conversation.")
            return None
        view, error = self._backend.view(conversation)
        if view is None:
            self._reply_error(request_id, error or "That conversation is not open here.")
            return None
        return view.as_of()

    def _do_watch(self, request_id: str, _access: str, data: dict) -> None:
        conversation = str(data.get("conversation") or "")
        view = self._view_or_refuse(request_id, conversation)
        if view is None:
            return
        frm = rp.WatchFrom.from_json(data.get("from"))
        wait = data.get("wait")
        wait = wait if isinstance(wait, int) and not isinstance(wait, bool) else 0
        wait = max(0, min(wait, rp.WATCH_HOLD_SEC))
        reply = self._watch_reply(conversation, view, frm)
        if wait and self._is_quiet(reply, frm):
            self._held.append(_HeldWatch(request_id, conversation, frm, time.monotonic() + wait))
            return
        self._client.reply(request_id, reply, cancel=self._cancel)

    def _do_send(self, request_id: str, _access: str, data: dict) -> None:
        conversation = str(data.get("conversation") or "")
        text = str(data.get("text") or "")
        attachments: list[tuple[str, bytes]] = []
        used: list[Path] = []
        entries = data.get("attachments")
        if isinstance(entries, list):
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                path = self._upload_path(str(entry.get("upload") or ""))
                name = str(entry.get("name") or "file")
                if path is None or not path.is_file():
                    self._reply_error(
                        request_id,
                        "A file for this message did not arrive; send it again.",
                    )
                    return
                if len(attachments) >= 5 or path.stat().st_size > rp.MAX_UPLOAD:
                    self._reply_error(request_id, "Send at most five files of up to 20 MB each.")
                    return
                attachments.append((name, path.read_bytes()))
                used.append(path)
        sent, queued, error = self._backend.send(conversation, text, attachments)
        for path in used:
            path.unlink(missing_ok=True)
        if not sent:
            self._reply_error(request_id, error or "The message could not be sent.")
            return
        self._client.reply(request_id, {"sent": True, "queued": queued}, cancel=self._cancel)

    def _do_stop(self, request_id: str, _access: str, data: dict) -> None:
        conversation = str(data.get("conversation") or "")
        stopped = self._backend.stop(conversation)
        self._client.reply(request_id, {"stopped": stopped}, cancel=self._cancel)

    def _do_answer(self, request_id: str, _access: str, data: dict) -> None:
        conversation = str(data.get("conversation") or "")
        error = self._backend.answer(conversation, data)
        if error:
            self._reply_error(request_id, error)
            return
        self._client.reply(request_id, {"answered": True}, cancel=self._cancel)

    def _do_message(self, request_id: str, _access: str, data: dict) -> None:
        conversation = str(data.get("conversation") or "")
        message_id = data.get("id")
        message_id = message_id if isinstance(message_id, int) else 0
        offset = data.get("offset")
        offset = offset if isinstance(offset, int) else 0
        text = self._backend.message_text(conversation, message_id)
        if text is None:
            self._reply_error(request_id, "That message is not in this conversation.")
            return
        piece, next_offset, more = rp.text_chunk(text, max(0, offset))
        self._client.reply(
            request_id,
            {"id": message_id, "text": piece, "offset": next_offset, "more": more},
            cancel=self._cancel,
        )

    def _do_new(self, request_id: str, _access: str, data: dict) -> None:
        conversation_id, error = self._backend.new_conversation(data)
        if conversation_id is None:
            self._reply_error(request_id, error or "A new conversation could not be started.")
            return
        payload: dict[str, Any] = {"conversation": conversation_id, "protocol": rp.PROTOCOL}
        view, _error = self._backend.view(conversation_id)
        if view is not None:
            payload["watch"] = rp.build_watch_reply(view.as_of(), rp.WatchFrom())
        self._client.reply(request_id, payload, cancel=self._cancel)

    def _do_models(self, request_id: str, _access: str, data: dict) -> None:
        self._client.reply(request_id, self._backend.models(data), cancel=self._cancel)

    def _do_set(self, request_id: str, _access: str, data: dict) -> None:
        conversation = str(data.get("conversation") or "")
        error = self._backend.set_conversation(conversation, data)
        if error:
            self._reply_error(request_id, error)
            return
        view, _error = self._backend.view(conversation)
        reply: dict[str, Any] = {"set": True}
        if view is not None:
            reply["watch"] = rp.build_watch_reply(view.as_of(), rp.WatchFrom())
        self._client.reply(request_id, reply, cancel=self._cancel)

    def _do_edit(self, request_id: str, _access: str, data: dict) -> None:
        conversation = str(data.get("conversation") or "")
        error = self._backend.edit_conversation(conversation, data)
        if error:
            self._reply_error(request_id, error)
            return
        view, _error = self._backend.view(conversation)
        reply: dict[str, Any] = {"edited": True}
        if view is not None:
            reply["watch"] = rp.build_watch_reply(view.as_of(), rp.WatchFrom())
        self._client.reply(request_id, reply, cancel=self._cancel)

    def _do_delete(self, request_id: str, _access: str, data: dict) -> None:
        conversation = str(data.get("conversation") or "")
        deleted = self._backend.delete_conversation(conversation)
        self._client.reply(request_id, {"deleted": deleted}, cancel=self._cancel)

    def _do_account(self, request_id: str, _access: str, data: dict) -> None:
        conversation = str(data.get("conversation") or "")
        self._client.reply(request_id, self._backend.account(conversation), cancel=self._cancel)

    # -- uploads -----------------------------------------------------------------------

    def _upload_path(self, upload_id: str) -> Optional[Path]:
        if not _UPLOAD_ID.match(upload_id):
            return None
        self._upload_dir.mkdir(parents=True, exist_ok=True)
        return self._upload_dir / upload_id

    def _do_upload(self, request_id: str, _access: str, data: dict) -> None:
        path = self._upload_path(str(data.get("upload") or ""))
        if path is None:
            self._reply_error(request_id, "That is not a file being sent.")
            return
        try:
            piece = base64.b64decode(str(data.get("data") or ""), validate=False)
        except (ValueError, binascii.Error):
            self._reply_error(request_id, "That file piece did not arrive intact.")
            return
        offset = data.get("offset")
        offset = offset if isinstance(offset, int) and offset > 0 else 0
        size = data.get("size")
        size = size if isinstance(size, int) and size > 0 else 0
        have = path.stat().st_size if path.exists() else 0
        if offset == 0:
            have = 0
        if offset != have:
            self._reply_error(
                request_id,
                f"Send that file again from where it stopped ({have} bytes received).",
            )
            return
        if size > rp.MAX_UPLOAD or have + len(piece) > rp.MAX_UPLOAD:
            self._reply_error(request_id, "Files must be at most 20 MB each.")
            return
        if size and have + len(piece) > size:
            self._reply_error(request_id, "That file is not the size it said it was.")
            return
        if offset == 0:
            path.write_bytes(piece)
        else:
            with path.open("ab") as handle:
                handle.write(piece)
        self._client.reply(request_id, {"received": path.stat().st_size}, cancel=self._cancel)
