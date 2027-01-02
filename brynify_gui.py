"""BlindPilot's Brynify remote sessions: the host adapter and the windows.

The host side (BrynifyHost in brynify_host.py) runs on a worker thread and
needs the window's conversation state, which lives on the GUI thread. The
adapter here marshals every call across with the same CallAfter-and-wait
pattern the question and permission dialogs use, and the time limit is
generous because a dialog may be part of the answer.

Conversations are the open session tabs. Each is given an id ("c1", "c2",
...) the first time it is seen and keeps it until it closes, so a message
never lands in a different tab because another one closed.

The windows: sign-in, devices and sharing, and a controller window for
driving another computer's BlindPilot from this one. Network work happens
on threads and lands back through CallAfter; no callback here waits on
anything slower than a repaint.

Copyright (c) 2026 BlindPilot contributors.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import base64
import contextlib
import mimetypes
import uuid
import itertools
import shutil
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

import wx

from localization import tr

import remote_protocol as rp
from brynify import BrynifyClient, BrynifyResult, remote_error
from remote_protocol import HostView

PAD_DIALOG = 12
_GUI_TIMEOUT = 60
# Shared by every listener of this run: turning Listen off and on again must
# not hand an old id to a different tab.
_SERIALS = itertools.count(1)


class _GuiFailed(Exception):
    pass


@contextlib.contextmanager
def _borrowed_prompt(panel: Any, text: str, files: list[str]) -> Iterator[None]:
    """Send from a tab's own prompt, then give back what was being written there."""
    draft, draft_files = panel.prompt.GetValue(), list(panel._attachments)
    panel.prompt.SetValue(text)
    panel._attachments = files
    try:
        yield
    finally:
        panel.prompt.SetValue(draft)
        panel._attachments = draft_files


