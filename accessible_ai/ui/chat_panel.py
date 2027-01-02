from __future__ import annotations

import io
import logging
import mimetypes
import re
import sqlite3
import textwrap
import threading
from copy import deepcopy
from pathlib import Path
from threading import Event
from typing import Any, Callable, Sequence

import wx

from localization import menu_label, tr

import console_paste
from conversation_items import choose_code_block, collect_items
from earcons import Earcons
from markdown_rows import PREVIEW_LIMIT, message_preview, split_for_speech, spoken_text

from accessible_ai import web_tools
from accessible_ai.models import (
    API_MODE_AUTO,
    API_MODE_CHAT,
    API_MODE_RESPONSES,
    MESSAGE_FAILED,
    MESSAGE_STOPPED,
    REASONING_EFFORT_LABELS,
    Account,
    Conversation,
    GenerationSettings,
    Message,
    MessageAttachment,
    Profile,
    PROVIDER_CHATGPT,
    PROVIDER_OPENAI,
    PROVIDER_OPENROUTER,
)
from accessible_ai.providers import chatgpt
from accessible_ai.providers.base import CachedResponseError
from accessible_ai.providers.effort import EFFORT_PROVIDERS
from accessible_ai.services.generation_service import GenerationService
from accessible_ai.services.model_service import ModelService
from accessible_ai.storage.credentials import CredentialStore
from accessible_ai.storage.database import Database
from accessible_ai.ui.accounts import AccountsDialog
from accessible_ai.ui.conversations import ConversationsDialog
from accessible_ai.ui.diagnostics import DiagnosticsDialog
from accessible_ai.ui.profiles import ProfilesDialog
from accessible_ai.ui.model_picker import ModelPicker, available_efforts, describe_model
from dialog_tasks import TaskSlot


logger = logging.getLogger(__name__)

MAX_TOTAL_ATTACHMENT_BYTES = 100 * 1024 * 1024
RESPONSE_ANNOUNCEMENT_INTERVAL_MS = 300

# Notices already given this run, as (conversation, notice), across every tab.
_NOTICES_GIVEN: set[tuple[int | None, str]] = set()

# Sizer borders in device independent pixels. Every one goes through FromDIP.
PAD = 8
PAD_DIALOG = 12

# What the History list holds while a conversation has nothing in it yet. An
# empty native list box has no item for the screen reader to move to, so
# landing on one announces the list and then "unknown" -- and arrowing says
# nothing at all, which reads as a control that has broken rather than as a
# conversation that has not started. One row, which is not an entry and is
# never treated as one, gives focus something to land on and says why it is
# empty.
HISTORY_EMPTY_ROW = "No messages yet"

MESSAGE_INPUT_HEIGHT = 90
ATTACHMENT_LIST_HEIGHT = 62
EDIT_DIALOG_SIZE = wx.Size(650, 450)
EDIT_DIALOG_MIN_SIZE = wx.Size(500, 300)


class _ActionState:
    """A MenuItem-shaped no-op, for a panel embedded without the menu.

    MainFrame swaps each of these for the real menu item it owns, so nothing
    reads the state back off one: the panel only has to be able to call
    ``Enable`` and ``Check`` before that swap happens.
    """

    def Enable(self, enabled: bool = True) -> None:
        pass

    def Check(self, checked: bool = True) -> None:
        pass


def _read_attachments(paths: list[str], existing: set[str], remaining: int):
    added = []
    errors = []
    for filename in paths:
        path = Path(filename)
        try:
            resolved = str(path.resolve())
            if resolved.casefold() in existing:
                continue
            if not path.is_file():
                raise ValueError(tr("Choose a regular file."))
            with path.open("rb") as stream:
                data = stream.read(remaining + 1)
            if len(data) > remaining:
                raise ValueError(
                    tr("Adding this file would exceed the 100 MB total attachment limit.")
                )
        except (OSError, ValueError, RuntimeError) as exc:
            errors.append(f"{path.name}: {exc}")
            continue
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        added.append(
            MessageAttachment(filename=path.name, mime_type=mime, data=data, source_path=resolved)
        )
        existing.add(resolved.casefold())
        remaining -= len(data)
    return added, errors


_HISTORY_VIEWS = (
    ("All", None),
    ("Conversation", {"user", "assistant"}),
    ("Responses", {"assistant"}),
    ("Yours", {"user"}),
    ("Thinking", {"thinking"}),
    ("Errors and notes", {"status", "tool", "system"}),
)

_SPEECH_MODES = ("Live", "On completion", "Off")

TITLE_PROMPT = (
    "Write a title of 2 to 6 words for this conversation, in the language the user writes. "
    "Answer with the title alone: no quotes, no label, no full stop."
)
# How much of each message the title is made from, and the longest one kept.
TITLE_SOURCE_LIMIT = 2000
TITLE_LIMIT = 80


def _clean_title(text: str) -> str:
    """The model's answer as a title, or "" when it is not one."""
    title = " ".join(text.split()).strip("\"'“”„«»*#` ")
    title = re.sub(r"(?i)^title\s*:\s*", "", title).strip("\"'“”„«»*#` ").rstrip(".")
    return title if len(title) <= TITLE_LIMIT else ""


def _usage_text(usage: dict[str, Any]) -> str:
    """Only what the provider reported for this answer, even after a model change."""
    parts = []
    if "context_tokens" in usage:
        used, window = usage["context_tokens"], usage.get("context_window")
        if window:
            parts.append(
                tr(
                    "Context: {used} of {window} tokens, {percent} percent.",
                    used=used,
                    window=window,
                    percent=round(100 * used / window),
                )
            )
        else:
            parts.append(tr("Context tokens: {used}.", used=used))
    if "input_tokens" in usage:
        parts.append(tr("Input tokens: {count}.", count=usage["input_tokens"]))
    if "output_tokens" in usage:
        parts.append(tr("Output tokens: {count}.", count=usage["output_tokens"]))
    if "cached_tokens" in usage:
        parts.append(tr("Cached tokens: {count}.", count=usage["cached_tokens"]))
    if "reasoning_tokens" in usage:
        parts.append(tr("Thinking tokens: {count}.", count=usage["reasoning_tokens"]))
    if "cost_usd" in usage:
        parts.append(tr("Cost in USD: {cost}.", cost=f"{usage['cost_usd']:.8g}"))
    if "elapsed_seconds" in usage:
        parts.append(tr("Elapsed seconds: {time}.", time=usage["elapsed_seconds"]))
    return " ".join(parts)