class BrynifyGuiBackend:
    """HostBackend over the frame's session tabs (see brynify_host)."""

    def __init__(
        self, frame: Any, staging_dir: Path, share_chats: Callable[[], bool] = lambda: False
    ) -> None:
        self._share_chats = share_chats
        self._chat_database: Any = None
        self._frame = frame
        self._staging = staging_dir
        self._panels: dict[str, Any] = {}
        self._staging.mkdir(parents=True, exist_ok=True)
        # Files staged for messages that were never sent do not pile up.
        for stale in self._staging.iterdir():
            if stale.is_dir():
                shutil.rmtree(stale, ignore_errors=True)
            else:
                stale.unlink(missing_ok=True)

    # -- GUI-thread marshal ---------------------------------------------------

    def _call_gui(self, fn: Callable[[], Any], timeout: float = _GUI_TIMEOUT) -> Any:
        done = threading.Event()
        held: dict[str, Any] = {}

        def run() -> None:
            try:
                held["value"] = fn()
            except Exception as exc:  # surfaced below, not swallowed
                held["error"] = exc
            finally:
                done.set()

        wx.CallAfter(run)
        deadline = time.monotonic() + timeout
        while not done.wait(0.2):
            if time.monotonic() > deadline:
                raise _GuiFailed("BlindPilot did not answer in time.")
            try:
                alive = bool(self._frame)
            except Exception:
                alive = False
            if not alive:
                raise _GuiFailed("BlindPilot is closing.")
        if "error" in held:
            raise _GuiFailed(str(held["error"]))
        return held.get("value")

    def _panels_now(self) -> dict[str, Any]:
        """GUI thread: conversation id -> panel, in tab order."""
        notebook = self._frame.notebook
        panels: dict[str, Any] = {}
        for index in range(notebook.GetPageCount()):
            page = notebook.GetPage(index)
            if page.__class__.__name__ != "SessionPanel":
                continue
            if not getattr(page, "_remote_id", ""):
                page._remote_id = f"c{next(_SERIALS)}"
            panels[page._remote_id] = page
        self._panels = panels
        return panels

    def _panel_for(self, conversation_id: str) -> Any:
        panels = self._panels_now()
        panel = panels.get(conversation_id)
        if panel is None:
            raise _GuiFailed("That conversation is not open here.")
        return panel

    # -- conversations ----------------------------------------------------------

    def _chat_db(self) -> Any:
        if self._chat_database is None:
            from chat_integration import Database, database_path

            self._chat_database = Database(database_path())
        return self._chat_database

    def _chat_id(self, conversation: str) -> int:
        value = conversation.removeprefix("chat-")
        if (
            not conversation.startswith("chat-")
            or not self._share_chats()
            or not value.isascii()
            or not value.isdecimal()
            or len(value) > 18
        ):
            raise _GuiFailed("That chat is unavailable.")
        return int(value)

    def _open_chats(self) -> dict[int, Any]:
        book = getattr(self._frame, "chat_book", None)
        if book is None:
            return {}
        chats = {}
        for index in range(book.GetPageCount()):
            page = book.GetPage(index)
            key = page.current_conversation_id
            if key is not None and (key not in chats or page.generating):
                chats[key] = page
        return chats

    def _chat_view(self, conversation: str) -> HostView:
        key = self._chat_id(conversation)
        db = self._chat_db()
        chat = db.get_conversation(key)
        if not chat:
            raise _GuiFailed("That chat is unavailable.")
        messages = db.list_messages(key, include_attachments=False)

        def live() -> tuple[bool, str, str]:
            page = self._open_chats().get(key)
            if page and page.generating:
                return True, page.assistant_buffer, page.assistant_reasoning
            return False, "", ""

        running, text, reasoning = self._call_gui(live)
        self._chat_id(conversation)
        return HostView(
            title=chat.title,
            model=chat.model,
            provider_kind="chat",
            running=running,
            text=text,
            reasoning=reasoning,
            stream_name=chat.model,
            turn=len(messages),
            generation=len(messages),
            messages=[{"id": m.id, "role": m.role, "content": m.content} for m in messages],
        )

    def _send_chat(
        self, conversation: str, text: str, attachments: list[tuple[str, bytes]]
    ) -> tuple[bool, bool, str]:
        from accessible_ai.models import MessageAttachment

        files = [
            MessageAttachment(
                filename=Path(name).name,
                data=data,
                mime_type=mimetypes.guess_type(name)[0] or "application/octet-stream",
            )
            for name, data in attachments
        ]
        key = self._chat_id(conversation)
        db = self._chat_db()
        chat = db.get_conversation(key)
        if not chat or not chat.account_id or not chat.model or not text.strip():
            raise _GuiFailed("Choose a saved chat with an account and model and type a message.")
        account = db.get_account(chat.account_id)
        if not account:
            raise _GuiFailed("The saved Chat account is unavailable.")
        profile = db.get_profile(chat.profile_id) if chat.profile_id else None
        messages = db.list_messages(key)
        models = db.get_cached_models(chat.account_id)

        def send() -> None:
            self._chat_id(conversation)
            page = self._open_chats().get(key)
            if not page:
                if self._frame.chat_book is None:
                    page = self._frame._ensure_chat_panel(background=True)
                else:
                    page = self._frame._add_chat_tab(background=True)
                page._show_conversation(chat, profile, messages, models, background=True)
            if page.generating or page._recovery_busy or page.closing:
                raise _GuiFailed("Wait for this chat to finish.")
            computer = page._computer_sessions.get(key)
            if computer and not computer.stopped.is_set():
                raise _GuiFailed("End local computer use before sending remotely.")
            selected = page.selected_account()
            if (
                not selected
                or selected.id != account.id
                or page.model_combo.GetStringSelection() != chat.model
            ):
                raise _GuiFailed("The open chat no longer matches its saved account and model.")
            page._send_message(account, chat.model, text, queued=True, remote_files=files)

        self._call_gui(send)
        return True, False, ""

    def conversations(self) -> list[dict]:
        def work() -> list[dict]:
            out: list[dict] = []
            for cid, panel in self._panels_now().items():
                out.append(
                    {
                        "id": cid,
                        "title": self._title_of(panel),
                        "folder": panel.cwd,
                        "running": bool(panel._run_in_progress()),
                    }
                )
            return out

        try:
            entries = self._call_gui(work)
            if self._share_chats():
                running = self._call_gui(
                    lambda: {k for k, p in self._open_chats().items() if p.generating}
                )
                chats = self._chat_db().list_conversations()
                if self._share_chats():
                    entries.extend(
                        {
                            "id": f"chat-{c.id}",
                            "title": f"Chat: {c.title}",
                            "folder": "",
                            "running": c.id in running,
                        }
                        for c in chats
                    )
            return entries
        except _GuiFailed:
            return []

    def _title_of(self, panel: Any) -> str:
        notebook = self._frame.notebook
        for index in range(notebook.GetPageCount()):
            if notebook.GetPage(index) is panel:
                try:
                    text = notebook.GetPageText(index).strip()
                except Exception:
                    text = ""
                if text:
                    return text
                break
        messages = self._messages_of(panel)
        if messages:
            return str(messages[0][0].get("content") or "")[:80] or panel.cwd
        return panel.cwd

    def _messages_of(self, panel: Any) -> list[tuple[dict, int]]:
        """(message dict, turn index) per message, ids assigned in order."""
        out: list[tuple[dict, int]] = []
        next_id = 0
        turns = list(panel._turns)
        for index, turn in enumerate(turns):
            if turn.prompt.strip():
                next_id += 1
                out.append(
                    (
                        {"id": next_id, "role": "user", "content": turn.prompt},
                        index,
                    )
                )
            # An answer still arriving is the stream, not a message: a watch
            # never sends the same message twice, so an empty one stays empty.
            if turn.response.strip():
                next_id += 1
                out.append(
                    (
                        {
                            "id": next_id,
                            "role": "assistant",
                            "content": turn.response,
                        },
                        index,
                    )
                )
        return out

    def view(self, conversation: str) -> tuple[Optional[HostView], Optional[str]]:
        def work() -> HostView:
            panel = self._panel_for(conversation)
            running = bool(panel._run_in_progress())
            prompt: Optional[dict] = None
            if getattr(panel, "_question_dialog", None) is not None and panel._remote_questions:
                prompt = {
                    "kind": "question",
                    "questions": rp.questions_to_json(list(panel._remote_questions)),
                }
            elif (
                getattr(panel, "_permission_dialog", None) is not None and panel._remote_permission
            ):
                prompt = {"kind": "permission", **panel._remote_permission}
            return HostView(
                title=self._title_of(panel),
                folder=panel.cwd,
                messages=[message for message, _index in self._messages_of(panel)],
                model=str(getattr(panel, "model", "") or ""),
                provider=str(panel.selected_backend()),
                provider_kind="agent",
                status_bar=[str(panel.last_status)] if panel.last_status else [],
                running=running,
                status=str(panel.last_status or ""),
                turn=len(panel._turns),
                generation=int(getattr(panel, "_claude_generation", 0) or 0),
                stream_name=str(panel.selected_backend()),
                text=str(getattr(panel, "_streamed_assistant", "") or "") if running else "",
                reasoning=str(getattr(panel, "_streamed_reasoning", "") or ""),
                prompt=prompt,
                prompt_round=int(getattr(panel, "_remote_prompt_round", 1)),
            )

        try:
            if conversation.startswith("chat-"):
                return self._chat_view(conversation), None
            return self._call_gui(work), None
        except _GuiFailed as exc:
            return None, str(exc)

    def assistant_name(self, conversation: str, _message_id: int) -> str:
        # The host loop calls this per message on its own thread; the model
        # name is read off the panel without a GUI round trip per row. It
        # can lag a model change by one watch, which only renames a row.
        panel = self._panels.get(conversation)
        if panel is None:
            return ""
        return str(getattr(panel, "model", "") or panel.selected_backend())

    # -- acting -------------------------------------------------------------------

    def send(
        self, conversation: str, text: str, attachments: list[tuple[str, bytes]]
    ) -> tuple[bool, bool, str]:
        if conversation.startswith("chat-"):
            try:
                return self._send_chat(conversation, text, attachments)
            except _GuiFailed as exc:
                return False, False, str(exc)
        # Stage attachment bytes on disk first: workers take file paths,
        # and they read them during the turn, or later when it is queued. Each
        # message has a folder of its own; the constructor clears them.
        staged: list[str] = []
        folder = Path(tempfile.mkdtemp(dir=self._staging)) if attachments else self._staging
        for number, (name, data) in enumerate(attachments):
            safe = Path(name).name or "file"
            path = folder / f"{number}-{safe}"
            path.write_bytes(data)
            staged.append(str(path))

        def work() -> tuple[bool, bool]:
            panel = self._panel_for(conversation)
            was_running = bool(panel._run_in_progress())
            waiting = len(getattr(panel, "_pending_messages", []))
            with _borrowed_prompt(panel, text, staged):
                panel.send_now()
                if was_running:
                    sent = len(getattr(panel, "_pending_messages", [])) > waiting
                else:
                    sent = panel._worker is not None
            return sent, was_running

        try:
            sent, queued = self._call_gui(work)
        except _GuiFailed as exc:
            return False, False, str(exc)
        if not sent:
            return False, False, "The message could not be sent from that conversation."
        return True, queued, ""

    def stop(self, conversation: str) -> bool:
        def work() -> bool:
            if conversation.startswith("chat-"):
                page = self._open_chats().get(self._chat_id(conversation))
                if page and page.generating:
                    page.on_stop(None)
                    return True
                return False
            panel = self._panel_for(conversation)
            if panel._run_in_progress():
                panel._on_stop()
                return True
            return False

        try:
            return bool(self._call_gui(work))
        except _GuiFailed:
            return False

    def answer(self, conversation: str, payload: dict) -> str:
        def work() -> str:
            panel = self._panel_for(conversation)
            return self._answer_on_gui(panel, payload)

        try:
            return str(self._call_gui(work))
        except _GuiFailed as exc:
            return str(exc)

    def _answer_on_gui(self, panel: Any, payload: dict) -> str:
        question_dialog = getattr(panel, "_question_dialog", None)
        if question_dialog is not None:
            groups = payload.get("answers")
            if not isinstance(groups, list) or not all(
                isinstance(group, list) and all(isinstance(a, str) for a in group)
                for group in groups
            ):
                return "Send the answers as a list, one list per question."
            if not question_dialog.apply_remote_answers(groups):
                return "Those answers do not fit the question waiting here."
            if not question_dialog._answered():
                return "That answer is incomplete. Nothing was sent."
            question_dialog.EndModal(wx.ID_OK)
            return ""
        permission_dialog = getattr(panel, "_permission_dialog", None)
        info = getattr(panel, "_remote_permission", None) or {}
        if permission_dialog is not None:
            return self._answer_permission_on_gui(panel, permission_dialog, info, payload)
        return "Nothing is waiting for an answer in that conversation."

    def _answer_permission_on_gui(self, panel, dlg, info, payload) -> str:
        import blindpilot_app

        permission_dialog = blindpilot_app.PermissionDialog
        choice = str(payload.get("choice") or "")
        reason = str(payload.get("reason") or "")
        plan = bool(info.get("plan"))
        if plan:
            mapping = {
                "approve": permission_dialog.APPROVE_EDITS,
                "approve_edits": permission_dialog.APPROVE_EDITS,
                "approve_ask": permission_dialog.APPROVE_ASK,
                "hold": permission_dialog.HOLD,
                "deny": permission_dialog.DENY,
            }
            if str(info.get("backend") or "") == "codex":
                mapping["approve_fresh"] = permission_dialog.APPROVE_FRESH
        else:
            mapping = {
                "allow": permission_dialog.ALLOW,
                "deny": permission_dialog.DENY,
            }
            if info.get("offer_session"):
                mapping["allow_session"] = permission_dialog.ALLOW_SESSION
            if info.get("always"):
                mapping["always"] = permission_dialog.ALWAYS
        selected = mapping.get(choice)
        if selected is None:
            return "That choice is not one of the choices waiting here."
        if reason:
            dlg._reason.SetValue(reason)
        dlg.EndModal(selected)
        return ""

    def message_text(self, conversation: str, message_id: int) -> Optional[str]:
        if conversation.startswith("chat-"):
            view, _ = self.view(conversation)
            return (
                next((m["content"] for m in view.messages if m["id"] == message_id), None)
                if view
                else None
            )

        def work() -> Optional[str]:
            panel = self._panel_for(conversation)
            for message, _index in self._messages_of(panel):
                if message["id"] == message_id:
                    return str(message.get("content") or "")
            return None

        try:
            return self._call_gui(work)
        except _GuiFailed:
            return None

    # -- creating and changing conversations -------------------------------------------

    def new_conversation(self, data: dict) -> tuple[Optional[str], str]:
        if data.get("kind") == "chat":
            from accessible_ai.models import Conversation

            if not self._share_chats():
                return None, "Chat sharing is off on that computer."
            db = self._chat_db()
            account = db.default_account()
            if not account or not account.default_model:
                return None, "Choose a default Chat account and model on that computer first."
            chat = Conversation(
                title=str(data.get("title") or "").strip() or "New conversation",
                account_id=account.id,
                model=account.default_model,
            )
            return f"chat-{db.create_conversation(chat)}", ""

        def work() -> str:
            folder = str(data.get("folder") or "").strip()
            if not folder:
                folder = str(getattr(self._frame, "_projects_folder", "") or "")
            if not folder:
                raise _GuiFailed("Say which folder on this computer to work in.")
            Path(folder).mkdir(parents=True, exist_ok=True)
            title = str(data.get("title") or "").strip()
            panel = self._frame._add_session(folder, session_title=title, activate=False)
            model = str(data.get("model") or "")
            effort = str(data.get("effort") or "")
            if model or effort:
                panel.set_model(model or panel.model, effort or panel.effort)
            for cid, known in self._panels_now().items():
                if known is panel:
                    return cid
            return ""

        try:
            new_id = str(self._call_gui(work))
        except _GuiFailed as exc:
            return None, str(exc)
        if not new_id:
            return None, "The new conversation could not be started."
        return new_id, ""

    def models(self, data: dict) -> dict:
        conversation = str(data.get("conversation") or "")

        def work() -> dict:
            from agent_backends import BACKENDS, backend_label

            backends = [
                {"id": backend_id, "label": backend_label(backend_id)} for backend_id in BACKENDS
            ]
            payload: dict[str, Any] = {"backends": backends}
            if conversation:
                panel = self._panel_for(conversation)
                payload["backend"] = str(panel.selected_backend())
                payload["model"] = str(getattr(panel, "model", "") or "")
                payload["effort"] = str(getattr(panel, "effort", "") or "")
                payload["mode"] = str(getattr(panel, "mode", "") or "")
            return payload

        try:
            return self._call_gui(work)
        except _GuiFailed as exc:
            return {"error": str(exc)}

    def set_conversation(self, conversation: str, data: dict) -> str:
        if conversation.startswith("chat-"):
            try:
                key = self._chat_id(conversation)
                db = self._chat_db()
                if not db.get_conversation(key):
                    return "That chat is unavailable."
                name = str(data.get("name") or "").strip()
                if name:
                    db.rename_conversation(key, name)
                elif isinstance(data.get("pinned"), bool):
                    db.pin_conversation(key, data["pinned"])
                else:
                    return "Choose Rename, Pin or Unpin for a saved chat."
                return ""
            except _GuiFailed as exc:
                return str(exc)

        def work() -> str:
            panel = self._panel_for(conversation)
            if "systemPrompt" in data:
                return "Changing the system prompt from another computer is not available yet."
            name = str(data.get("name") or "").strip()
            if name:
                notebook = self._frame.notebook
                for index in range(notebook.GetPageCount()):
                    if notebook.GetPage(index) is panel:
                        notebook.SetPageText(index, name)
                        break
                panel._session_title = name
            model = str(data.get("model") or "")
            effort = str(data.get("effort") or "")
            if model or effort:
                panel.set_model(model or panel.model, effort or panel.effort)
            mode = str(data.get("mode") or "")
            if mode:
                panel._set_mode(mode)
            return ""

        try:
            return str(self._call_gui(work))
        except _GuiFailed as exc:
            return str(exc)

    def edit_conversation(self, conversation: str, data: dict) -> str:
        def work() -> str:
            panel = self._panel_for(conversation)
            if panel._run_in_progress():
                return "Wait for the response in that conversation to finish first."
            op = str(data.get("op") or "")
            if op == "compact":
                from agent_backends import compaction_request

                if not compaction_request(panel.selected_backend()) or not panel._session_id:
                    return "This session cannot be compacted."
                with _borrowed_prompt(panel, "", []):
                    panel.compact_conversation()
                return ""
            turns = list(panel._turns)
            if op == "regenerate":
                if not turns:
                    return "There is nothing to redo in that conversation."
                panel.truncate_turns(len(turns) - 1)
                with _borrowed_prompt(panel, turns[-1].prompt, list(turns[-1].attachments)):
                    panel.send_now()
                return ""
            message_id = data.get("id")
            message_id = message_id if isinstance(message_id, int) else 0
            # The turn that message belongs to, by the same numbering view uses.
            target: Optional[int] = None
            for message, turn_index in self._messages_of(panel):
                if message["id"] == message_id:
                    target = turn_index
                    break
            if target is None:
                return "That message is not in this conversation."
            if op == "delete_from":
                panel.truncate_turns(target)
                return ""
            if op == "edit_resend":
                text = str(data.get("text") or "")
                panel.truncate_turns(target)
                with _borrowed_prompt(panel, text, list(turns[target].attachments)):
                    panel.send_now()
                return ""
            return "This BlindPilot does not know that edit."

        try:
            return str(self._call_gui(work))
        except _GuiFailed as exc:
            return str(exc)

    def delete_conversation(self, conversation: str) -> bool:
        def work() -> bool:
            notebook = self._frame.notebook
            if notebook.GetPageCount() <= 1:
                return False
            panel = self._panel_for(conversation)
            for index in range(notebook.GetPageCount()):
                if notebook.GetPage(index) is panel:
                    panel.cancel_worker(wait=False)
                    notebook.DeletePage(index)
                    self._frame._follow_tab_backend()
                    return True
            return False

        try:
            return bool(self._call_gui(work))
        except _GuiFailed:
            return False

    def account(self, conversation: str) -> dict:
        def work() -> dict:
            if not conversation:
                return {"error": "Say which conversation."}
            panel = self._panel_for(conversation)
            return {
                "backend": str(panel.selected_backend()),
                "model": str(getattr(panel, "model", "") or ""),
                "effort": str(getattr(panel, "effort", "") or ""),
                "session": str(getattr(panel, "_session_id", "") or ""),
            }

        try:
            return self._call_gui(work)
        except _GuiFailed as exc:
            return {"error": str(exc)}


def _default_device_name() -> str:
    import socket

    return socket.gethostname() or "this computer"


def _conversation_title(entry: dict) -> str:
    """Only the host's Chat prefix is a label. The title itself is user text."""
    title = entry["title"]
    if entry["id"].startswith("chat-") and title.startswith("Chat: "):
        return tr("Chat: {title}", title=title.removeprefix("Chat: "))
    return title


def _access_name(access: str) -> str:
    """ "view" or "control", as the server names it, in the person's language."""
    return tr("control") if access == "control" else tr(access or "view")


def _staging_dir() -> Path:
    return Path(tempfile.gettempdir()) / "blindpilot-remote-uploads"


class BrynifyService:
    """Owns the client, the host listener, and the controller window.

    Settings are the frame's config "brynify" section, loaded and saved
    through the callbacks the frame supplies, so this file never learns
    where the config lives.
    """

    def __init__(
        self,
        frame: Any,
        load_settings: Callable[[], dict],
        save_settings: Callable[[dict], bool],
        announce: Callable[[str], None],
        app_version: str,
    ) -> None:
        self._frame = frame
        self._load = load_settings
        self._save = save_settings
        self._announce = announce
        self._app_version = app_version
        self._client: Optional[BrynifyClient] = None
        self._share_chats = self.settings().get("share_chats") is True
        self._host: Any = None
        self._window: Optional["RemoteWindow"] = None

    def settings(self) -> dict:
        return dict(self._load() or {})

    def _store(self, **changes: Any) -> None:
        section = self.settings()
        section.update(changes)
        self._save(section)

    def client(self) -> BrynifyClient:
        """The client for the saved sign-in (built once per sign-in state)."""
        section = self.settings()
        token = str(section.get("token") or "")
        device_id = str(section.get("device_id") or "")
        if (
            self._client is None
            or self._client.token != token
            or self._client.device_id != device_id
        ):
            self._client = BrynifyClient(token=token, device_id=device_id)
        return self._client

    def announce(self, text: str) -> None:
        wx.CallAfter(self._announce, text)

    # -- listening ---------------------------------------------------------------

    def listening(self) -> bool:
        return self._host is not None and self._host.is_alive()

    def start_host(self) -> str:
        section = self.settings()
        if not section.get("token"):
            return tr("Sign in to BlindPilot remote first (BlindPilot remote menu, Sign in).")
        if not section.get("device_id"):
            return tr("Register this computer first (BlindPilot remote menu, Devices and sharing).")
        if self.listening():
            return tr("Already listening as {device_label}.", device_label=self._device_label())
        from brynify_host import BrynifyHost

        client = self.client()
        backend = BrynifyGuiBackend(
            self._frame,
            _staging_dir(),
            lambda: self._share_chats and self._client is client and self._host is host,
        )
        self._host = host = BrynifyHost(
            client,
            backend,
            _staging_dir(),
            on_status=lambda text: wx.CallAfter(self._announce, text),
            device_name=self._device_label(),
        )
        self._host.start()
        self._store(listen=True)
        return tr(
            "Listening for BlindPilot remote requests as {device_label}.",
            device_label=self._device_label(),
        )

    def stop_host(self) -> str:
        if self._host is not None:
            # Not joined: its long poll can take 20 seconds to come back.
            self._host.stop()
            self._host = None
        self._store(listen=False)
        return tr("Stopped listening for BlindPilot remote requests.")

    def maybe_start_host(self) -> None:
        """At launch: resume listening when the saved setting says so."""
        if self.settings().get("listen"):
            self.announce(self.start_host())

    def stop_host_quietly(self) -> None:
        if self._host is not None:
            self._host.stop()
            self._host = None
        if self._window is not None:
            try:
                self._window.close_from_app()
            except Exception:
                pass
            self._window = None

    def _device_label(self) -> str:
        return str(self.settings().get("device_name") or "") or _default_device_name()

    # -- dialogs -------------------------------------------------------------------

    def show_sign_in(self) -> None:
        dlg = _SignInDialog(self._frame)
        try:
            if dlg.ShowModal() != wx.ID_OK:
                return
            user, password = dlg.credentials()
        finally:
            dlg.Destroy()

        def work() -> None:
            client = self.client()
            result = client.login(user, password)
            if result.ok:
                # The token on the client that just logged in, read before
                # any client() rebuild: client() compares against the
                # saved (still empty) token and would hand back a fresh
                # signed-out client here, storing "" after a good login.
                self._share_chats = False
                self._store(token=client.token, username=user, share_chats=False)
                self._client = None
                message = tr(
                    "Signed in to BlindPilot remote as {user}. Open Devices and sharing to register this computer.",
                    user=user,
                )
            else:
                message = tr("Sign-in failed. {error}", error=result.error)
            wx.CallAfter(self._announce, message)

        threading.Thread(target=work, name="brynify-login", daemon=True).start()

    def show_devices(self) -> None:
        with _DevicesDialog(self._frame, self) as dlg:
            dlg.ShowModal()

    def open_remote_window(self) -> None:
        if self._window is not None:
            self._window.Raise()
            return
        self._window = RemoteWindow(self._frame, self)
        self._window.Show()
        self._window.refresh_devices()