class ChatPanel(wx.Panel):
    """AccessibleAI's provider chat experience embedded in BlindPilot."""

    def __init__(
        self,
        parent: wx.Window,
        db: Database,
        credentials: CredentialStore,
        model_service: ModelService,
        generation_service: GenerationService,
        set_status,
        speak,
        model_order: str = "newest",
        background: bool = False,
        earcons: Earcons | None = None,
    ):
        super().__init__(parent)
        # The window's own player, so its settings apply here; silent without one.
        self._earcons = earcons or Earcons("", enabled=False)
        self.db = db
        self.credentials = credentials
        self.model_service = model_service
        self.generation_service = generation_service
        self._set_status = set_status
        self._speak = speak
        self.model_order = model_order
        self.message_times = "off"
        self._context_threshold = 0

        self.accounts: list[Account] = []
        self.profiles: list[Profile] = []
        self.current_conversation_id: int | None = None
        # The conversation title BlindPilot names this chat's tab after, and
        # who to tell when it changes.
        self.tab_title = ""
        self.on_title_changed: Callable[[], None] | None = None
        # The app's "Send with Ctrl+Enter" preference, read at each Enter so a
        # change in Preferences applies at once. BlindPilot sets it per tab.
        self.send_with_ctrl_enter: Callable[[], bool] = lambda: False
        # Preferences' automatic titles, and the new conversation that may still
        # get one, with the title it was created with.
        self.auto_title: Callable[[], bool] = lambda: False
        self._title_pending: tuple[int, str] | None = None
        self._title_tasks = TaskSlot(wx.CallAfter)
        self._title_cancel = Event()
        self.current_system_prompt = ""
        self.current_profile_id: int | None = None
        # The profile as it stood when this conversation was created. The
        # system prompt has always been snapshotted onto the conversation; the
        # rest of the profile is held here so that the whole of it is the one
        # thing, rather than the prompt coming from the profile as it was and
        # the temperature from the profile as it is now.
        self.current_profile: Profile | None = None
        self.generation_cancel: Event | None = None
        self._followups: list[tuple[int, int, str, str]] = []
        self.generating = False
        self.assistant_buffer = ""
        # The thinking a reasoning model does, kept apart from its answer, and
        # the History entry it is being written into for this turn.
        self.assistant_reasoning = ""
        self.assistant_usage: dict[str, Any] = {}
        self._reasoning_entry: Message | None = None
        self.last_generation_status = ""
        self.assistant_announcement_buffer = ""
        self.assistant_announcement_timer: wx.CallLater | None = None
        self.pending_attachments: list[MessageAttachment] = []
        self.history_entries: list[Message] = []
        self._history_view_index = 0
        self._keep_history_selection_on_focus = False
        # In the list until another control here takes focus, so another window
        # or a dialog in front does not count as leaving it.
        self._in_history = False
        self._history_seen: tuple[int | None, int] | None = None
        self._visible_indices: list[int] = []
        self.history_view = "list"
        self._pending_transcript: list[str] = []
        self._attachment_tasks = TaskSlot(wx.CallAfter)
        self._loading_files = False
        self._auto_compact = False
        self._speech_mode = "Live"
        self.regenerating_message_id: int | None = None
        self.closing = False
        self._model_tasks = TaskSlot(wx.CallAfter)
        self._compaction_tasks = TaskSlot(wx.CallAfter)
        self._saving_compaction = False
        self._efforts: dict[tuple[int | None, str], str] = {}
        self._recovery_tasks = TaskSlot(wx.CallAfter)
        self._recovery_busy = False
        self._computer_sessions: dict[int, Any] = {}

        # OpenAI and ChatGPT accounts whose model list was already re-read by itself.
        self._models_read: set[int] = set()
        # The model that was wanted when the list did not have it.
        self._missing_model = ""

        self.refresh_models_item: _ActionState | wx.MenuItem = _ActionState()
        self.history_list_view_item: _ActionState | wx.MenuItem = _ActionState()
        self.history_text_view_item: _ActionState | wx.MenuItem = _ActionState()
        self._build_ui()
        # A window that opens on a conversation nobody has started yet never
        # renders one, so the empty-list row has to be put in here rather than
        # waiting for a render that is not coming.
        self._show_history_placeholder()
        self.SetStatusText(tr("Ready"))
        self.reload_accounts()
        self.reload_profiles()
        # A default profile is a profile that was chosen, so it applies exactly
        # as one picked from the list does -- otherwise the first conversation
        # of every session runs on an account its profile does not name.
        self.apply_selected_profile()
        self.Bind(wx.EVT_CHAR_HOOK, self.on_char_hook)
        if not background:
            self.message_input.SetFocus()

    def _set_tab_title(self, title: str) -> None:
        if title == self.tab_title:
            return
        self.tab_title = title
        if self.on_title_changed is not None:
            self.on_title_changed()

    def SetStatusText(self, text: str) -> None:
        self._set_status(text)

    def shutdown(self) -> None:
        if self.generating and not self.closing:
            self._earcons.stop_progress()
            self._save_answer(MESSAGE_STOPPED)
        self.closing = True
        self._title_cancel.set()
        self._title_tasks.close()
        for drive in self._computer_sessions.values():
            drive.stop()
        self._model_tasks.close()
        self._compaction_tasks.close()
        self._recovery_tasks.close()
        self._attachment_tasks.close()
        self._cancel_response_announcement_timer()
        self.assistant_announcement_buffer = ""
        if self.generation_cancel:
            self.generation_cancel.set()

    def _build_ui(self) -> None:
        panel = self
        # One border for every row, so the pickers, the boxes and both
        # button rows share a left edge.
        pad = panel.FromDIP(PAD)
        outer = wx.BoxSizer(wx.VERTICAL)

        transcript_label = wx.StaticText(panel, label=tr("History:"))
        outer.Add(transcript_label, 0, wx.LEFT | wx.RIGHT, pad)
        self.history_list = wx.ListBox(panel, style=wx.LB_SINGLE)
        self.history_list.SetName(tr("History"))
        self._history_placeholder = False
        outer.Add(self.history_list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, pad)
        self.transcript = wx.TextCtrl(
            panel,
            style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2,
        )
        self.transcript.SetName(tr("History"))
        outer.Add(self.transcript, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, pad)
        self.transcript.Hide()

        input_label = wx.StaticText(panel, label=tr("Message:"))
        outer.Add(input_label, 0, wx.LEFT | wx.RIGHT, pad)
        self.message_input = wx.TextCtrl(
            panel,
            style=wx.TE_MULTILINE | wx.TE_RICH2,
            size=wx.Size(-1, panel.FromDIP(MESSAGE_INPUT_HEIGHT)),
        )
        self.message_input.SetName(tr("Message"))
        outer.Add(self.message_input, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, pad)

        # Controls are made in Tab order, the same order as an Agent session:
        # the conversation, the message, what to do with it, then the settings.
        button_row = wx.BoxSizer(wx.HORIZONTAL)
        self.send_button = wx.Button(panel, label=tr("&Send"))
        self.add_files_button = wx.Button(panel, label=tr("&Add Files…"))
        # Not "S&top": the Chat menu has Alt+T, and a menu takes an access key
        # from a button rather than sharing it. G is free.
        self.stop_button = wx.Button(panel, label=tr("Stop &Generation"))
        self.regenerate_button = wx.Button(panel, label=tr("&Regenerate Response"))
        self.regenerate_button.Disable()
        self.stop_button.Disable()
        button_row.Add(self.send_button, 0, wx.RIGHT, pad)
        button_row.Add(self.add_files_button, 0, wx.RIGHT, pad)
        button_row.Add(self.stop_button, 0, wx.RIGHT, pad)
        button_row.Add(self.regenerate_button, 0)
        outer.Add(button_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, pad)

        self.attachment_label = wx.StaticText(panel, label=tr("Attachments:"))
        outer.Add(self.attachment_label, 0, wx.LEFT | wx.RIGHT, pad)
        self.attachment_list = wx.ListBox(
            panel,
            style=wx.LB_EXTENDED,
            size=wx.Size(-1, panel.FromDIP(ATTACHMENT_LIST_HEIGHT)),
        )
        self.attachment_list.SetName(tr("Attachments"))
        outer.Add(self.attachment_list, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, pad)
        self.attachment_label.Hide()
        self.attachment_list.Hide()

        attachment_row = wx.BoxSizer(wx.HORIZONTAL)
        # Not "Re&move": in Chat, Alt+M goes to History. E is free.
        self.remove_files_button = wx.Button(panel, label=tr("Remov&e Selected"))
        # Not "&Clear": the Conversation menu has always had Alt+C, so this
        # button never received it. L is free.
        self.clear_files_button = wx.Button(panel, label=tr("C&lear All"))
        attachment_row.Add(self.remove_files_button, 0, wx.RIGHT, pad)
        attachment_row.Add(self.clear_files_button, 0)
        outer.Add(attachment_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, pad)
        self.remove_files_button.Hide()
        self.clear_files_button.Hide()

        selectors = wx.FlexGridSizer(cols=6, vgap=pad, hgap=pad)
        for column in (1, 3, 5):
            selectors.AddGrowableCol(column, 1)

        def selector(label: str, name: str) -> wx.Choice:
            # The label first: on GTK a control is named by the label just before it.
            text = wx.StaticText(panel, label=label)
            choice = wx.Choice(panel)
            choice.SetName(name)
            selectors.Add(text, 0, wx.ALIGN_CENTER_VERTICAL)
            selectors.Add(choice, 1, wx.EXPAND)
            return choice

        # A model identifier is chosen from the provider's catalog.  Keeping
        # this as a Choice prevents a misspelling or a retired model being
        # sent as a request, and gives screen readers the native list model.
        self.model_combo = selector(tr("Model:"), tr("Model"))
        self.account_choice = selector(tr("Account:"), tr("Account"))
        self.profile_choice = selector(tr("Profile:"), tr("Conversation profile"))
        outer.Add(selectors, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, pad)

        panel.SetSizer(outer)

        self.send_button.Bind(wx.EVT_BUTTON, self.on_send)
        self.regenerate_button.Bind(wx.EVT_BUTTON, self.on_regenerate)
        self.stop_button.Bind(wx.EVT_BUTTON, self.on_stop)
        self.add_files_button.Bind(wx.EVT_BUTTON, self.on_add_files)
        self.remove_files_button.Bind(wx.EVT_BUTTON, self.on_remove_files)
        self.clear_files_button.Bind(wx.EVT_BUTTON, self.on_clear_files)
        self.attachment_list.Bind(wx.EVT_LISTBOX, self.on_attachment_selection)
        self.model_combo.Bind(wx.EVT_CHOICE, self.on_model_changed)
        self.account_choice.Bind(wx.EVT_CHOICE, self.on_account_changed)
        self.profile_choice.Bind(wx.EVT_CHOICE, self.on_profile_changed)
        self.transcript.Bind(wx.EVT_SET_FOCUS, self.on_history_focus)
        self.history_list.Bind(wx.EVT_SET_FOCUS, self.on_history_focus)
        self.Bind(wx.EVT_CHILD_FOCUS, self._on_child_focus)
        self.history_list.Bind(wx.EVT_CONTEXT_MENU, self.on_history_context_menu)
        self.history_list.Bind(wx.EVT_KEY_DOWN, self.on_history_list_key_down)
        self.history_list.Bind(wx.EVT_LISTBOX_DCLICK, self.on_read_history_item)
        self.message_input.DragAcceptFiles(True)
        self.message_input.Bind(
            wx.EVT_DROP_FILES, lambda event: self._attach_paths(event.GetFiles())
        )

    def _set_history_view(self, view: str) -> None:
        if view not in {"list", "text"}:
            raise ValueError(tr("Unknown history view: {view}", view=view))
        old_control = self.history_list if self.history_view == "list" else self.transcript
        new_control = self.history_list if view == "list" else self.transcript
        move_focus = old_control.HasFocus()
        self.history_view = view
        if view == "text" and self._pending_transcript:
            self._append_history_text("".join(self._pending_transcript))
            self._pending_transcript.clear()
        self.history_list.Show(view == "list")
        self.transcript.Show(view == "text")
        self.history_list_view_item.Check(view == "list")
        self.history_text_view_item.Check(view == "text")
        new_control.GetParent().Layout()
        if move_focus:
            new_control.SetFocus()

    @staticmethod
    def _history_role_label(role: str, status: str = "") -> str:
        if role == "user":
            return tr("You")
        if role == "assistant" and status == MESSAGE_STOPPED:
            return tr("Assistant, stopped")
        if role == "assistant" and status == MESSAGE_FAILED:
            return tr("Assistant, failed")
        if role == "assistant":
            return tr("Assistant")
        if role == "thinking":
            return tr("Thinking")
        if role == "status":
            return tr("Status")
        if role == "system":
            return tr("System")
        if role == "tool":
            return tr("Tool")
        return role.title()

    def _history_entry_copy_text(self, entry: Message) -> str:
        return f"{entry.content}{self._attachment_display_lines(entry.attachments)}".strip()

    def _history_list_label(self, entry: Message) -> str:
        from session_history import message_time

        return self._history_preview(entry) + message_time(entry.timestamp, self.message_times)

    def _history_preview(self, entry: Message) -> str:
        label = self._history_role_label(entry.role, entry.status)
        if entry.role != "thinking" and len(entry.content) > PREVIEW_LIMIT:
            preview = message_preview(entry.content)
            return f"{label}: {' '.join(preview.split())}"
        if entry.role == "thinking" and len(entry.content) > PREVIEW_LIMIT:
            return tr("{label}: Long message. Press Enter for full text.", label=label)
        words = self._history_entry_copy_text(entry).split()
        if entry.role == "thinking":
            # The thinking runs longer than the answer it precedes, and this
            # line is read out whenever the arrow keys pass over it. It says
            # how much there is; the words themselves are in the text view, and
            # Ctrl+C copies them.
            count = len(words)
            if count == 1:
                return tr("{label}: 1 word, Ctrl+C to copy", label=label)
            return tr("{label}: {count} words, Ctrl+C to copy", label=label, count=count)
        text = " ".join(words)
        if not text:
            text = (
                tr("(waiting for response)") if entry.role == "assistant" else tr("(empty message)")
            )
        return f"{label}: {text}"

    def _replace_history_entries(self, entries: list[Message]) -> None:
        selected = self._selected_history_entry()
        previous_index = selected[0] if selected else wx.NOT_FOUND
        self._history_view_index = 0
        self.history_list.SetName(tr("History"))
        self._visible_indices = list(range(len(entries)))
        previous_id = None
        if 0 <= previous_index < len(self.history_entries):
            previous_id = self.history_entries[previous_index].id
        reviewing_list = self._in_history or self.history_list.HasFocus()
        self.history_entries = list(entries)
        self.history_list.Set([self._history_list_label(entry) for entry in self.history_entries])
        self._history_placeholder = False
        if not self.history_entries:
            self._show_history_placeholder()
            return
        selection = wx.NOT_FOUND
        if previous_id is not None:
            for index, entry in enumerate(self.history_entries):
                if entry.id == previous_id:
                    selection = index
                    break
        if selection == wx.NOT_FOUND and reviewing_list and previous_index != wx.NOT_FOUND:
            selection = min(previous_index, len(self.history_entries) - 1)
        if selection == wx.NOT_FOUND:
            selection = len(self.history_entries) - 1
        self.history_list.SetSelection(selection)

    def _show_history_placeholder(self) -> None:
        """Put the one empty-conversation row in, and leave the cursor on it."""
        self.history_list.Set([tr(HISTORY_EMPTY_ROW)])
        self.history_list.SetSelection(0)
        self._history_placeholder = True

    def _drop_history_placeholder(self) -> None:
        """Take it out again before a real entry goes in.

        The list is read by position against `history_entries`, so the
        placeholder has to be gone before anything is appended or inserted, or
        every row afterwards would describe the entry before it.
        """
        if self._history_placeholder:
            self.history_list.Clear()
            self._history_placeholder = False

    def _append_history_entry(self, entry: Message) -> None:
        self.history_entries.append(entry)
        roles = _HISTORY_VIEWS[self._history_view_index][1]
        if roles and entry.role not in roles:
            return
        self._drop_history_placeholder()
        self._visible_indices.append(len(self.history_entries) - 1)
        self.history_list.Append(self._history_list_label(entry))
        if not (self._in_history or self.history_list.HasFocus()):
            self.history_list.SetSelection(len(self._visible_indices) - 1)

    def _record_history_status(self, text: str) -> None:
        """Write a status line into History while a response is still coming."""
        self._insert_history_entry_before_response(Message(role="status", content=text))
        self._append_history_text(f"[{text}]\r\n")

    def _insert_history_entry_before_response(self, entry: Message) -> None:
        """Put an entry into History ahead of the response being streamed.

        The unsaved assistant entry has to stay last, because that is the one
        the streamed text is written into, so anything arriving alongside the
        response goes in front of it rather than on the end. Whatever was
        selected stays selected.
        """
        index = len(self.history_entries)
        last = self.history_entries[-1] if self.history_entries else None
        if last is not None and last.role == "assistant" and last.id is None:
            index -= 1
        selection = wx.NOT_FOUND if self._history_placeholder else self.history_list.GetSelection()
        self.history_entries.insert(index, entry)
        # Only the pending assistant entry can follow the insertion point.
        position = len(self._visible_indices)
        if position and self._visible_indices[-1] == index:
            self._visible_indices[-1] += 1
            position -= 1
        roles = _HISTORY_VIEWS[self._history_view_index][1]
        if roles and entry.role not in roles:
            return
        self._drop_history_placeholder()
        self._visible_indices.insert(position, index)
        index = position
        self.history_list.Insert(self._history_list_label(entry), index)
        if selection != wx.NOT_FOUND:
            # An item inserted in front of the selected one moves it down a
            # place. Some builds follow it on their own; make sure of it either
            # way rather than leaving the selection on a different item.
            wanted = selection + 1 if selection >= index else selection
            if self.history_list.GetSelection() != wanted:
                self.history_list.SetSelection(wanted)

    def _refresh_history_entry(self, entry: Message) -> None:
        """Redraw one entry's line after its content grew."""
        for index in range(len(self._visible_indices) - 1, -1, -1):
            if self.history_entries[self._visible_indices[index]] is entry:
                self.history_list.SetString(index, self._history_list_label(entry))
                return

    def _update_streaming_history_entry(self) -> None:
        if not self.history_entries:
            return
        index = len(self.history_entries) - 1
        entry = self.history_entries[index]
        if entry.role != "assistant" or entry.id is not None:
            return
        previous_length = len(entry.content)
        entry.content = self.assistant_buffer
        if previous_length > PREVIEW_LIMIT:
            return
        if self._visible_indices and self._visible_indices[-1] == index:
            self.history_list.SetString(
                len(self._visible_indices) - 1, self._history_list_label(entry)
            )

    def _selected_history_entry(self) -> tuple[int, Message] | None:
        index = self.history_list.GetSelection()
        if index == wx.NOT_FOUND or index >= len(self._visible_indices):
            return None
        index = self._visible_indices[index]
        return index, self.history_entries[index]

    def _switch_history_view(self, step: int) -> None:
        selected = self._selected_history_entry()
        anchor = selected[0] if selected else len(self.history_entries) - 1
        self._history_view_index = (self._history_view_index + step) % len(_HISTORY_VIEWS)
        name, roles = _HISTORY_VIEWS[self._history_view_index]
        self._visible_indices = [
            i for i, entry in enumerate(self.history_entries) if not roles or entry.role in roles
        ]
        # The list keeps the name it was created with. The group is spoken
        # by the announcement at the end of this method; putting it in the
        # control's name made every later focus landing announce a
        # different control.
        self.history_list.Set(
            [self._history_list_label(self.history_entries[i]) for i in self._visible_indices]
        )
        self._history_placeholder = False
        if self._visible_indices:
            position = next(
                (i for i, index in enumerate(self._visible_indices) if index >= anchor),
                len(self._visible_indices) - 1,
            )
            self.history_list.SetSelection(position)
        else:
            self._show_history_placeholder()
            if self.history_entries:
                self.history_list.SetString(0, tr("No messages in this group."))
        self._speak(tr("{name}, {count} messages", name=tr(name), count=len(self._visible_indices)))

    def on_history_context_menu(self, event: wx.ContextMenuEvent) -> None:
        position = event.GetPosition()
        if position.x >= 0 and position.y >= 0:
            index = self.history_list.HitTest(self.history_list.ScreenToClient(position))
            if index != wx.NOT_FOUND:
                self.history_list.SetSelection(index)
        selected = self._selected_history_entry()
        if selected is None:
            self.SetStatusText(tr("There is no history item to copy or edit."))
            return

        menu = wx.Menu()
        read_item = menu.Append(wx.ID_ANY, menu_label("&Read full message…"))
        copy_item = menu.Append(wx.ID_COPY, menu_label("&Copy"))
        code_item = menu.Append(wx.ID_ANY, menu_label("C&opy Code Block"))
        edit_item = menu.Append(wx.ID_EDIT, menu_label("&Edit..."))
        delete_item = menu.Append(wx.ID_DELETE, menu_label("&Delete message...\tDelete"))
        tail_item = menu.Append(wx.ID_ANY, menu_label("Delete from &here...\tShift+Delete"))
        branch_item = menu.Append(wx.ID_ANY, menu_label("&Branch from Here"))
        retry_item = menu.Append(wx.ID_ANY, menu_label("Re&try from Here"))
        compacting = wx.Menu()
        compact_item = compacting.Append(wx.ID_ANY, menu_label("&Compact Conversation...\tCtrl+K"))
        auto = compacting.AppendCheckItem(
            wx.ID_ANY,
            menu_label("Automatically compact this chat after 100 messages (uses API credits)"),
        )
        auto.Check(self._auto_compact)
        threshold = compacting.AppendCheckItem(
            wx.ID_ANY, tr("Compact at a percentage of estimated context (uses API credits)...")
        )
        threshold.Check(bool(self._context_threshold))
        auto.Enable(not self._saving_compaction and not self._recovery_busy)
        threshold.Enable(not self._saving_compaction and not self._recovery_busy)
        compacting.Bind(wx.EVT_MENU, self._set_context_threshold, threshold)
        menu.AppendSubMenu(compacting, menu_label("Co&mpacting"))
        speech = wx.Menu()
        for mode in _SPEECH_MODES:
            item = speech.AppendRadioItem(wx.ID_ANY, tr(mode))
            item.Check(mode == self._speech_mode)
            speech.Bind(wx.EVT_MENU, lambda _event, value=mode: self._set_speech_mode(value), item)
        menu.AppendSubMenu(speech, menu_label("Response &speech"))
        computer_item = menu.Append(wx.ID_ANY, menu_label("Comp&uter Use..."))
        _, entry = selected
        edit_item.Enable(entry.id is not None and entry.role != "status" and not self.generating)
        can_recover = entry.id is not None and not self.generating and not self._recovery_busy
        delete_item.Enable(can_recover)
        tail_item.Enable(can_recover)
        menu.Bind(wx.EVT_MENU, lambda _: self._delete_selected(False), delete_item)
        menu.Bind(wx.EVT_MENU, lambda _: self._delete_selected(True), tail_item)
        branch_item.Enable(can_recover and entry.role in {"user", "assistant"})
        retry_item.Enable(can_recover and entry.role == "user")
        compact_item.Enable(
            not self.generating
            and not self._recovery_busy
            and self.current_conversation_id is not None
        )
        computer_item.Enable(not self.generating and self.current_conversation_id is not None)
        menu.Bind(wx.EVT_MENU, self.on_read_history_item, read_item)
        menu.Bind(wx.EVT_MENU, self.on_copy_history_item, copy_item)
        menu.Bind(wx.EVT_MENU, self.on_copy_code_block, code_item)
        menu.Bind(wx.EVT_MENU, self.on_edit_history_item, edit_item)
        menu.Bind(wx.EVT_MENU, self.on_branch_history_item, branch_item)
        menu.Bind(wx.EVT_MENU, self.on_retry_history_item, retry_item)
        compacting.Bind(wx.EVT_MENU, self._set_message_threshold, auto)
        compacting.Bind(wx.EVT_MENU, self.on_compact_history_item, compact_item)
        menu.Bind(wx.EVT_MENU, self.on_computer_use_item, computer_item)
        try:
            self.history_list.PopupMenu(menu)
        finally:
            menu.Destroy()

    @property
    def _computer_tool_definitions(self) -> list[dict[str, Any]]:
        from computer_tools import TOOL_DEFINITIONS

        return TOOL_DEFINITIONS

    def _computer_use_executor(self):
        """The turn executor when computer use is on for this conversation."""
        conversation_id = self.current_conversation_id
        entry = self._computer_sessions.get(conversation_id or -1)
        if entry is None or entry.stopped.is_set() or self.generation_cancel is None:
            return None
        return entry.executor(self.generation_cancel.is_set)

    def on_computer_use_item(self, event: wx.CommandEvent | None) -> None:
        """Start (or stop) computer use for this conversation. Opt-in only."""
        conversation_id = self.current_conversation_id
        if conversation_id is None:
            self._speak(tr("Start a chat first."))
            return
        current = self._computer_sessions.pop(conversation_id, None)
        if current is not None and not current.stopped.is_set():
            current.stop()
            self._speak(tr("Computer use stopped for this conversation."))
            self.SetStatusText(tr("Computer use stopped for this conversation."))
            return
        from computer_dialog import show_computer_use_dialog

        drive = show_computer_use_dialog(self, self._speak)
        if drive is not None:
            self._computer_sessions[conversation_id] = drive
            self.SetStatusText(tr("Computer use is on for this conversation."))

    def _save_compaction(self, tokens: int, messages: bool) -> None:
        conversation = self.current_conversation_id
        if conversation is None:
            # The conversation row will be created on first send.
            self._context_threshold, self._auto_compact = tokens, messages
            return
        self._saving_compaction = True

        def done(_result, error):
            self._saving_compaction = False
            if not self or self.current_conversation_id != conversation:
                return
            if error:
                self._speak(tr("Could not save automatic compaction: {error}", error=error))
            else:
                self._context_threshold, self._auto_compact = tokens, messages

        self._compaction_tasks.start(
            lambda: self.db.set_compaction(conversation, tokens, messages), done
        )

    def _set_message_threshold(self, event: wx.CommandEvent) -> None:
        self._save_compaction(0, event.IsChecked())

    def _set_context_threshold(self, event: wx.CommandEvent) -> None:
        if not event.IsChecked():
            self._save_compaction(0, False)
            return
        self._with_model_details(
            lambda _account, _model, details: self._ask_threshold(details.get("context_window"))
        )

    def _ask_threshold(self, window: int | None) -> None:
        title = tr("Automatic compaction")
        size = window or wx.GetNumberFromUser(
            tr("Enter your model’s context window in tokens."),
            tr("Tokens"),
            title,
            128000,
            1000,
            10000000,
            self,
        )
        if size < 0:
            return
        percent = wx.GetNumberFromUser(
            tr(
                "Estimate text at four characters per token, excluding attachments. Summaries use credits."
            ),
            tr("Percent full"),
            title,
            80,
            1,
            100,
            self,
        )
        if percent > 0:
            self._save_compaction(max(1, size * percent // 100), False)

    def _should_compact(self) -> bool:
        if self._context_threshold:
            # Keep the six most recent entries and reduce the rest to a summary.
            if len(self.history_entries) <= 7:
                return False
            characters = len(self.current_system_prompt) + sum(
                len(entry.content)
                for entry in self.history_entries
                if entry.role in ("assistant", "user")
            )
            return characters >= 4 * self._context_threshold
        return self._auto_compact and len(self.history_entries) >= 100

    def on_compact_history_item(self, event: wx.CommandEvent | None) -> None:
        """Summarize older messages, keep the last few, preserve the original."""
        source_id = self.current_conversation_id
        if self.generating or self._recovery_busy or source_id is None:
            return
        if len(self.history_entries) < 4:
            self.SetStatusText(tr("This conversation is too short to compact."))
            self._speak(tr("This conversation is too short to compact."))
            return
        profile = deepcopy(self.current_profile)
        keep_last_n = 6
        self._recovery_busy = True
        self.send_button.Disable()
        self._speak(tr("Compacting this conversation. The original will stay unchanged."))

        def work():
            messages = self.db.list_messages(source_id)
            if len(messages) < 4:
                raise ValueError(tr("This conversation is too short to compact."))
            source = self.db.get_conversation(source_id)
            if source is None:
                raise ValueError(tr("The source conversation no longer exists."))
            account = (
                self.db.get_account(source.account_id) if source.account_id is not None else None
            )
            if account is None:
                raise ValueError(tr("This conversation has no account to summarize with."))
            model = source.model or account.default_model
            if not model:
                raise ValueError(tr("This conversation has no model to summarize with."))
            history_text = "\n\n".join(f"{message.role}: {message.content}" for message in messages)
            settings = GenerationSettings(
                model=model,
                messages=[
                    {
                        "role": "system",
                        "content": "Summarize this conversation for continuation. Keep "
                        "facts, names, decisions and open tasks; drop wording.",
                    },
                    {"role": "user", "content": history_text},
                ],
                streaming=False,
            )
            settings.tools_disabled = True
            cancel = Event()
            service = GenerationService(self.credentials)
            summary = "".join(
                event.text
                for event in service.generate(account, settings, cancel)
                if event.kind == "text" and event.text
            ).strip()
            if not summary:
                raise ValueError(tr("The summary came back empty; the original is unchanged."))
            new_id = self.db.compact_conversation(
                source_id, keep_last_n, summary, tr("{title} (compacted)", title=source.title)
            )
            conversation = self.db.get_conversation(new_id)
            new_messages = self.db.list_messages(new_id)
            models = self.model_service.cached_models(account, self.model_order)
            return conversation, new_messages, models

        def done(result, error):
            if self.closing:
                return
            self._recovery_busy = False
            self.send_button.Enable(not self.generating)
            if error:
                text = tr("Could not compact the conversation: {error}", error=error)
            elif (
                self.generating
                or self.current_conversation_id != source_id
                or self.message_input.GetValue()
                or self.pending_attachments
                or self._loading_files
            ):
                text = tr(
                    "Compacted copy saved in Recent Conversations. Your current draft is unchanged."
                )
            else:
                conversation, new_messages, models = result
                auto, mode, threshold = (
                    self._auto_compact,
                    self._speech_mode,
                    self._context_threshold,
                )
                self._show_conversation(conversation, profile, new_messages, models)
                self._auto_compact = auto
                self._context_threshold = threshold
                self._set_speech_mode(mode)
                text = tr("Compacted conversation ready. The original is unchanged.")
            self.SetStatusText(text)
            self._speak(text)

        self._recovery_tasks.start(work, done)

    def on_branch_history_item(self, event: wx.CommandEvent | None) -> None:
        self._recover_history_item(retry=False)

    def on_retry_history_item(self, event: wx.CommandEvent | None) -> None:
        self._recover_history_item(retry=True)

    def _recover_history_item(self, *, retry: bool) -> None:
        selected = self._selected_history_entry()
        if self.generating or self._recovery_busy or selected is None:
            return
        index, entry = selected
        source_id = self.current_conversation_id
        if source_id is None or entry.id is None or entry.role not in {"user", "assistant"}:
            return
        if retry and entry.role != "user":
            return
        if self.message_input.GetValue() or self.pending_attachments:
            self._speak(tr("Save or send your draft before branching this conversation."))
            return
        boundary = entry.id
        if retry:
            boundary = next(
                (
                    message.id
                    for message in reversed(self.history_entries[:index])
                    if message.id is not None
                ),
                None,
            )
        prompt = entry.content if retry else ""
        attachments = deepcopy(entry.attachments) if retry else []
        profile = deepcopy(self.current_profile)
        self._recovery_busy = True
        self.send_button.Disable()
        self._speak(tr("Preparing a conversation copy. The original will stay unchanged."))

        def work():
            source = self.db.get_conversation(source_id)
            if source is None:
                raise ValueError(tr("The source conversation no longer exists."))
            title = (
                tr("{title} (retry)", title=source.title)
                if retry
                else tr("{title} (branch)", title=source.title)
            )
            new_id = self.db.branch_conversation(source_id, boundary, title)
            conversation = self.db.get_conversation(new_id)
            messages = self.db.list_messages(new_id)
            account = (
                self.db.get_account(source.account_id) if source.account_id is not None else None
            )
            models = self.model_service.cached_models(account, self.model_order) if account else []
            return conversation, messages, models

        def done(result, error):
            if self.closing:
                return
            self._recovery_busy = False
            self.send_button.Enable(not self.generating)
            if error:
                text = tr("Could not copy the conversation: {error}", error=error)
            elif (
                self.generating
                or self.current_conversation_id != source_id
                or self.message_input.GetValue()
                or self.pending_attachments
            ):
                text = tr(
                    "Conversation copy saved in Recent Conversations. Your current draft is unchanged."
                )
            else:
                conversation, messages, models = result
                self._show_conversation(conversation, profile, messages, models)
                self.message_input.SetValue(prompt)
                self.pending_attachments = attachments
                self._refresh_attachment_list()
                self.message_input.SetInsertionPointEnd()
                self.message_input.SetFocus()
                text = (
                    tr("Retry ready. Edit the message, then Send.")
                    if retry
                    else tr("Branch ready. The original is unchanged.")
                )
            self.SetStatusText(text)
            self._speak(text)

        self._recovery_tasks.start(work, done)

    def on_read_history_item(self, event: wx.Event) -> None:
        from blindpilot_app import ReadView

        selected = self._selected_history_entry()
        if selected is None:
            return
        index, entry = selected
        title = tr(
            "{label}, message {number}",
            label=self._history_role_label(entry.role, entry.status),
            number=index + 1,
        )
        content = entry.content + self._attachment_display_lines(entry.attachments)
        details = _usage_text(entry.usage)
        if details:
            content += "\n\n" + details
        with ReadView(self, content, title) as dialog:
            dialog.ShowModal()
        self._keep_history_selection_on_focus = True
        self.history_list.SetFocus()

    def _delete_selected(self, following: bool) -> None:
        selected = self._selected_history_entry()
        conversation = self.current_conversation_id
        if (
            not selected
            or selected[1].id is None
            or conversation is None
            or self.generating
            or self._recovery_busy
        ):
            self._speak(tr("Select a saved message when the chat is idle."))
            return
        message_id = selected[1].id
        question = (
            tr("Permanently delete this message and all later messages, including attachments?")
            if following
            else tr("Permanently delete this message and its attachments?")
        )
        if (
            wx.MessageBox(
                question, tr("Delete message"), wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self
            )
            != wx.YES
        ):
            return
        if self.generating or self.current_conversation_id != conversation:
            # A remote message can start a reply here while the question is open.
            self._speak(tr("This chat changed while you were deciding. Nothing was deleted."))
            return
        self._recovery_busy = True
        self.send_button.Disable()

        def work():
            self.db.delete_message(conversation, message_id, following=following)
            return self.db.list_messages(conversation)

        def done(messages, error):
            if self.closing:
                return
            self._recovery_busy = False
            self.send_button.Enable(not self.generating)
            if error:
                self._speak(tr("Could not update history. {error}", error=error))
                return
            if self.current_conversation_id == conversation:
                self._render_conversation(messages=messages)
                self.regenerate_button.Enable(bool(messages and messages[-1].role == "assistant"))
            self._speak(tr("Messages deleted.") if following else tr("Message deleted."))

        self._recovery_tasks.start(work, done)

    def on_history_list_key_down(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_DELETE and event.GetModifiers() in (
            wx.MOD_NONE,
            wx.MOD_SHIFT,
        ):
            self._delete_selected(event.ShiftDown())
            return
        if event.GetKeyCode() in (wx.WXK_LEFT, wx.WXK_RIGHT) and not event.GetModifiers():
            self._switch_history_view(1 if event.GetKeyCode() == wx.WXK_RIGHT else -1)
            return
        if event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self.on_read_history_item(event)
            return
        if event.GetKeyCode() in (ord("C"), ord("c")) and event.ControlDown():
            self.on_copy_history_item(None)
            return
        event.Skip()

    def on_copy_history_item(self, event: wx.CommandEvent | None) -> None:
        selected = self._selected_history_entry()
        if selected is None:
            self.SetStatusText(tr("There is no history item to copy."))
            return
        _, entry = selected
        self._copy_entry(entry)

    def on_copy_code_block(self, event: wx.CommandEvent | None) -> None:
        """Copy the selected message's code alone, asking which of several."""
        selected = self._selected_history_entry()
        if selected is None:
            return
        blocks = collect_items([("", selected[1].content)], "code")
        if not blocks:
            self._speak(tr("This message has no code blocks."))
            return
        code = choose_code_block(self, blocks)
        if code is not None:
            self._speak(
                tr("Code block copied")
                if self._copy_text(code)
                else tr("Error: Could not access clipboard")
            )

    def _copy_entry(self, entry: Message) -> None:
        self.SetStatusText(
            tr("History item copied.")
            if self._copy_text(self._history_entry_copy_text(entry))
            else tr("Could not copy the history item.")
        )

    @staticmethod
    def _copy_text(text: str) -> bool:
        data = wx.TextDataObject(text)
        if not wx.TheClipboard.Open():
            return False
        copied = False
        try:
            copied = wx.TheClipboard.SetData(data)
            if copied:
                wx.TheClipboard.Flush()
        finally:
            wx.TheClipboard.Close()
        return copied

    def _prompt_for_history_edit(self, entry: Message) -> str | None:
        label = self._history_role_label(entry.role)
        dialog = wx.Dialog(
            self, title=tr("Edit {label}", label=label), size=self.FromDIP(EDIT_DIALOG_SIZE)
        )
        pad_dialog = dialog.FromDIP(PAD_DIALOG)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(
            wx.StaticText(dialog, label=tr("{label} text:", label=label)),
            0,
            wx.LEFT | wx.TOP | wx.RIGHT,
            pad_dialog,
        )
        text = wx.TextCtrl(dialog, style=wx.TE_MULTILINE | wx.TE_RICH2)
        text.SetName(tr("{label} text", label=label))
        text.SetValue(entry.content)
        outer.Add(text, 1, wx.EXPAND | wx.LEFT | wx.TOP | wx.RIGHT, pad_dialog)
        buttons = dialog.CreateSeparatedButtonSizer(wx.OK | wx.CANCEL)
        if buttons is not None:
            outer.Add(buttons, 0, wx.EXPAND | wx.ALL, pad_dialog)
        dialog.SetSizer(outer)
        dialog.SetMinSize(dialog.FromDIP(EDIT_DIALOG_MIN_SIZE))
        dialog.CentreOnParent()
        text.SetFocus()
        try:
            if dialog.ShowModal() != wx.ID_OK:
                return None
            return text.GetValue()
        finally:
            dialog.Destroy()

    def on_edit_history_item(self, event: wx.CommandEvent | None) -> None:
        selected = self._selected_history_entry()
        if selected is None:
            self.SetStatusText(tr("There is no history item to edit."))
            return
        _, entry = selected
        if entry.id is None or entry.role == "status":
            self.SetStatusText(tr("This history item cannot be edited."))
            return
        if self.generating:
            self.SetStatusText(tr("Stop generation before editing history."))
            return
        if self._recovery_busy:
            self._speak(tr("Wait for the history update to finish."))
            return
        replacement = self._prompt_for_history_edit(entry)
        if replacement is None:
            self._keep_history_selection_on_focus = True
            self.history_list.SetFocus()
            return
        message_id = int(entry.id)
        self.db.update_message_content(message_id, replacement)
        if self.generating:
            # A remote message started a reply while the dialog was open, and
            # rebuilding the list now would drop the row it streams into.
            entry.content = replacement
            self._refresh_history_entry(entry)
        else:
            self._render_conversation()
        for new_index, candidate in enumerate(self.history_entries):
            if candidate.id == message_id:
                self.history_list.SetSelection(new_index)
                break
        if self.history_view == "list":
            self._keep_history_selection_on_focus = True
            self.history_list.SetFocus()
        self.SetStatusText(tr("History item updated."))

    @staticmethod
    def _format_file_size(size: int) -> str:
        value = float(size)
        for unit in ("bytes", "KB", "MB", "GB"):
            if value < 1024 or unit == "GB":
                if unit == "bytes":
                    return tr("{count} bytes", count=int(value))
                return f"{value:.1f} {unit}"
            value /= 1024
        return tr("{count} bytes", count=size)

    def _refresh_attachment_list(self) -> None:
        labels = []
        for attachment in self.pending_attachments:
            location = attachment.source_path or attachment.filename
            labels.append(f"{location}, {self._format_file_size(len(attachment.data))}")
        self.attachment_list.Set(labels)
        has_attachments = bool(self.pending_attachments)
        visibility_changed = self.attachment_list.IsShown() != has_attachments
        self.attachment_label.Show(has_attachments)
        self.attachment_list.Show(has_attachments)
        self.remove_files_button.Show(has_attachments)
        self.clear_files_button.Show(has_attachments)
        self.clear_files_button.Enable(has_attachments and not self.generating)
        self.remove_files_button.Enable(False)
        if visibility_changed:
            self.attachment_list.GetParent().Layout()

    def on_add_files(self, event: wx.CommandEvent) -> None:
        dialog = wx.FileDialog(
            self,
            message=tr("Attach files"),
            wildcard=tr("All files (*.*)") + "|*.*",
            style=wx.FD_OPEN | wx.FD_MULTIPLE | wx.FD_FILE_MUST_EXIST,
        )
        try:
            if dialog.ShowModal() != wx.ID_OK:
                self.add_files_button.SetFocus()
                return
            selected_paths = dialog.GetPaths()
        finally:
            dialog.Destroy()

        self._attach_paths(selected_paths)

    def _paste_attachment(self) -> bool:
        if self.generating or self._loading_files or not wx.TheClipboard.Open():
            return False
        try:
            files = wx.FileDataObject()
            if wx.TheClipboard.IsSupported(
                wx.DataFormat(wx.DF_FILENAME)
            ) and wx.TheClipboard.GetData(files):
                self._attach_paths(files.GetFilenames())
                return True
            # Excel and Word put a picture of the text beside the text itself.
            if wx.TheClipboard.IsSupported(wx.DataFormat(wx.DF_UNICODETEXT)):
                return False
            bitmap = wx.BitmapDataObject()
            if not wx.TheClipboard.IsSupported(
                wx.DataFormat(wx.DF_BITMAP)
            ) or not wx.TheClipboard.GetData(bitmap):
                return False
            image = bitmap.GetBitmap()
        finally:
            wx.TheClipboard.Close()
        if not image.IsOk():
            return False
        output = io.BytesIO()
        if not image.ConvertToImage().SaveFile(output, wx.BITMAP_TYPE_PNG):
            self._speak(tr("Could not attach the clipboard image."))
            return True
        if (
            output.tell() + sum(len(a.data) for a in self.pending_attachments)
            > MAX_TOTAL_ATTACHMENT_BYTES
        ):
            self._speak(tr("This image would exceed the 100 MB attachment limit."))
            return True
        name = f"Clipboard-{len(self.pending_attachments) + 1}.png"
        self.pending_attachments.append(
            MessageAttachment(filename=name, mime_type="image/png", data=output.getvalue())
        )
        self._refresh_attachment_list()
        self._speak(tr("Attached {name}.", name=name))
        return True

    def _attach_paths(self, paths: list[str]) -> None:
        if self.generating or self._loading_files or not paths:
            self._speak(tr("Cannot attach files right now."))
            return
        existing = {a.source_path.casefold() for a in self.pending_attachments}
        remaining = MAX_TOTAL_ATTACHMENT_BYTES - sum(len(a.data) for a in self.pending_attachments)
        conversation = self.current_conversation_id
        self._loading_files = True
        draft = self.pending_attachments.copy()
        self.add_files_button.Disable()

        def done(result, error):
            self._loading_files = False
            self.add_files_button.Enable(not self.generating)
            if (
                error
                or self.generating
                or conversation != self.current_conversation_id
                or draft != self.pending_attachments
            ):
                self._speak(error or tr("Conversation changed. Files were not attached."))
                return
            added, errors = result
            self.pending_attachments.extend(added)
            self._refresh_attachment_list()
            if added:
                self.attachment_list.SetSelection(len(self.pending_attachments) - 1)
                self.on_attachment_selection(None)
                total = len(self.pending_attachments)
                text = (
                    tr("Added 1 file. {total} attached.", total=total)
                    if len(added) == 1
                    else tr("Added {count} files. {total} attached.", count=len(added), total=total)
                )
                self.SetStatusText(text)
                self._speak(text)
            if errors:
                wx.MessageBox(
                    "\n".join(errors), tr("Could Not Attach Files"), wx.OK | wx.ICON_ERROR, self
                )

        self._attachment_tasks.start(lambda: _read_attachments(paths, existing, remaining), done)

    def on_attachment_selection(self, event: wx.CommandEvent | None) -> None:
        self.remove_files_button.Enable(
            bool(self.attachment_list.GetSelections()) and not self.generating
        )
        if event is not None:
            event.Skip()

    def on_remove_files(self, event: wx.CommandEvent) -> None:
        selections = list(self.attachment_list.GetSelections())
        if not selections:
            self.attachment_list.SetFocus()
            return
        next_index = min(selections[0], len(self.pending_attachments) - len(selections) - 1)
        for index in reversed(selections):
            del self.pending_attachments[index]
        if not self.pending_attachments:
            # Before the refresh hides the control that has focus.
            self.add_files_button.SetFocus()
        self._refresh_attachment_list()
        if self.pending_attachments:
            next_index = max(0, min(next_index, len(self.pending_attachments) - 1))
            self.attachment_list.SetSelection(next_index)
            self.on_attachment_selection(None)
            self.attachment_list.SetFocus()
        count = len(self.pending_attachments)
        self.SetStatusText(
            tr("1 file attached.") if count == 1 else tr("{count} files attached.", count=count)
        )

    def on_clear_files(self, event: wx.CommandEvent) -> None:
        self.pending_attachments.clear()
        self.add_files_button.SetFocus()
        self._refresh_attachment_list()
        self.SetStatusText(tr("Attachments cleared."))

    def selected_account(self) -> Account | None:
        index = self.account_choice.GetSelection()
        if index == wx.NOT_FOUND or index >= len(self.accounts):
            return None
        return self.accounts[index]

    def selected_profile(self) -> Profile | None:
        index = self.profile_choice.GetSelection()
        if index <= 0:
            return None
        profile_index = index - 1
        if profile_index >= len(self.profiles):
            return None
        return self.profiles[profile_index]

    def reload_accounts(self) -> None:
        previous = self.selected_account()
        previous_id = previous.id if previous else None
        chosen_model = self.model_combo.GetStringSelection()
        self.accounts = self.db.list_accounts()
        self.account_choice.Set([account.name for account in self.accounts])
        selection = wx.NOT_FOUND
        if previous_id is not None:
            for index, account in enumerate(self.accounts):
                if account.id == previous_id:
                    selection = index
                    break
        if selection == wx.NOT_FOUND and self.accounts:
            # Nothing was selected before, so this is the window opening: the
            # account marked as the default is the one to open on, and the
            # first alphabetically only where no default has been marked.
            selection = self._default_index(self.accounts, 0)
        if selection != wx.NOT_FOUND:
            self.account_choice.SetSelection(selection)
            account = self.accounts[selection]
            # The model picked here outlives a look at the Accounts window. Only
            # a new default, set there with no conversation open, replaces it.
            keep = (
                previous is not None
                and account.id == previous_id
                and (
                    self.current_conversation_id is not None
                    or account.default_model == previous.default_model
                )
            )
            self.load_cached_models(chosen_model if keep else "")
        else:
            self.model_combo.Set([])

    def reload_profiles(self) -> None:
        previous = self.selected_profile().id if self.profiles and self.selected_profile() else None
        self.profiles = self.db.list_profiles()
        self.profile_choice.Set([tr("No profile")] + [profile.name for profile in self.profiles])
        # "No profile" is row zero, so a profile's own row is its index plus
        # one -- and a fallback of -1 lands back on "No profile" where nothing
        # has been marked as the default.
        selection = self._default_index(self.profiles, -1) + 1
        if previous is not None:
            for index, profile in enumerate(self.profiles, start=1):
                if profile.id == previous:
                    selection = index
                    break
        self.profile_choice.SetSelection(selection)

    @staticmethod
    def _default_index(items: Sequence[Any], fallback: int) -> int:
        """Where the one marked as the default sits, or *fallback* if none is.

        The database keeps at most one of them marked, so the first match is
        the only match, and the fallback is what the window did before there
        were defaults to honour.
        """
        for index, item in enumerate(items):
            if getattr(item, "is_default", False):
                return index
        return fallback

    def load_cached_models(
        self, preferred_model: str = "", *, models: list[str] | None = None
    ) -> None:
        account = self.selected_account()
        if not account or account.id is None:
            self.model_combo.Set([])
            return
        if models is None:
            models = self.model_service.cached_models(account, self.model_order)
        if models != self.model_combo.GetItems():
            self.model_combo.Set(models)
        preferred = preferred_model or account.default_model
        selected = self.model_combo.FindString(preferred) if preferred else wx.NOT_FOUND
        self._missing_model = preferred if selected == wx.NOT_FOUND else ""
        if selected != wx.NOT_FOUND:
            self.model_combo.SetSelection(selected)
        elif models:
            self.model_combo.SetSelection(0)
        self._refresh_openai_models(account)

    def _refresh_openai_models(self, account: Account) -> None:
        """Re-read OpenAI and ChatGPT models once per run, in the background.

        The saved list is otherwise only as new as the last Refresh Models, so
        a model released since was missing and the first one listed was used.
        """
        account_id = int(account.id or 0)
        if (
            account.provider not in {PROVIDER_CHATGPT, PROVIDER_OPENAI}
            or account_id in self._models_read
        ):
            return
        self._models_read.add(account_id)

        def work() -> None:
            try:
                self.model_service.refresh_models(account)
                models = self.model_service.cached_models(account, self.model_order)
            except Exception:
                logger.info("Could not refresh the account's models", exc_info=True)
                return
            if not self.closing:
                wx.CallAfter(self._apply_refreshed_models, account_id, models)

        threading.Thread(target=work, daemon=True).start()

    def _apply_refreshed_models(self, account_id: int, models: list[str]) -> None:
        if self.closing or not self:
            return
        current = self.selected_account()
        if current is None or current.id != account_id:
            return
        chosen = self.model_combo.GetStringSelection()
        wanted = self._missing_model
        # Only a model nobody picked gives way to the one that was missing.
        if wanted and self.model_combo.GetSelection() <= 0:
            chosen = wanted
        self.load_cached_models(chosen, models=models)

    def set_model_order(self, order: str) -> None:
        """Reorder the current account's model list without changing its pick."""
        if order not in {"newest", "oldest", "name_ascending", "name_descending"}:
            order = "newest"
        self.model_order = order
        current = self.model_combo.GetStringSelection()
        self.load_cached_models(current)

    def _with_model_details(self, show) -> None:
        account, model = self.selected_account(), self.model_combo.GetStringSelection()
        conversation = self.current_conversation_id
        if not account or not model:
            self._speak(tr("Select a model first."))
            return

        def done(details, error):
            if (
                not self
                or not self.IsShownOnScreen()
                or self.current_conversation_id != conversation
            ):
                return
            if self.selected_account() != account or self.model_combo.GetStringSelection() != model:
                return
            if error:
                self._speak(error)
            else:
                show(account, model, details)

        self._model_tasks.start(lambda: self.model_service.model_details(account, model), done)

    def choose_effort(self) -> None:
        self._with_model_details(self._pick_effort)

    def _pick_effort(self, account: Account, model: str, details: dict[str, Any]) -> None:
        levels = available_efforts(account, model, details)
        if not levels:
            self._speak(
                tr("No thinking levels are known for {model}. Try Refresh Models.", model=model)
            )
            return
        options = ("", *levels)
        labels = [tr(REASONING_EFFORT_LABELS[level]) for level in options]
        profile = (
            self.current_profile
            if self.current_conversation_id is not None
            else self.selected_profile()
        )
        key = (account.id, model)
        current = self._efforts.get(key, profile.openrouter.reasoning_effort if profile else "")
        with wx.SingleChoiceDialog(self, model, tr("Thinking effort"), labels) as dialog:
            dialog.SetSelection(options.index(current) if current in options else 0)
            if dialog.ShowModal() != wx.ID_OK:
                return
            index = dialog.GetSelection()
        self._efforts[key] = options[index]
        self._speak(tr("Thinking effort: {level}.", level=labels[index]))

    def search_models(self) -> None:
        account = self.selected_account()
        models = self.model_combo.GetItems()
        if not account or account.id is None or not models:
            self._speak(tr("No models available. Try Refresh Models."))
            return
        account_id = account.id

        def work():
            catalog = self.db.model_catalog(account_id)
            return [
                (model, describe_model(account, model, catalog.get(model, {}))) for model in models
            ]

        def done(rows, error):
            if not self or not self.IsShownOnScreen() or self.selected_account() != account:
                return
            if error:
                self._speak(error)
                return
            with ModelPicker(self, rows, self.model_combo.GetStringSelection()) as picker:
                if picker.ShowModal() != wx.ID_OK:
                    return
                model = picker.selected_model()
            if (
                self.selected_account() == account
                and model
                and self.model_combo.SetStringSelection(model)
            ):
                self.on_model_changed(wx.CommandEvent())

        self._model_tasks.start(work, done)

    def on_model_changed(self, event: wx.CommandEvent) -> None:
        # A deliberate choice, even the first row, wins over a pending refresh.
        self._missing_model = ""
        event.Skip()

    def on_account_changed(self, event: wx.CommandEvent) -> None:
        self.load_cached_models()
        event.Skip()

    def apply_selected_profile(self) -> None:
        """Move the account and model pickers to the ones this profile names.

        Shared by the two ways a profile becomes the selected one -- picked
        from the list, or restored at startup because it is the default -- so
        that a profile means the same thing either way. It said the same thing
        either way before only in the picker: the account and the model were
        moved for a profile chosen by hand and left alone for the same profile
        restored as the default, and the conversation was then created on
        whatever account happened to be showing.
        """
        profile = self.selected_profile()
        if profile is None:
            return
        if profile.default_account_id is not None:
            for index, account in enumerate(self.accounts):
                if account.id == profile.default_account_id:
                    self.account_choice.SetSelection(index)
                    self.load_cached_models(profile.default_model)
                    return
            # The account it named is gone. Its model is still worth applying;
            # the one on screen belongs to whichever account is selected now.
            if profile.default_model:
                selected = self.model_combo.FindString(profile.default_model)
                if selected != wx.NOT_FOUND:
                    self.model_combo.SetSelection(selected)
            return
        if profile.default_model:
            selected = self.model_combo.FindString(profile.default_model)
            if selected != wx.NOT_FOUND:
                self.model_combo.SetSelection(selected)

    def on_profile_changed(self, event: wx.CommandEvent) -> None:
        self.apply_selected_profile()
        if self.current_conversation_id is not None:
            self.SetStatusText(tr("Profile selection will apply to the next new conversation."))
        event.Skip()

    def on_accounts(self, event: wx.CommandEvent) -> None:
        # The dialog announces its own changes -- which Account Codex runs on,
        # for one -- so it is handed the same two paths Chat mode uses: the
        # status bar behind it, and the screen reader.
        dialog = AccountsDialog(
            self,
            self.db,
            self.credentials,
            self.model_service,
            self.SetStatusText,
            self._speak,
        )
        try:
            dialog.ShowModal()
        finally:
            dialog.Destroy()
        self.reload_accounts()
        self.reload_profiles()

    def on_conversations(self, event: wx.CommandEvent) -> None:
        """Pick a past conversation and carry on with it."""
        if self.generating:
            wx.MessageBox(
                tr("Stop the current generation before opening another conversation."),
                tr("Recent Conversations"),
                wx.OK | wx.ICON_INFORMATION,
                self,
            )
            return
        dialog = ConversationsDialog(self, self.db, speak=self._speak)
        try:
            if dialog.ShowModal() != wx.ID_OK or dialog.chosen is None:
                return
            chosen_id = dialog.chosen.id
        finally:
            dialog.Destroy()
        self.open_conversation(chosen_id)

    def open_conversation(self, conversation_id: int) -> None:
        """Carry on with a conversation that was started earlier.

        Everything comes off the conversation rather than off the pickers: the
        profile it was started on, the system prompt it was started with, and
        the account and model it was talking to. The pickers are then moved to
        match, so the window is not showing one thing while the next message
        goes somewhere else -- which is the whole reason the conversation
        carries them.
        """
        conversation = self.db.get_conversation(conversation_id)
        if conversation is None:
            self.SetStatusText(tr("That conversation is no longer there."))
            return
        # The profile as it stands now, for the settings the conversation did
        # not snapshot. It is None where the profile has since been deleted,
        # and the prompt it was started with still applies either way.
        profile = (
            self.db.get_profile(conversation.profile_id)
            if conversation.profile_id is not None
            else None
        )
        account = (
            self.db.get_account(conversation.account_id)
            if conversation.account_id is not None
            else None
        )
        models = self.model_service.cached_models(account, self.model_order) if account else []
        self._show_conversation(
            conversation, profile, self.db.list_messages(conversation_id), models
        )

    def _show_conversation(
        self,
        conversation: Conversation,
        profile: Profile | None,
        messages: list[Message],
        models: list[str],
        *,
        background: bool = False,
    ) -> None:
        self._auto_compact = conversation.compact_messages
        self._context_threshold = conversation.compact_tokens
        self._efforts.clear()
        self._set_speech_mode("Live")
        self.current_conversation_id = conversation.id
        self._set_tab_title(conversation.title)
        self.current_system_prompt = conversation.system_prompt_snapshot
        self.current_profile_id = conversation.profile_id
        self.current_profile = profile
        for index, profile in enumerate(self.profiles, start=1):
            if profile.id == conversation.profile_id:
                self.profile_choice.SetSelection(index)
                break
        else:
            self.profile_choice.SetSelection(0)
        for index, account in enumerate(self.accounts):
            if account.id == conversation.account_id:
                self.account_choice.SetSelection(index)
                break
        else:
            # Its account was deleted, so the account selected here answers next.
            selected = self.selected_account()
            if selected is not None:
                models = self.model_service.cached_models(selected, self.model_order)
        self.load_cached_models(conversation.model, models=models)
        self.regenerating_message_id = None
        self.pending_attachments.clear()
        self._refresh_attachment_list()
        self.message_input.Clear()
        self._render_conversation(messages=messages)
        self.regenerate_button.Enable(bool(messages and messages[-1].role == "assistant"))
        if background:
            return
        said = conversation.title or tr("conversation")
        self.SetStatusText(tr("Opened: {said}", said=said))
        self._speak(tr("Opened {said}", said=said))
        self.message_input.SetFocus()

    def on_profiles(self, event: wx.CommandEvent) -> None:
        dialog = ProfilesDialog(self, self.db)
        try:
            dialog.ShowModal()
        finally:
            dialog.Destroy()
        self.reload_profiles()

    def on_diagnostics(self, event: wx.CommandEvent) -> None:
        dialog = DiagnosticsDialog(self)
        try:
            dialog.ShowModal()
        finally:
            dialog.Destroy()

    def on_refresh_models(self, event: wx.CommandEvent) -> None:
        account = self.selected_account()
        if not account:
            wx.MessageBox(
                tr("Add or select an account first."),
                tr("Refresh Models"),
                wx.OK | wx.ICON_INFORMATION,
                self,
            )
            return
        self.SetStatusText(tr("Refreshing models..."))
        self.refresh_models_item.Enable(False)

        def work() -> None:
            try:
                self.model_service.refresh_models(account)
                models = self.model_service.cached_models(account, self.model_order)
                if not self.closing:
                    wx.CallAfter(self._models_refreshed, account.id, models, None)
            except Exception as exc:
                logger.exception("Model refresh failed for account name=%s", account.name)
                if not self.closing:
                    wx.CallAfter(self._models_refreshed, account.id, [], exc)

        threading.Thread(target=work, daemon=True).start()

    def _models_refreshed(
        self, account_id: int | None, models: list[str], error: Exception | None
    ) -> None:
        if self.closing or not self:
            return
        self.refresh_models_item.Enable(True)
        current = self.selected_account()
        if error:
            self.SetStatusText(tr("Model refresh failed: {error}", error=error))
            wx.MessageBox(str(error), tr("Refresh Models"), wx.OK | wx.ICON_ERROR, self)
            return
        if account_id is not None and current and current.id == account_id:
            self._apply_refreshed_models(account_id, models)
        self.SetStatusText(tr("Model list refreshed. {count} models available.", count=len(models)))

    def on_new_conversation(self, event: wx.CommandEvent | None) -> None:
        if self.generating:
            wx.MessageBox(
                tr("Stop the current generation before starting a new conversation."),
                tr("New Conversation"),
                wx.OK | wx.ICON_INFORMATION,
                self,
            )
            return
        self._forget_conversation()
        self.message_input.Clear()
        self.pending_attachments.clear()
        self._refresh_attachment_list()
        self.SetStatusText(tr("New conversation"))
        self.message_input.SetFocus()

    def _forget_conversation(self) -> None:
        self._efforts.clear()
        self._auto_compact = False
        self._context_threshold = 0
        self._set_speech_mode("Live")
        self.current_conversation_id = None
        self._set_tab_title("")
        self.current_system_prompt = ""
        self.current_profile_id = None
        self.current_profile = None
        self._pending_transcript.clear()
        self.transcript.Clear()
        self._replace_history_entries([])
        self.regenerating_message_id = None
        self._update_regenerate_enabled()

    def database_replaced(self) -> None:
        """Let go of everything read from a database a restore has replaced.

        The numbers held here now mean other conversations, profiles and
        accounts, or none: the next message would join somebody else's chat.
        The unsent message and its files stay.
        """
        for drive in self._computer_sessions.values():
            drive.stop()
        self._computer_sessions.clear()
        _NOTICES_GIVEN.clear()
        self._forget_conversation()
        self.accounts = []
        self.profiles = []
        self.reload_accounts()
        self.reload_profiles()

    def _ensure_conversation(self, first_message: str, account: Account, model: str) -> None:
        # Recent Conversations can delete the open one (Delete, Clear All): then
        # this message starts a new conversation instead of failing on a
        # conversation that is gone.
        if (
            self.current_conversation_id is not None
            and self.db.get_conversation(self.current_conversation_id) is not None
        ):
            return
        profile = self.selected_profile()
        self.current_system_prompt = profile.system_prompt if profile else ""
        self.current_profile_id = profile.id if profile else None
        self.current_profile = profile
        title = " ".join(first_message.split())[:80] or tr("New conversation")
        conversation = Conversation(
            title=title,
            profile_id=self.current_profile_id,
            account_id=account.id,
            model=model,
            system_prompt_snapshot=self.current_system_prompt,
            compact_tokens=self._context_threshold,
            compact_messages=self._auto_compact,
        )
        self.current_conversation_id = self.db.create_conversation(conversation)
        self._title_pending = (self.current_conversation_id, title)
        self._set_tab_title(title)

    def _generation_settings(
        self,
        account: Account,
        model: str,
        exclude_message_id: int | None = None,
    ) -> GenerationSettings:
        if self.current_conversation_id is None:
            raise RuntimeError(tr("Conversation has not been created"))
        messages: list[dict[str, Any]] = []
        if self.current_system_prompt.strip():
            messages.append({"role": "system", "content": self.current_system_prompt})
        for message in self.db.list_messages(self.current_conversation_id):
            if message.id == exclude_message_id:
                continue
            item: dict[str, Any] = {"role": message.role, "content": message.content}
            if message.attachments:
                item["attachments"] = message.attachments
            if message.reasoning:
                item["reasoning"] = message.reasoning
            messages.append(item)

        # The profile this conversation was started on, not whatever the
        # picker says now and not whatever the profile has since been edited
        # to: one conversation, one set of settings.
        profile = self.current_profile
        streaming = (
            account.streaming if not profile or profile.streaming is None else profile.streaming
        )
        settings = GenerationSettings(
            model=model,
            messages=messages,
            temperature=profile.temperature if profile else None,
            max_output_tokens=profile.max_output_tokens if profile else None,
            streaming=streaming,
            model_details=self.model_service.model_details(account, model),
        )
        if profile is not None and account.provider == PROVIDER_OPENROUTER:
            # Tools, thinking and the PDF reader are OpenRouter's own request
            # keys. Another provider sent them would reject the whole request
            # over a key it does not know, so they are only ever added here.
            settings.tools = profile.openrouter.request_tools()
            settings.reasoning = profile.openrouter.request_reasoning()
            settings.plugins = profile.openrouter.request_plugins()
        elif profile is not None and account.provider == PROVIDER_CHATGPT:
            # The same profile choices, in the Responses shape plan usage takes.
            settings.reasoning = chatgpt.plan_reasoning(profile.openrouter)
            settings.tools = chatgpt.plan_tools(profile.openrouter)
            settings.verbosity = profile.openrouter.verbosity
        elif (
            profile is not None
            and account.provider == PROVIDER_OPENAI
            and (
                account.api_mode in {API_MODE_AUTO, API_MODE_RESPONSES}
                or (account.api_mode == API_MODE_CHAT and model.startswith("gpt-6.3-astra"))
            )
        ):
            # The Chat Completions adapter sends only the effort.
            settings.reasoning = chatgpt.plan_reasoning(profile.openrouter)
        elif profile is not None and account.provider in EFFORT_PROVIDERS:
            # Each adapter sends this its own way, and only what the model takes.
            settings.reasoning = profile.openrouter.request_reasoning() or (
                None if profile.openrouter.show_reasoning else {"exclude": True}
            )
        override = getattr(self, "_efforts", {}).get((account.id, model))
        if override is not None and override in (
            "",
            *available_efforts(account, model, settings.model_details),
        ):
            features = deepcopy((profile or Profile()).openrouter)
            features.reasoning_effort = override
            features.reasoning_max_tokens = None
            if account.provider in {PROVIDER_OPENAI, PROVIDER_CHATGPT}:
                settings.reasoning = chatgpt.plan_reasoning(features)
            else:
                settings.reasoning = features.request_reasoning()
        if account.provider not in {PROVIDER_OPENROUTER, PROVIDER_CHATGPT} and (
            profile is None or profile.openrouter.web_tools
        ):
            # Accounts with no tools of their own get BlindPilot's read-only ones.
            settings.tools = list(settings.tools) + web_tools.DEFINITIONS
        return settings

    def _last_assistant_message(self) -> Message | None:
        if self.current_conversation_id is None:
            return None
        last = self.db.last_message(self.current_conversation_id)
        if last is None or last.role != "assistant" or last.id is None:
            return None
        return last

    def _update_regenerate_enabled(self) -> None:
        enabled = not self.generating and self._last_assistant_message() is not None
        self.regenerate_button.Enable(enabled)

    @staticmethod
    def _attachment_display_lines(attachments: list[MessageAttachment]) -> str:
        if not attachments:
            return ""
        return "".join(
            "\r\n"
            + tr(
                "[Attached: {filename}, {size}]",
                filename=attachment.filename,
                size=ChatPanel._format_file_size(len(attachment.data)),
            )
            for attachment in attachments
        )

    def _render_conversation(
        self,
        exclude_message_id: int | None = None,
        add_assistant_heading: bool = False,
        *,
        messages: list[Message] | None = None,
    ) -> None:
        if self.current_conversation_id is None:
            self._replace_history_text("")
            self._replace_history_entries([])
            return
        rendered: list[str] = []
        history_entries: list[Message] = []
        if messages is None:
            messages = self.db.list_messages(self.current_conversation_id)
        for message in messages:
            if message.id == exclude_message_id:
                continue
            label = self._history_role_label(message.role, message.status)
            rendered.append(
                f"{label}:\r\n{message.content}{self._attachment_display_lines(message.attachments)}"
            )
            history_entries.append(message)
        if add_assistant_heading:
            rendered.append(f"{tr('Assistant')}:\r\n")
            history_entries.append(
                Message(
                    conversation_id=self.current_conversation_id,
                    role="assistant",
                    content="",
                )
            )
        self._replace_history_text("\r\n\r\n".join(rendered))
        self._replace_history_entries(history_entries)

    def _history_review_selection(self) -> tuple[int, int] | None:
        if not self.transcript.HasFocus():
            return None
        return self.transcript.GetSelection()

    def _restore_history_review_selection(self, selection: tuple[int, int] | None) -> None:
        if selection is None:
            self.transcript.SetInsertionPointEnd()
            return
        last_position = self.transcript.GetLastPosition()
        start, end = selection
        self.transcript.SetSelection(min(start, last_position), min(end, last_position))

    def _append_history_text(self, text: str) -> None:
        if self.history_view == "list":
            self._pending_transcript.append(text)
            return
        selection = self._history_review_selection()
        self.transcript.AppendText(text)
        self._restore_history_review_selection(selection)

    def _replace_history_text(self, text: str) -> None:
        self._pending_transcript.clear()
        if self.history_view == "list":
            self.transcript.Clear()
            self._pending_transcript.append(text)
            return
        selection = self._history_review_selection()
        self.transcript.SetValue(text)
        self._restore_history_review_selection(selection)

    def on_send(self, event: wx.CommandEvent | None) -> None:
        if getattr(self, "_loading_files", False):
            self._speak(tr("Wait for attachments to finish loading."))
            return
        if self._recovery_busy:
            self._speak(tr("Wait for the conversation copy to finish before sending."))
            return
        account = self.selected_account()
        model = self.model_combo.GetStringSelection().strip()
        user_text = self.message_input.GetValue().strip()
        logger.info(
            "Send invoked account_selected=%s model_selected=%s message_characters=%d generating=%s",
            account is not None,
            bool(model),
            len(user_text),
            self.generating,
        )
        if self.generating:
            if (
                account is None
                or account.id is None
                or not model
                or not user_text
                or self.pending_attachments
                or self.current_conversation_id is None
            ):
                message = tr("Only text can be queued while a response is running.")
            else:
                self._followups.append((self.current_conversation_id, account.id, model, user_text))
                self.message_input.Clear()
                message = tr(
                    "Queued messages: {count}. Ctrl+Shift+Backspace takes the last one back.",
                    count=len(self._followups),
                )
            self.SetStatusText(message)
            self._speak(message)
            return
        if not account:
            wx.MessageBox(
                tr("Add or select an account first."), tr("Send"), wx.OK | wx.ICON_INFORMATION, self
            )
            return
        if not model:
            wx.MessageBox(
                tr("Select a model first."), tr("Send"), wx.OK | wx.ICON_INFORMATION, self
            )
            self.model_combo.SetFocus()
            return
        if not user_text and not self.pending_attachments:
            wx.MessageBox(
                tr("Enter a message or attach a file first."),
                tr("Send"),
                wx.OK | wx.ICON_INFORMATION,
                self,
            )
            self.message_input.SetFocus()
            return
        self._send_message(account, model, user_text, queued=False)

    def _return_followups(self, *, last_only: bool = False) -> None:
        if not self._followups:
            return
        start = -1 if last_only else 0
        messages = [item[3] for item in self._followups[start:]]
        del self._followups[start:]
        draft = self.message_input.GetValue()
        if draft:
            messages.append(draft)
        self.message_input.ChangeValue("\n\n".join(messages))
        self.message_input.SetInsertionPointEnd()
        self._speak(tr("Queued text returned to the message box."))

    def _send_next_followup(self) -> None:
        conversation, account_id, model, text = self._followups[0]
        account = self.selected_account()
        if (
            conversation != self.current_conversation_id
            or not account
            or account.id != account_id
            or model != self.model_combo.GetStringSelection().strip()
        ):
            self._return_followups()
            return
        self._followups.pop(0)
        self._send_message(account, model, text, queued=True)

    def _send_message(
        self,
        account: Account,
        model: str,
        user_text: str,
        *,
        queued: bool,
        remote_files: list[MessageAttachment] | None = None,
    ) -> None:
        self._ensure_conversation(user_text, account, model)
        assert self.current_conversation_id is not None
        attachments = (remote_files or []) if queued else list(self.pending_attachments)
        user_message = Message(
            conversation_id=self.current_conversation_id,
            role="user",
            content=user_text,
            attachments=attachments,
        )
        self.db.add_message(user_message)
        settings = self._generation_settings(account, model)

        if self.history_entries:
            self._append_history_text("\r\n\r\n")
        self._append_history_text(
            f"{tr('You')}:\r\n{user_text}{self._attachment_display_lines(attachments)}"
            f"\r\n\r\n{tr('Assistant')}:\r\n"
        )
        self._append_history_entry(user_message)
        self._append_history_entry(
            Message(
                conversation_id=self.current_conversation_id,
                role="assistant",
                content="",
            )
        )
        if not queued:
            self.message_input.Clear()
            self.pending_attachments.clear()
            self._refresh_attachment_list()
        self.regenerating_message_id = None
        self._start_generation(account, model, settings, regenerating=False)

    def on_regenerate(self, event: wx.CommandEvent | None) -> None:
        if self._recovery_busy:
            self._speak(tr("Wait for the history update to finish."))
            return
        if self.generating:
            message = tr("A response is already being generated.")
            self.SetStatusText(message)
            # The status bar is visual only. Every other refusal in this file
            # speaks, and a message that silently goes nowhere is the worst case
            # for someone who cannot see that nothing happened.
            self._speak(message)
            return
        account = self.selected_account()
        model = self.model_combo.GetStringSelection().strip()
        if not account:
            wx.MessageBox(
                tr("Add or select an account first."),
                tr("Regenerate"),
                wx.OK | wx.ICON_INFORMATION,
                self,
            )
            self.account_choice.SetFocus()
            return
        if not model:
            wx.MessageBox(
                tr("Select a model first."), tr("Regenerate"), wx.OK | wx.ICON_INFORMATION, self
            )
            self.model_combo.SetFocus()
            return
        previous = self._last_assistant_message()
        if previous is None or previous.id is None:
            wx.MessageBox(
                tr("There is no completed assistant response to regenerate."),
                tr("Regenerate"),
                wx.OK | wx.ICON_INFORMATION,
                self,
            )
            self.message_input.SetFocus()
            return

        self.regenerating_message_id = int(previous.id)
        settings = self._generation_settings(
            account, model, exclude_message_id=self.regenerating_message_id
        )
        self._render_conversation(
            exclude_message_id=self.regenerating_message_id, add_assistant_heading=True
        )
        self._start_generation(account, model, settings, regenerating=True)

    def _start_generation(
        self,
        account: Account,
        model: str,
        settings: GenerationSettings,
        regenerating: bool,
    ) -> None:

        self.generating = True
        self.assistant_buffer = ""
        self.assistant_reasoning = ""
        self.assistant_usage = {}
        self._reasoning_entry = None
        self.last_generation_status = ""
        self._cancel_response_announcement_timer()
        self.assistant_announcement_buffer = ""
        self.generation_cancel = Event()
        self._earcons.play_send()
        self._earcons.start_progress()
        computer = self._computer_use_executor()
        executor: Callable[[str, dict[str, Any]], str] | None = None
        if computer is not None:
            settings.tools = list(settings.tools) + list(self._computer_tool_definitions)
            executor = computer.run
        if any(
            (tool.get("function") or {}).get("name") in web_tools.NAMES for tool in settings.tools
        ):
            executor = web_tools.executor(executor)
        self.regenerate_button.Disable()
        self.add_files_button.Disable()
        self.remove_files_button.Disable()
        self.clear_files_button.Disable()
        self.stop_button.Enable()
        self.SetStatusText(
            tr(
                "Regenerating fresh response with {name}, {model}...",
                name=account.name,
                model=model,
            )
            if regenerating
            else tr("Generating with {name}, {model}...", name=account.name, model=model)
        )
        logger.info(
            "%s started provider=%s account=%s model=%s",
            "Regeneration" if regenerating else "Generation",
            account.provider,
            account.name,
            model,
        )

        conversation_id = self.current_conversation_id

        def work() -> None:
            error: Exception | None = None
            try:
                for stream_event in self.generation_service.generate(
                    account, settings, self.generation_cancel, tool_executor=executor
                ):
                    if stream_event.kind == "status":
                        once = stream_event.metadata.get("once")
                        if once:
                            if (conversation_id, once) in _NOTICES_GIVEN:
                                continue
                            _NOTICES_GIVEN.add((conversation_id, once))
                        if stream_event.text:
                            wx.CallAfter(
                                self._report_generation_status,
                                stream_event.text,
                                # Said once, so it has to be there to read back.
                                bool(stream_event.metadata.get("record") or once),
                                bool(stream_event.metadata.get("quiet")),
                            )
                        continue
                    if self.generation_cancel.is_set():
                        break
                    if stream_event.kind == "headers":
                        cache_status = self._header_value(
                            stream_event.metadata, "x-openrouter-cache-status"
                        )
                        if cache_status:
                            logger.info("OpenRouter cache status=%s", cache_status)
                    elif stream_event.kind == "tool" and stream_event.text:
                        # A tool the model called mid-answer. It goes down the
                        # same path a batch's progress does: spoken once, and
                        # left in History so the answer can be read back
                        # knowing what was consulted to produce it.
                        wx.CallAfter(self._report_generation_status, stream_event.text, True, False)
                    elif stream_event.kind == "reasoning" and stream_event.text:
                        wx.CallAfter(self._append_assistant_reasoning, stream_event.text)
                    elif stream_event.kind == "usage":
                        usage = dict(stream_event.metadata)
                        if account.provider == PROVIDER_CHATGPT:
                            usage.pop("cost_usd", None)
                        if settings.model_details.get("context_window"):
                            usage["context_window"] = settings.model_details["context_window"]
                        wx.CallAfter(self._keep_usage, usage)
                    elif stream_event.kind == "sources" and stream_event.text:
                        wx.CallAfter(self._append_assistant_sources, stream_event.text)
                    elif stream_event.kind == "text" and stream_event.text:
                        wx.CallAfter(self._append_assistant_text, stream_event.text)
            except Exception as exc:
                error = exc
                logger.exception("Generation failed")
            if not self.closing:
                wx.CallAfter(self._generation_finished, error)

        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _header_value(headers: dict, name: str) -> str:
        wanted = name.casefold()
        for key, value in headers.items():
            if str(key).casefold() == wanted:
                return str(value)
        return ""

    def _report_generation_status(self, text: str, record: bool, quiet: bool = False) -> None:
        """Report progress that arrives while a response is still being waited for.

        A batch request can take minutes, so the status bar is kept current and
        the active screen reader says each change without focus moving. Only the
        events that name a batch still running at the provider are also written
        into History, where they can be read back afterwards. A quiet event -- a
        repeated "still waiting" -- is shown but not spoken, so a long wait does
        not turn into a nag.
        """
        if self.closing:
            return
        logger.info("Generation status: %s", text)
        self.last_generation_status = text
        self.SetStatusText(text)
        if record:
            self._record_history_status(text)
        if not quiet and self._response_announcements_allowed():
            self._speak(message_preview(text, tr("More in History.")))

    def _append_assistant_text(self, text: str) -> None:
        if self.closing:
            return
        if self._reasoning_entry is not None and not self.assistant_buffer:
            # The thinking was written under this turn's "Assistant:" heading,
            # so the answer needs a heading of its own or the two run together
            # in the text view as one paragraph.
            self._append_history_text(f"\r\n\r\n{tr('Answer')}:\r\n")
        self.assistant_buffer += text
        self._append_history_text(text)
        self._update_streaming_history_entry()
        self._queue_response_announcement(text)

    def _append_assistant_reasoning(self, text: str) -> None:
        """Collect the thinking that arrives ahead of, and between, the answer.

        The thinking is kept apart from the answer rather than mixed into it.
        It is usually longer than the answer and it is not the answer, so
        reading it aloud as it streams would bury what was asked for; it goes
        into its own History entry instead, where it can be arrowed to and read
        deliberately, or skipped.

        It is saved with the answer for the providers that want it back, but
        not shown again: the thinking behind an old answer is not what History
        is for.
        """
        if self.closing:
            return
        self.assistant_reasoning += text
        entry = self._reasoning_entry
        if entry is None:
            entry = Message(role="thinking", content="")
            self._reasoning_entry = entry
            self._insert_history_entry_before_response(entry)
            self._append_history_text(f"{tr('Thinking')}:\r\n")
            if self._response_announcements_allowed():
                # Said once, when it starts. The words themselves are on the
                # screen to be read; a running commentary on them is noise.
                self._speak(tr("Thinking"))
        previous_length = len(entry.content)
        entry.content = self.assistant_reasoning
        self._append_history_text(text)
        if previous_length <= PREVIEW_LIMIT:
            self._refresh_history_entry(entry)

    def _keep_usage(self, usage: dict[str, Any]) -> None:
        self.assistant_usage = usage

    def _append_assistant_sources(self, text: str) -> None:
        """Add the pages a searching answer cited, at the end of the answer.

        Written into the answer rather than beside it, because unlike the
        thinking these are part of it: they are what it rests on, and they have
        to still be there when the conversation is reopened.
        """
        if self.closing:
            return
        separator = "\n\n" if self.assistant_buffer.strip() else ""
        self._append_assistant_text(f"{separator}{text}")

    def _response_announcements_allowed(self) -> bool:
        return (
            self.GetTopLevelParent().IsActive()
            and self.IsShownOnScreen()
            and not self.GetTopLevelParent().IsIconized()
            and not self._history_has_focus()
        )

    def _history_has_focus(self) -> bool:
        return self.transcript.HasFocus() or self.history_list.HasFocus()

    def on_history_focus(self, event: wx.FocusEvent) -> None:
        if event.GetEventObject() is self.history_list:
            if self._keep_history_selection_on_focus:
                # A code path that picked an item and is handing focus back
                # to it (the read view, an edit) set this; landing elsewhere
                # would lose the place it chose.
                self._keep_history_selection_on_focus = False
            elif not self._in_history and self._history_seen != self._history_mark():
                self._land_on_latest_sent_message()
            self._in_history = True
        event.Skip()

    def _on_child_focus(self, event: wx.ChildFocusEvent) -> None:
        if self._in_history and event.GetWindow() is not self.history_list:
            self._in_history = False
            self._history_seen = self._history_mark()
        event.Skip()

    def _history_mark(self) -> tuple[int | None, int]:
        """Changes when a message joins the conversation, or another one opens."""
        messages = sum(entry.role in ("user", "assistant") for entry in self.history_entries)
        return self.current_conversation_id, messages

    def _land_on_latest_sent_message(self) -> None:
        """Put the list cursor on Brandon's latest sent message.

        Tabbing or Shift+Tabbing into History used to read out whatever the
        rebuilds had left selected, which in practice was the top row: the
        start of the conversation, the opposite end from the message just
        sent. Entering the list is a return to the conversation's present,
        so the cursor belongs on the newest message of his own. A group
        that shows none of his messages (Responses, Thinking) lands on its
        last row instead, and the empty-conversation row is left alone.
        Coming back with no new message keeps the place that was left.
        """
        if self._history_placeholder or not self._visible_indices:
            return
        target = len(self._visible_indices) - 1
        for position in range(target, -1, -1):
            if self.history_entries[self._visible_indices[position]].role == "user":
                target = position
                break
        if self.history_list.GetSelection() != target:
            self.history_list.SetSelection(target)

    def _cancel_response_announcement_timer(self) -> None:
        timer = self.assistant_announcement_timer
        self.assistant_announcement_timer = None
        if timer is not None and timer.IsRunning():
            timer.Stop()

    def _set_speech_mode(self, mode: str) -> None:
        self._speech_mode = mode

    def _queue_response_announcement(self, text: str) -> None:
        self.assistant_announcement_buffer += text
        timer = self.assistant_announcement_timer
        if timer is None or not timer.IsRunning():
            self.assistant_announcement_timer = wx.CallLater(
                RESPONSE_ANNOUNCEMENT_INTERVAL_MS,
                self._flush_response_announcement,
            )

    def _flush_response_announcement(self, *, finished: bool = False) -> None:
        """Speak the sentences that have arrived whole; keep the rest for later.

        What is not to be spoken is dropped up to the same place, so speech
        that comes back on starts at a sentence and not inside a code block.
        """
        self._cancel_response_announcement_timer()
        text, rest = self.assistant_announcement_buffer, ""
        if not finished:
            text, rest = split_for_speech(text)
        self.assistant_announcement_buffer = rest
        if text.strip() and self._speech_mode == "Live" and self._response_announcements_allowed():
            # A part can start inside an indented list, which read alone is code.
            said = spoken_text(textwrap.dedent(text).lstrip())
            if said:
                self._speak(said)

    def _save_answer(self, status: str = "") -> None:
        """Keep the answer that arrived: whole, or cut off with a status.

        A regeneration that did not finish leaves the old answer as it was.
        """
        regenerated_message_id = self.regenerating_message_id
        if (
            self.current_conversation_id is None
            or not self.assistant_buffer.strip()
            or (status and regenerated_message_id is not None)
        ):
            return
        try:
            if regenerated_message_id is not None:
                self.db.replace_answer(
                    regenerated_message_id,
                    self.assistant_buffer,
                    self.assistant_reasoning,
                    self.assistant_usage,
                )
                return
            assistant_message = Message(
                conversation_id=self.current_conversation_id,
                role="assistant",
                content=self.assistant_buffer,
                status=status,
                reasoning=self.assistant_reasoning,
                usage=self.assistant_usage,
            )
            self.db.add_message(assistant_message)
        except (sqlite3.Error, ValueError) as exc:
            logger.exception("The answer could not be saved")
            self._speak(tr("The response could not be saved: {error}", error=exc))
            return
        if self.history_entries and self.history_entries[-1].id is None:
            self.history_entries[-1] = assistant_message
            self._refresh_history_entry(assistant_message)

    def _start_title(self) -> None:
        """Replace a new conversation's first-words title with a short one.

        Opt-in, because it is one more request. Anything that goes wrong, and
        any name given in the meantime, leaves the title as it is.
        """
        pending, self._title_pending = self._title_pending, None
        if (
            pending is None
            or pending[0] != self.current_conversation_id
            or not self.assistant_buffer.strip()
            or not self.auto_title()
        ):
            return
        conversation_id, old_title = pending

        def work() -> str:
            conversation = self.db.get_conversation(conversation_id)
            account = (
                self.db.get_account(conversation.account_id)
                if conversation is not None and conversation.account_id is not None
                else None
            )
            if conversation is None or account is None:
                return ""
            said = "\n\n".join(
                f"{message.role}: {message.content[:TITLE_SOURCE_LIMIT]}"
                for message in self.db.list_messages(conversation_id, include_attachments=False)[:2]
            )
            settings = GenerationSettings(
                model=conversation.model,
                messages=[
                    {"role": "system", "content": TITLE_PROMPT},
                    {"role": "user", "content": said},
                ],
                streaming=False,
                tools_disabled=True,
            )
            title = _clean_title(
                "".join(
                    event.text
                    for event in GenerationService(self.credentials).generate(
                        account, settings, self._title_cancel
                    )
                    if event.kind == "text"
                )
            )
            if (
                title
                and not self._title_cancel.is_set()
                and self.db.retitle_conversation(conversation_id, old_title, title)
            ):
                return title
            return ""

        def done(title, error: str) -> None:
            if error:
                logger.info("No automatic title: %s", error)
            elif title and self.current_conversation_id == conversation_id:
                self._set_tab_title(title)

        self._title_tasks.start(work, done)

    def _generation_finished(self, error: Exception | None) -> None:
        if self.closing:
            return
        was_cancelled = bool(self.generation_cancel and self.generation_cancel.is_set())
        if was_cancelled:
            # Breaking off the connection can raise; the person asked for that.
            error = None
        was_regenerating = self.regenerating_message_id is not None
        if was_cancelled:
            self._earcons.stop_progress()
            self._earcons.play("stopped")
        elif error:
            self._earcons.stop_progress()
            self._earcons.play_error()
        else:
            self._earcons.play_received()
        self._save_answer(MESSAGE_STOPPED if was_cancelled else MESSAGE_FAILED if error else "")
        self.generating = False
        self.generation_cancel = None
        self.regenerating_message_id = None
        self.stop_button.Disable()
        self.add_files_button.Enable()
        self._refresh_attachment_list()
        self._update_regenerate_enabled()
        self._flush_response_announcement(finished=True)

        if error:
            if was_regenerating:
                self._render_conversation()
            else:
                said = tr("Error: {error}", error=error)
                self._append_history_text(f"\r\n\r\n[{said}]")
                self._append_history_entry(Message(role="status", content=said))
            error_text = str(error)
            if was_regenerating and (
                isinstance(error, CachedResponseError) or "cached" in error_text.casefold()
            ):
                error_text = tr("Cached response rejected; the previous response was preserved.")
            self.SetStatusText(
                tr("Regeneration failed: {error_text}", error_text=error_text)
                if was_regenerating
                else tr("Generation failed: {error_text}", error_text=error_text)
            )
            wx.MessageBox(
                error_text,
                tr("Regeneration Error") if was_regenerating else tr("Generation Error"),
                wx.OK | wx.ICON_ERROR,
                self,
            )
        elif was_cancelled:
            if was_regenerating:
                self._render_conversation()
                self.SetStatusText(tr("Regeneration stopped; the previous response was preserved."))
            else:
                self._append_history_text(f"\r\n\r\n[{tr('Generation stopped')}]")
                self._append_history_entry(Message(role="status", content=tr("Generation stopped")))
                self.SetStatusText(self.last_generation_status or tr("Generation stopped"))
        elif was_regenerating:
            self._render_conversation()
            self.SetStatusText(tr("Response regenerated with a fresh, non-cached result."))
        else:
            self.SetStatusText(tr("Response complete"))
        if error or was_cancelled:
            self._return_followups()
        else:
            if self._speech_mode == "On completion" and self._response_announcements_allowed():
                self._speak(
                    message_preview(spoken_text(self.assistant_buffer), tr("More in History."))
                )
            self._start_title()
            if self._followups:
                self._send_next_followup()
            elif (
                self._should_compact()
                and not self.pending_attachments
                and not self.message_input.GetValue()
            ):
                self.on_compact_history_item(None)

    def on_stop(self, event: wx.CommandEvent | None) -> None:
        if self.generation_cancel:
            self.generation_cancel.set()
            self._earcons.stop_progress()
            self.stop_button.Disable()
            self.SetStatusText(tr("Stopping generation..."))

    def on_char_hook(self, event: wx.KeyEvent) -> None:
        key = event.GetKeyCode()
        modifiers = event.GetModifiers()
        if (
            modifiers == wx.MOD_CONTROL | wx.MOD_SHIFT
            and key == wx.WXK_BACK
            and self._followups
            and self.message_input.HasFocus()
        ):
            self._return_followups(last_only=True)
            return
        if modifiers == wx.MOD_CONTROL and key == ord("K"):
            self.on_compact_history_item(None)
            return
        if modifiers == wx.MOD_CONTROL and key == ord("I"):
            account = self.selected_account()
            model = self.model_combo.GetStringSelection() or tr("No model")
            name = account.name if account else tr("No account")
            answer = next(
                (entry for entry in reversed(self.history_entries) if entry.role == "assistant"),
                None,
            )
            details = _usage_text(answer.usage) if answer else ""
            self._speak(
                tr(
                    "{name}. {model}. {count} messages. Response speech {mode}.",
                    name=name,
                    model=model,
                    count=len(self.history_entries),
                    mode=tr(self._speech_mode),
                )
                + (" " + details if details else "")
            )
            return
        if modifiers == wx.MOD_CONTROL | wx.MOD_SHIFT and key == ord("C"):
            answer = next(
                (
                    entry
                    for entry in reversed(self.history_entries)
                    if entry.role == "assistant" and entry.content
                ),
                None,
            )
            if answer:
                self._copy_entry(answer)
            else:
                self._speak(tr("No response yet."))
            return
        if modifiers == wx.MOD_NONE and key == wx.WXK_DELETE and self.attachment_list.HasFocus():
            if not self.generating:
                self.on_remove_files(event)
            return
        if modifiers == wx.MOD_CONTROL and key == ord("V") and self.message_input.HasFocus():
            if self._paste_attachment() or console_paste.paste(self.message_input, self._speak):
                return
        if modifiers == wx.MOD_CONTROL | wx.MOD_SHIFT and key == ord("F"):
            if not self.generating:
                self.on_add_files(event)
            return
        if modifiers == wx.MOD_ALT and key in (ord("M"), ord("W"), ord("N")):
            if key == ord("W"):
                self.message_input.SetFocus()
            elif key == ord("M"):
                self.history_control().SetFocus()
            elif self.pending_attachments:
                self.attachment_list.SetFocus()
            else:
                self._speak(tr("No attachments."))
            return
        if key == wx.WXK_ESCAPE and self.generating:
            self.on_stop(None)
            return
        if key in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and self.message_input.HasFocus():
            # Same keys as the Agent prompt, following the "Send with
            # Ctrl+Enter" preference: off, Enter sends; on, Enter is a new
            # line. Ctrl+Enter sends and Shift+Enter is a new line either way.
            if modifiers == wx.MOD_CONTROL or (
                modifiers == wx.MOD_NONE and not self.send_with_ctrl_enter()
            ):
                self.on_send(None)
                return
            if modifiers in (wx.MOD_NONE, wx.MOD_SHIFT):
                # Written, not skipped: the rich edit control inserts a
                # vertical tab (\x0b) for Shift+Enter, which went out as is.
                self.message_input.WriteText("\n")
                return
        event.Skip()

    def history_control(self) -> wx.Window:
        """The History view that is shown."""
        return self.history_list if self.history_view == "list" else self.transcript