class _SignInDialog(wx.Dialog):
    def __init__(self, parent: Any) -> None:
        super().__init__(
            parent, title=tr("Sign in to BlindPilot remote"), style=wx.DEFAULT_DIALOG_STYLE
        )
        pad = self.FromDIP(PAD_DIALOG)
        sizer = wx.BoxSizer(wx.VERTICAL)
        intro = wx.StaticText(
            self,
            label=(
                tr(
                    "A Brynify account lets this computer and your other computers "
                    "see and drive each other's BlindPilot conversations. "
                    "New account: account.brynify.me/register"
                )
            ),
        )
        intro.Wrap(self.FromDIP(480))
        sizer.Add(intro, 0, wx.ALL, pad)
        form = wx.FlexGridSizer(cols=2, vgap=pad, hgap=pad)
        form.Add(wx.StaticText(self, label=tr("&Username:")), 0, wx.ALIGN_CENTER_VERTICAL)
        self._user = wx.TextCtrl(self)
        self._user.SetName(tr("Username"))
        form.Add(self._user, 1, wx.EXPAND)
        form.Add(wx.StaticText(self, label=tr("&Password:")), 0, wx.ALIGN_CENTER_VERTICAL)
        self._password = wx.TextCtrl(self, style=wx.TE_PASSWORD | wx.TE_PROCESS_ENTER)
        self._password.SetName(tr("Password"))
        form.Add(self._password, 1, wx.EXPAND)
        form.AddGrowableCol(1, 1)
        sizer.Add(form, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
        buttons = self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL)
        ok = self.FindWindowById(wx.ID_OK)
        if isinstance(ok, wx.Button):
            ok.SetLabel(tr("&Sign in"))
        if buttons is not None:
            sizer.Add(buttons, 0, wx.EXPAND | wx.ALL, pad)
        self.SetSizerAndFit(sizer)
        self._user.SetFocus()

    def credentials(self) -> tuple[str, str]:
        return self._user.GetValue().strip(), self._password.GetValue()


class _DevicesDialog(wx.Dialog):
    """This account's computers: register this one, share it, unshare it."""

    def __init__(self, parent: Any, service: BrynifyService) -> None:
        super().__init__(
            parent,
            title=tr("Devices and Sharing"),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self._service = service
        self._devices: list[dict] = []
        pad = self.FromDIP(PAD_DIALOG)
        sizer = wx.BoxSizer(wx.VERTICAL)
        intro = wx.StaticText(
            self,
            label=(
                tr(
                    "Computers signed in to this Brynify account. Sharing this computer as View lets that person only watch its conversations; as Control they can also send, stop and answer."
                )
            ),
        )
        intro.Wrap(self.FromDIP(520))
        sizer.Add(intro, 0, wx.ALL, pad)
        self._list = wx.ListBox(self)
        self._list.SetName(tr("Devices"))
        self._list.Bind(wx.EVT_KEY_DOWN, self._device_key)
        sizer.Add(self._list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)

        self._chat_access = wx.CheckBox(
            self, label=tr("Include all saved C&hat conversations in remote access")
        )
        self._chat_access.SetValue(getattr(service, "_share_chats", False))
        self._chat_access.Bind(wx.EVT_CHECKBOX, self._toggle_chat_access)
        sizer.Add(self._chat_access, 0, wx.ALL, pad)

        register_row = wx.BoxSizer(wx.HORIZONTAL)
        register_row.Add(
            wx.StaticText(self, label=tr("This computer's &name:")),
            0,
            wx.ALIGN_CENTER_VERTICAL | wx.RIGHT,
            pad,
        )
        self._name = wx.TextCtrl(self, value=_default_device_name())
        self._name.SetName(tr("This computer's name"))
        register_row.Add(self._name, 1, wx.EXPAND | wx.RIGHT, pad)
        register = wx.Button(self, label=tr("&Register this computer"))
        register.Bind(wx.EVT_BUTTON, self._on_register)
        register_row.Add(register, 0)
        sizer.Add(register_row, 0, wx.EXPAND | wx.ALL, pad)

        share_row = wx.BoxSizer(wx.HORIZONTAL)
        share_row.Add(
            wx.StaticText(self, label=tr("Share with &username:")),
            0,
            wx.ALIGN_CENTER_VERTICAL | wx.RIGHT,
            pad,
        )
        self._share_user = wx.TextCtrl(self)
        self._share_user.SetName(tr("Share with username"))
        share_row.Add(self._share_user, 1, wx.EXPAND | wx.RIGHT, pad)
        self._access = wx.Choice(self, choices=[tr("View only"), tr("Control")])
        self._access.SetName(tr("Access"))
        self._access.SetSelection(0)
        share_row.Add(self._access, 0, wx.RIGHT, pad)
        share_button = wx.Button(self, label=tr("&Share"))
        share_button.Bind(wx.EVT_BUTTON, self._on_share)
        share_row.Add(share_button, 0, wx.RIGHT, pad)
        change_button = wx.Button(self, label=tr("Change &access"))
        change_button.Bind(wx.EVT_BUTTON, self._on_change_access)
        share_row.Add(change_button, 0, wx.RIGHT, pad)
        stop_button = wx.Button(self, label=tr("S&top sharing"))
        stop_button.Bind(wx.EVT_BUTTON, self._on_unshare)
        share_row.Add(stop_button, 0)
        sizer.Add(share_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)

        buttons = wx.BoxSizer(wx.HORIZONTAL)
        refresh = wx.Button(self, label=tr("Re&fresh"))
        refresh.Bind(wx.EVT_BUTTON, lambda _event: self._refresh())
        buttons.Add(refresh, 0, wx.RIGHT, pad)
        remove = wx.Button(self, label=tr("Re&move computer…"))
        remove.Bind(wx.EVT_BUTTON, self._remove_device)
        buttons.Add(remove, 0, wx.RIGHT, pad)
        close = wx.Button(self, wx.ID_CLOSE, label=tr("Close"))
        close.Bind(wx.EVT_BUTTON, lambda _event: self.EndModal(wx.ID_OK))
        buttons.Add(close, 0)
        sizer.Add(buttons, 0, wx.ALIGN_RIGHT | wx.ALL, pad)
        self.SetSizer(sizer)
        self.SetEscapeId(wx.ID_CLOSE)
        self.SetMinSize(self.FromDIP(wx.Size(640, 420)))
        # Open at the intended size, not wx's 400x480 default.
        self.SetSize(self.FromDIP(wx.Size(640, 420)))
        self._refresh()

    # -- data -----------------------------------------------------------------

    def _run(self, work: Callable[[], str]) -> None:
        def thread() -> None:
            try:
                message = work()
            except Exception as exc:
                message = str(exc)
            wx.CallAfter(self._service._announce, message)

        threading.Thread(target=thread, name="brynify-devices", daemon=True).start()

    def _refresh(self) -> None:
        def work() -> str:
            result = self._service.client().devices()
            if not result.ok:
                wx.CallAfter(self._service._announce, tr("Devices: {error}", error=result.error))
                return tr("Devices could not be loaded.")
            from brynify_controller import parse_devices

            devices = parse_devices(result.data)

            def show() -> None:
                if not self:
                    return
                self._devices = devices
                self._list.Clear()
                for device in self._devices:
                    label = device["name"]
                    if device["platform"]:
                        label += f" ({device['platform']})"
                    label += ", " + (tr("online") if device["online"] else tr("offline"))
                    if device["this_device"]:
                        label += ", " + tr("this computer")
                    elif device["shared"]:
                        label += ", " + tr(
                            "shared with you as {access}", access=_access_name(device["access"])
                        )
                    self._list.Append(label)

            wx.CallAfter(show)
            return tr("{count} device(s) on this account.", count=len(devices))

        self._run(work)

    def _selected(self) -> Optional[dict]:
        index = self._list.GetSelection()
        if index == wx.NOT_FOUND or not (0 <= index < len(self._devices)):
            return None
        return self._devices[index]

    def _toggle_chat_access(self, event: wx.CommandEvent) -> None:
        enabled = self._chat_access.IsChecked()
        if (
            enabled
            and wx.MessageBox(
                tr(
                    "Anyone with access to this computer through BlindPilot remote can read all past and future saved Chat messages. Control users can also rename and pin chats, send messages using your saved accounts and stop replies. This can use credits. Allow access?"
                ),
                tr("Share all saved chats"),
                wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING,
                self,
            )
            != wx.YES
        ):
            self._chat_access.SetValue(False)
            return
        service = self._service
        if service._save({**service.settings(), "share_chats": enabled}):
            service._share_chats = enabled
        else:
            self._chat_access.SetValue(service._share_chats)
            service.announce(tr("Could not save Chat sharing settings."))

    def _device_key(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_DELETE and not event.HasAnyModifiers():
            self._remove_device(event)
        else:
            event.Skip()

    def _remove_device(self, _event: Any) -> None:
        device = self._selected()
        if not device or device["shared"] or device["this_device"]:
            self._service.announce(tr("Select another computer you own."))
            return
        client = self._service.client()
        if (
            wx.MessageBox(
                tr(
                    "Remove {name} from your account? This signs it out and ends sharing. Its conversations stay on that computer.",
                    name=device["name"],
                ),
                tr("Remove computer"),
                wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING,
                self,
            )
            != wx.YES
        ):
            return

        def work() -> str:
            result = client.remove_other_device(device["id"])
            if not result.ok:
                return tr("Could not remove computer. {error}", error=result.error)

            def refresh() -> None:
                if self:
                    self._refresh()

            wx.CallAfter(refresh)
            return tr("Removed {name}.", name=device["name"])

        self._run(work)

    def _access_value(self) -> str:
        return "control" if self._access.GetSelection() == 1 else "view"

    def _on_register(self, _event: Any) -> None:
        name = self._name.GetValue().strip() or _default_device_name()

        def work() -> str:
            client = self._service.client()
            result = client.register_device(name, self._service._app_version)
            if not result.ok:
                return tr("Registration failed. {error}", error=result.error)
            device_id = ""
            if isinstance(result.data, dict):
                device_id = str(result.data.get("device_id") or "")
            if not device_id:
                return tr("The account server registered this computer without an id.")
            self._service._store(device_id=device_id, device_name=name)
            self._service._client = None
            wx.CallAfter(lambda: self._refresh() if self else None)
            return tr("Registered this computer as {name}.", name=name)

        self._run(work)

    def _own_selected(self) -> Optional[dict]:
        device = self._selected()
        if device is None:
            wx.CallAfter(self._service._announce, tr("Select a device first."))
            return None
        if not device["this_device"]:
            wx.CallAfter(
                self._service._announce,
                tr(
                    "That is not this computer; sharing applies to this computer's own device entry."
                ),
            )
            return None
        return device

    def _on_share(self, _event: Any) -> None:
        device = self._own_selected()
        user = self._share_user.GetValue().strip()
        if device is None:
            return
        if not user:
            wx.CallAfter(self._service._announce, tr("Type the username to share with first."))
            return
        access = self._access_value()

        def work() -> str:
            result = self._service.client().share(device["id"], user, access)
            if result.ok:
                return tr("Shared with {user} as {access}.", user=user, access=_access_name(access))
            return tr("Sharing failed. {error}", error=result.error)

        self._run(work)

    def _on_change_access(self, _event: Any) -> None:
        device = self._own_selected()
        user = self._share_user.GetValue().strip()
        if device is None:
            return
        if not user:
            wx.CallAfter(
                self._service._announce, tr("Type the username whose access changes first.")
            )
            return
        access = self._access_value()

        def work() -> str:
            result = self._service.client().set_share_access(device["id"], user, access)
            if result.ok:
                return tr("{user} now has {access} access.", user=user, access=_access_name(access))
            return tr("Changing access failed. {error}", error=result.error)

        self._run(work)

    def _on_unshare(self, _event: Any) -> None:
        device = self._own_selected()
        user = self._share_user.GetValue().strip()
        if device is None:
            return
        if not user:
            wx.CallAfter(
                self._service._announce, tr("Type the username to stop sharing with first.")
            )
            return

        def work() -> str:
            result = self._service.client().unshare(device["id"], user)
            if result.ok:
                return tr("Stopped sharing with {user}.", user=user)
            return tr("Stopping sharing failed. {error}", error=result.error)

        self._run(work)


class _RemotePermissionDialog(wx.Dialog):
    """A permission question from another computer, asked here instead."""

    def __init__(self, parent: Any, prompt: dict) -> None:
        super().__init__(
            parent,
            title=tr("Another Computer Is Asking"),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self._choice = "deny"
        plan = bool(prompt.get("plan"))
        pad = self.FromDIP(PAD_DIALOG)
        sizer = wx.BoxSizer(wx.VERTICAL)
        text = wx.TextCtrl(
            self,
            value=str(prompt.get("text") or ""),
            style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2,
        )
        text.SetName(tr("Request"))
        text.SetMinSize(self.FromDIP(wx.Size(560, 220)))
        sizer.Add(text, 1, wx.EXPAND | wx.ALL, pad)
        sizer.Add(
            wx.StaticText(self, label=tr("Reason, if you &deny (optional):")),
            0,
            wx.LEFT | wx.RIGHT,
            pad,
        )
        self._reason = wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_RICH2)
        self._reason.SetName(tr("Reason"))
        sizer.Add(self._reason, 0, wx.EXPAND | wx.ALL, pad)
        if plan:
            choices: list[tuple[str, str]] = [
                ("approve", tr("&Approve, accept edits")),
                ("approve_ask", tr("Approve, ask &before edits")),
                ("hold", tr("Approve, don't &start")),
            ]
            if str(prompt.get("backend") or "") == "codex":
                choices.insert(2, ("approve_fresh", tr("Approve, in a &new conversation")))
            choices.append(("deny", tr("&Keep planning")))
        else:
            choices = [("allow", tr("&Allow"))]
            if prompt.get("offer_session"):
                choices.append(("allow_session", tr("Allow for this &session")))
            if prompt.get("always"):
                choices.append(("always", tr("Al&ways allow")))
            choices.append(("deny", tr("De&ny")))
        buttons = wx.BoxSizer(wx.HORIZONTAL)

        def _handler(chosen: str):
            def on_button(_event: Any) -> None:
                self._pick(chosen)

            return on_button

        for choice, label in choices:
            button = wx.Button(self, label=label)
            button.Bind(wx.EVT_BUTTON, _handler(choice))
            if choice == "deny":
                button.SetDefault()
            buttons.Add(button, 0, wx.RIGHT, pad)
        sizer.Add(buttons, 0, wx.ALL, pad)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_key)
        self.SetSizerAndFit(sizer)
        text.SetFocus()

    def _on_key(self, event: wx.KeyEvent) -> None:
        # No button means "leave it for that computer", so wx has none to press.
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            self.EndModal(wx.ID_CANCEL)
        else:
            event.Skip()

    def _pick(self, choice: str) -> None:
        self._choice = choice
        self.EndModal(wx.ID_OK)

    def result(self) -> tuple[str, str]:
        return self._choice, self._reason.GetValue().strip()


class RemoteWindow(wx.Frame):
    """Drive another computer's BlindPilot conversations from this one."""

    def __init__(self, parent: Any, service: BrynifyService) -> None:
        super().__init__(
            parent,
            title=tr("BlindPilot remote"),
            style=wx.DEFAULT_FRAME_STYLE | wx.RESIZE_BORDER,
        )
        self._service = service
        self._devices: list[dict] = []
        self._conversations: list[dict] = []
        self._device: Optional[dict] = None
        self._remote: Any = None  # brynify_controller.RemoteConversation
        self._cancel = threading.Event()
        self._generation = 0
        self._shown_prompt_round = -1
        self._rendered = ""
        pad = self.FromDIP(PAD_DIALOG)
        sizer = wx.BoxSizer(wx.VERTICAL)

        device_row = wx.BoxSizer(wx.HORIZONTAL)
        device_row.Add(
            wx.StaticText(self, label=tr("&Computer:")), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, pad
        )
        self._device_choice = wx.Choice(self)
        self._device_choice.SetName(tr("Computer"))
        self._device_choice.Bind(wx.EVT_CHOICE, self._on_device_choice)
        device_row.Add(self._device_choice, 1, wx.EXPAND | wx.RIGHT, pad)
        refresh = wx.Button(self, label=tr("&Refresh computers"))
        refresh.Bind(wx.EVT_BUTTON, lambda _event: self.refresh_devices())
        device_row.Add(refresh, 0)
        sizer.Add(device_row, 0, wx.EXPAND | wx.ALL, pad)

        list_row = wx.BoxSizer(wx.HORIZONTAL)
        self._conversation_list = wx.ListBox(self)
        self._conversation_list.SetName(tr("Conversations on that computer"))
        list_row.Add(self._conversation_list, 1, wx.EXPAND | wx.RIGHT, pad)
        open_button = wx.Button(self, label=tr("&Open"))
        open_button.Bind(wx.EVT_BUTTON, lambda _event: self._open_selected())
        list_row.Add(open_button, 0, wx.ALIGN_TOP | wx.RIGHT, pad)
        actions_button = wx.Button(self, label=tr("&Actions…"))
        actions_button.Bind(wx.EVT_BUTTON, lambda _: self._conversation_action())
        list_row.Add(actions_button, 0, wx.ALIGN_TOP)
        self._conversation_list.Bind(wx.EVT_KEY_DOWN, self._conversation_key)
        self._conversation_list.Bind(wx.EVT_LISTBOX_DCLICK, lambda _: self._open_selected())
        sizer.Add(list_row, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)

        self._status = wx.StaticText(
            self, label=tr("Choose a computer, then a conversation to open.")
        )
        self._status.Wrap(self.FromDIP(700))
        sizer.Add(self._status, 0, wx.EXPAND | wx.ALL, pad)

        self._messages = wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2)
        self._messages.SetName(tr("Messages"))
        sizer.Add(self._messages, 2, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, pad)

        self._composer = wx.TextCtrl(self, style=wx.TE_MULTILINE)
        self._composer.SetName(tr("Message to send there"))
        self._composer.SetMinSize(self.FromDIP(wx.Size(-1, 70)))
        sizer.Add(self._composer, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, pad)

        actions = wx.BoxSizer(wx.HORIZONTAL)
        send = wx.Button(self, label=tr("&Send there"))
        send.Bind(wx.EVT_BUTTON, lambda _event: self._on_send())
        actions.Add(send, 0, wx.RIGHT, pad)
        files = wx.Button(self, label=tr("Send with &files…"))
        files.Bind(wx.EVT_BUTTON, lambda _: self._on_send(with_files=True))
        actions.Add(files, 0, wx.RIGHT, pad)
        stop = wx.Button(self, label=tr("St&op there"))
        stop.Bind(wx.EVT_BUTTON, lambda _event: self._on_stop())
        actions.Add(stop, 0, wx.RIGHT, pad)
        new = wx.Button(self, label=tr("&New conversation there"))
        new.Bind(wx.EVT_BUTTON, lambda _event: self._on_new())
        actions.Add(new, 0, wx.RIGHT, pad)
        # Right-align by stretch: wx.ALIGN_RIGHT is not a valid flag in a
        # horizontal sizer (wx asserts and the window never gets its sizer).
        actions.AddStretchSpacer(1)
        close = wx.Button(self, label=tr("Close"))
        close.Bind(wx.EVT_BUTTON, lambda _event: self.close_from_app())
        actions.Add(close, 0)
        sizer.Add(actions, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, pad)
        self.SetSizer(sizer)
        self.SetMinSize(self.FromDIP(wx.Size(760, 560)))
        # Open at the intended size, not wx's 400x480 default.
        self.SetSize(self.FromDIP(wx.Size(760, 560)))
        self.Bind(wx.EVT_CLOSE, self._on_close_event)

    # -- lifecycle -----------------------------------------------------------------

    def close_from_app(self) -> None:
        self._cancel.set()
        self._generation += 1
        self._service._window = None
        try:
            self.Destroy()
        except Exception:
            pass

    def _on_close_event(self, event: Any) -> None:
        self._cancel.set()
        self._generation += 1
        self._service._window = None
        self.Destroy()
        event.Skip(False)

    def _ask(self, action: str, data: Any, timeout_sec: int = 30) -> BrynifyResult:
        assert self._device is not None
        return self._service.client().ask(
            self._device["id"],
            action,
            data,
            timeout_sec=timeout_sec,
            cancel=self._cancel,
            owner=self._device.get("owner", ""),
        )

    def _thread(self, work: Callable[[], None]) -> None:
        threading.Thread(target=work, name="brynify-remote", daemon=True).start()

    # -- devices and conversations -----------------------------------------------------

    def refresh_devices(self) -> None:
        # Public: the service calls this when the window opens.
        def work() -> None:
            result = self._service.client().devices()
            if not result.ok:
                wx.CallAfter(self._service._announce, tr("Computers: {error}", error=result.error))
                return
            from brynify_controller import parse_devices

            devices = parse_devices(result.data)

            def show() -> None:
                if not self:
                    return
                self._devices = devices
                self._device_choice.Clear()
                for device in self._devices:
                    label = device["name"]
                    if device["platform"]:
                        label += f" ({device['platform']})"
                    label += " " + tr("offline") if not device["online"] else ""
                    if device["shared"]:
                        label += ", " + tr(
                            "shared as {access}", access=_access_name(device["access"])
                        )
                    self._device_choice.Append(label)
                mine = next(
                    (i for i, d in enumerate(self._devices) if d["this_device"]),
                    wx.NOT_FOUND,
                )
                first_other = next(
                    (i for i, d in enumerate(self._devices) if not d["this_device"]),
                    wx.NOT_FOUND,
                )
                pick = first_other if first_other != wx.NOT_FOUND else mine
                if pick != wx.NOT_FOUND and self._devices:
                    self._device_choice.SetSelection(pick)
                    self._on_device_choice(None)

            wx.CallAfter(show)

        self._thread(work)

    def _on_device_choice(self, _event: Any) -> None:
        index = self._device_choice.GetSelection()
        if index == wx.NOT_FOUND or not (0 <= index < len(self._devices)):
            return
        device = self._device = self._devices[index]
        self._generation += 1
        self._remote = None
        self._conversation_list.Clear()

        def work() -> None:
            result = self._ask(rp.ACTION_LIST, {})
            if not result.ok:
                wx.CallAfter(
                    self._service._announce, tr("Conversations there: {error}", error=result.error)
                )
                return
            from brynify_controller import parse_conversations

            conversations = parse_conversations(result.data)

            def show() -> None:
                # Another computer was chosen while this one was answering.
                if not self or self._device is not device:
                    return
                self._conversations = conversations
                self._conversation_list.Clear()
                for entry in self._conversations:
                    label = _conversation_title(entry) or entry["id"]
                    if entry["running"]:
                        label += " " + tr("(working)")
                    self._conversation_list.Append(label)

            wx.CallAfter(show)

        self._thread(work)

    def _conversation_key(self, event: wx.KeyEvent) -> None:
        key = event.GetKeyCode()
        if key in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self._open_selected()
        elif key == wx.WXK_F2:
            self._conversation_action("name")
        else:
            event.Skip()

    def _conversation_action(self, field: str = "") -> None:
        index = self._conversation_list.GetSelection()
        device = self._device
        if not device or not 0 <= index < len(self._conversations):
            self._service._announce(tr("Select a conversation there first."))
            return
        if device.get("shared") and device.get("access") != "control":
            self._service._announce(tr("View only"))
            return
        entry = self._conversations[index]
        labels = {
            "name": tr("Rename conversation"),
            "model": tr("Change model"),
            "effort": tr("Change reasoning effort"),
            "compact": tr("Compact conversation"),
            "regenerate": tr("Regenerate last response"),
        }
        is_chat = entry["id"].startswith("chat-")
        if is_chat:
            labels = {
                "name": labels["name"],
                "pin": tr("Pin conversation"),
                "unpin": tr("Unpin conversation"),
            }
        if not field:
            with wx.SingleChoiceDialog(
                self, _conversation_title(entry), tr("Conversation actions"), list(labels.values())
            ) as choices:
                if choices.ShowModal() != wx.ID_OK:
                    return
                field = list(labels)[choices.GetSelection()]
        data: dict[str, Any] = {"conversation": entry["id"]}
        if field in ("pin", "unpin"):
            action = rp.ACTION_SET
            data["pinned"] = field == "pin"
        elif field in ("compact", "regenerate"):
            if (
                wx.MessageBox(
                    tr(
                        "Run this action on {computer} in {title}? This may use credits.",
                        computer=device["name"],
                        title=_conversation_title(entry),
                    ),
                    labels[field],
                    wx.YES_NO | wx.NO_DEFAULT,
                    self,
                )
                != wx.YES
            ):
                return
            action = rp.ACTION_EDIT
            data["op"] = field
        else:
            with wx.TextEntryDialog(
                self,
                labels[field],
                _conversation_title(entry),
                entry["title"].removeprefix("Chat: ")
                if field == "name" and is_chat
                else entry["title"]
                if field == "name"
                else "",
            ) as dialog:
                if dialog.ShowModal() != wx.ID_OK or not dialog.GetValue().strip():
                    return
                data[field] = dialog.GetValue().strip()
            action = rp.ACTION_SET
        client = self._service.client()

        def work() -> None:
            result = client.ask(
                device["id"], action, data, cancel=self._cancel, owner=device.get("owner", "")
            )

            def done() -> None:
                if not self or device is not self._device:
                    return
                if not result.ok:
                    self._service._announce(result.error)
                    return
                if (
                    field == "name"
                    and index < len(self._conversations)
                    and self._conversations[index] is entry
                ):
                    entry["title"] = ("Chat: " if is_chat else "") + data["name"]
                    self._conversation_list.SetString(index, _conversation_title(entry))
                self._service._announce(tr("Remote action accepted."))

            wx.CallAfter(done)

        self._thread(work)

    def _open_selected(self) -> None:
        index = self._conversation_list.GetSelection()
        if index == wx.NOT_FOUND or not (0 <= index < len(self._conversations)):
            wx.CallAfter(self._service._announce, tr("Select a conversation there first."))
            return
        self._open(self._conversations[index]["id"])

    def _expand_message(self, conversation: str, message: dict, generation: int) -> None:
        offset = 0
        chunks = []
        while generation == self._generation and not self._cancel.is_set():
            result = self._ask(
                rp.ACTION_MESSAGE,
                {"conversation": conversation, "id": message["id"], "offset": offset},
            )
            data = result.data
            if not result.ok or not isinstance(data, dict) or data.get("id") != message["id"]:
                return
            text = data.get("text")
            if not isinstance(text, str) or not text:
                return
            offset += len(text.encode("utf-8"))
            if offset != data.get("offset") or offset > 16 * 1024 * 1024:
                return
            chunks.append(text)
            if not data.get("more"):
                message.update(content="".join(chunks), cut=False)
                return

    def _open(self, conversation_id: str) -> None:
        from brynify_controller import RemoteConversation

        self._generation += 1
        generation = self._generation
        self._remote = RemoteConversation(conversation_id)
        self._shown_prompt_round = -1

        def watch() -> None:
            last_error = ""
            while generation == self._generation and not self._cancel.is_set():
                remote = self._remote
                if remote is None:
                    return
                result = self._ask(
                    rp.ACTION_WATCH,
                    {
                        "conversation": conversation_id,
                        "from": remote.next_from().to_json(),
                        "wait": rp.WATCH_HOLD_SEC,
                    },
                    timeout_sec=rp.ASK_TIMEOUT_SEC,
                )
                if generation != self._generation or self._cancel.is_set():
                    return
                if not result.ok:
                    if result.signed_out:
                        wx.CallAfter(
                            self._service._announce,
                            tr("BlindPilot remote sign-in expired. Sign in again."),
                        )
                        return
                    if result.error != last_error:
                        last_error = result.error
                        wx.CallAfter(
                            self._service._announce,
                            tr("Watching there: {error}", error=result.error),
                        )
                    if result.code == "refused":
                        return  # It answered no; asking again changes nothing.
                    self._cancel.wait(3)
                    continue
                last_error = ""
                if isinstance(result.data, dict) and isinstance(result.data.get("messages"), list):
                    for message in result.data["messages"]:
                        if (
                            isinstance(message, dict)
                            and message.get("cut")
                            and isinstance(message.get("id"), int)
                        ):
                            self._expand_message(conversation_id, message, generation)
                if generation != self._generation or self._cancel.is_set():
                    return
                remote.apply_watch(result.data)
                wx.CallAfter(self._render)
                if isinstance(result.data, dict) and result.data.get("hasMore"):
                    continue
                if remote.prompt is not None and remote.prompt_round != self._shown_prompt_round:
                    self._shown_prompt_round = remote.prompt_round
                    self._answer_prompt(conversation_id, remote.prompt)

        self._thread(watch)

    def _answer_prompt(self, conversation_id: str, prompt: dict) -> None:
        """Show a prompt that arrived there, here, and send the answer back.

        Runs on the watch thread; the dialog itself opens on the GUI thread
        and this waits for it, the way a worker waits on its own dialogs."""
        done = threading.Event()
        held: dict[str, Any] = {}

        def show() -> None:
            try:
                held["payload"] = self._show_prompt_dialog(prompt)
            finally:
                done.set()

        wx.CallAfter(show)
        while not done.wait(0.2):
            if self._cancel.is_set():
                return
        payload = held.get("payload")
        if payload is None:
            return  # left for whoever is at that computer
        result = self._ask(rp.ACTION_ANSWER, {"conversation": conversation_id, **payload})
        if not result.ok:
            wx.CallAfter(
                self._service._announce, tr("Answering there: {error}", error=result.error)
            )

    def _show_prompt_dialog(self, prompt: dict) -> Optional[dict]:
        kind = str(prompt.get("kind") or "")
        if kind == "question":
            from question_dialog import QuestionDialog

            questions = rp.questions_from_json(prompt)
            if not questions:
                return None
            dlg = QuestionDialog(
                self,
                str((self._device or {}).get("name") or tr("Another computer")),
                questions,
                announce=self._service._announce,
            )
            try:
                if dlg.ShowModal() != wx.ID_OK:
                    return None
                return {"answers": dlg.answers()}
            finally:
                dlg.Destroy()
        if kind == "permission":
            perm_dlg = _RemotePermissionDialog(self, prompt)
            try:
                if perm_dlg.ShowModal() != wx.ID_OK:
                    return None
                choice, reason = perm_dlg.result()
                payload: dict[str, Any] = {"choice": choice}
                if reason:
                    payload["reason"] = reason
                return payload
            finally:
                perm_dlg.Destroy()
        return None

    # -- rendering -----------------------------------------------------------------

    def _render(self) -> None:
        remote = self._remote if self else None
        if remote is None:
            return
        lines: list[str] = []
        for message in remote.messages:
            who = {
                "user": tr("You"),
                "assistant": message.get("name") or tr("Assistant"),
                "tool": message.get("name") or tr("Tool"),
                "system": tr("System"),
            }.get(str(message.get("role") or ""), str(message.get("role") or ""))
            content = str(message.get("content") or "")
            if message.get("cut"):
                content += "\n" + tr(
                    "[Part of this message is on that computer; the whole thing is not shown here.]"
                )
            lines.append(f"{who}: {content}" if content else f"{who}:")
        if remote.stream_text:
            lines.append(tr("Assistant (streaming): {text}", text=remote.stream_text))
        shown = "\n\n".join(lines)
        if shown != self._rendered:
            # Leave the caret where the person is reading; follow the end
            # only when they were already there.
            caret = self._messages.GetInsertionPoint()
            following = caret >= self._messages.GetLastPosition()
            if self._rendered and shown.startswith(self._rendered):
                self._messages.AppendText(shown[len(self._rendered) :])
            else:
                self._messages.SetValue(shown)
            self._rendered = shown
            if following:
                self._messages.SetInsertionPointEnd()
            else:
                self._messages.SetInsertionPoint(min(caret, self._messages.GetLastPosition()))
        bits = [remote.title or remote.conversation_id]
        if remote.folder:
            bits.append(remote.folder)
        if remote.model:
            bits.append(remote.model)
        bits.append(tr("working") if remote.running else tr(remote.status or "ready"))
        if remote.running_tool:
            bits.append(remote.running_tool)
        if remote.outcome:
            bits.append(tr(remote.outcome))
        if remote.error:
            bits.append(remote_error(remote.error))
        self._status.SetLabel(", ".join(bit for bit in bits if bit))

    # -- sending --------------------------------------------------------------------

    def _on_send(self, *, with_files: bool = False) -> None:
        if self._remote is None or self._device is None:
            self._service._announce(tr("Open a conversation there first."))
            return
        text = self._composer.GetValue().strip()
        if not text:
            self._service._announce(tr("Type a message first."))
            return
        paths = []
        device = self._device
        conversation_id = self._remote.conversation_id
        if with_files:
            with wx.FileDialog(
                self,
                tr("Send up to five files, 20 MB each"),
                style=wx.FD_OPEN | wx.FD_MULTIPLE | wx.FD_FILE_MUST_EXIST,
            ) as picker:
                if picker.ShowModal() != wx.ID_OK:
                    return
                paths = picker.GetPaths()
                if not 1 <= len(paths) <= 5:
                    self._service._announce(tr("Choose up to five files."))
                    return
        client = self._service.client()
        self._composer.SetValue("")

        def ask(action: str, data: dict) -> BrynifyResult:
            return client.ask(
                device["id"], action, data, owner=device.get("owner", ""), cancel=self._cancel
            )

        def deliver() -> BrynifyResult:
            attachments = []
            for filename in paths:
                path = Path(filename)
                if not path.is_file():
                    return BrynifyResult(error=tr("Choose a regular file."))
                with path.open("rb") as source:
                    content = source.read(rp.MAX_UPLOAD + 1)
                if len(content) > rp.MAX_UPLOAD:
                    return BrynifyResult(error=tr("Files must be at most 20 MB each."))
                upload = uuid.uuid4().hex
                for offset in range(0, max(1, len(content)), rp.UPLOAD_PIECE):
                    piece = content[offset : offset + rp.UPLOAD_PIECE]
                    reply = ask(
                        rp.ACTION_UPLOAD,
                        {
                            "upload": upload,
                            "size": len(content),
                            "offset": offset,
                            "data": base64.b64encode(piece).decode("ascii"),
                        },
                    )
                    if not reply.ok:
                        return reply
                    if not isinstance(reply.data, dict) or reply.data.get(
                        "received"
                    ) != offset + len(piece):
                        return BrynifyResult(error=tr("The file did not arrive intact."))
                attachments.append({"upload": upload, "name": path.name})
            return ask(
                rp.ACTION_SEND,
                {"conversation": conversation_id, "text": text, "attachments": attachments},
            )

        def work() -> None:
            try:
                result = deliver()
            except OSError as exc:
                result = BrynifyResult(error=str(exc))
            if result.ok:
                wx.CallAfter(self._service._announce, tr("Sent there."))
                return
            wx.CallAfter(
                self._service._announce, tr("Sending there failed. {error}", error=result.error)
            )

            def restore() -> None:
                if not self:
                    return
                # A failed send keeps the typed message here for a retry.
                if not self._composer.GetValue().strip():
                    self._composer.SetValue(text)

            wx.CallAfter(restore)

        self._thread(work)

    def _on_stop(self) -> None:
        if self._remote is None or self._device is None:
            self._service._announce(tr("Open a conversation there first."))
            return
        conversation_id = self._remote.conversation_id

        def work() -> None:
            result = self._ask(rp.ACTION_STOP, {"conversation": conversation_id})
            message = (
                tr("Stopped there.")
                if result.ok
                else tr("Stopping there failed. {error}", error=result.error)
            )
            wx.CallAfter(self._service._announce, message)

        self._thread(work)

    def _on_new(self) -> None:
        if self._device is None:
            self._service._announce(tr("Choose a computer first."))
            return
        title_dlg = wx.TextEntryDialog(
            self,
            tr("Title for the new conversation there (may be blank):"),
            tr("New conversation there"),
        )
        try:
            if title_dlg.ShowModal() != wx.ID_OK:
                return
            title = title_dlg.GetValue()
        finally:
            title_dlg.Destroy()
        with wx.SingleChoiceDialog(
            self,
            tr("Conversation type"),
            tr("New conversation there"),
            [tr("Agent"), tr("Chat with the default account and model")],
        ) as kind:
            if kind.ShowModal() != wx.ID_OK:
                return
            chat = kind.GetSelection() == 1
        data = {"title": title, "kind": "chat" if chat else "agent"}
        if not chat:
            with wx.TextEntryDialog(
                self,
                tr("Folder on that computer to work in (blank: its usual projects folder):"),
                tr("New conversation there"),
            ) as folder_dlg:
                if folder_dlg.ShowModal() != wx.ID_OK:
                    return
                data["folder"] = folder_dlg.GetValue().strip()
        device = self._device
        client = self._service.client()

        def work() -> None:
            result = client.ask(
                device["id"],
                rp.ACTION_NEW,
                data,
                owner=device.get("owner", ""),
                cancel=self._cancel,
            )
            if not result.ok:
                wx.CallAfter(
                    self._service._announce,
                    tr("New conversation there: {error}", error=result.error),
                )
                return
            new_id = ""
            if isinstance(result.data, dict):
                new_id = str(result.data.get("conversation") or "")
            wx.CallAfter(self._service._announce, tr("New conversation started there."))

            def show() -> None:
                if not self or self._device is not device:
                    return
                self._on_device_choice(None)
                if new_id:
                    self._open(new_id)

            wx.CallAfter(show)

        self._thread(work)
