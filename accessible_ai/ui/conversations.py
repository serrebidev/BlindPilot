"""Pick a past Chat conversation and carry on with it.

Chat mode wrote every conversation to the database and could open none of them
again: each launch started a new one, and the ones before it were reachable
only by reading the file. This is the way back in.

Laid out like the Accounts and Profiles dialogs rather than like Agent mode's
Recent Conversations, because it belongs to the same package and is read by the
same people: a label, a list whose rows say enough to tell two conversations
apart out loud, and a row of buttons ending in Close.
"""

from __future__ import annotations

import datetime
from typing import Callable

import wx

from localization import tr

from dialog_tasks import TaskSlot

from accessible_ai.models import ConversationSummary
from accessible_ai.storage.database import Database

# Sizer borders in device independent pixels. Every one goes through FromDIP.
PAD = 8
PAD_DIALOG = 12

LIST_DIALOG_SIZE = wx.Size(680, 460)


def _messages(count: int) -> str:
    return tr("1 message") if count == 1 else tr("{count} messages", count=count)


def _when(updated_at: str) -> str:
    """The stored timestamp, in this machine's own time rather than the file's.

    SQLite writes CURRENT_TIMESTAMP in UTC, so the raw column is hours away
    from what the clock on the wall said when the conversation was last
    touched. A value that will not parse is passed through untouched: a row
    somebody edited by hand is still a row, and refusing to show it would lose
    the conversation rather than the timestamp.
    """
    text = (updated_at or "").strip()
    if not text:
        return ""
    try:
        stamp = datetime.datetime.strptime(text[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return text
    local = stamp.replace(tzinfo=datetime.timezone.utc).astimezone()
    return local.strftime(tr("%a %d %b %H:%M"))


class ConversationsDialog(wx.Dialog):
    def __init__(
        self,
        parent: wx.Window,
        db: Database,
        speak: Callable[[str], None] | None = None,
    ):
        super().__init__(
            parent,
            title=tr("Recent Conversations"),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.SetSize(self.FromDIP(LIST_DIALOG_SIZE))
        self.db = db
        self._changes = TaskSlot(wx.CallAfter)
        self.Bind(wx.EVT_WINDOW_DESTROY, self._on_destroy)
        self.conversations: list[ConversationSummary] = []
        self.shown: list[ConversationSummary] = []
        # What the caller opens once this closes with OK.
        self.chosen: ConversationSummary | None = None
        # Spoken feedback for an action that changes the list, or None when the
        # dialog was built without one.
        self._speak = speak

        panel = wx.Panel(self)
        pad = panel.FromDIP(PAD)
        pad_dialog = panel.FromDIP(PAD_DIALOG)
        outer = wx.BoxSizer(wx.VERTICAL)

        outer.Add(
            wx.StaticText(panel, label=tr("Con&versations:")),
            0,
            wx.LEFT | wx.RIGHT | wx.TOP,
            pad_dialog,
        )
        self.listbox = wx.ListBox(panel)
        self.listbox.SetName(tr("Conversations"))
        outer.Add(self.listbox, 1, wx.EXPAND | wx.ALL, pad_dialog)

        outer.Add(
            wx.StaticText(panel, label=tr("&Search:")), 0, wx.LEFT | wx.RIGHT | wx.TOP, pad_dialog
        )
        self.filter_box = wx.TextCtrl(panel)
        self.filter_box.SetName(tr("Search conversations"))
        self.filter_box.SetHint(tr("Type part of a conversation's first message"))
        outer.Add(self.filter_box, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, pad_dialog)

        self.summary = wx.StaticText(panel, label="")
        self.summary.SetName(tr("Summary"))
        outer.Add(self.summary, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, pad_dialog)

        row = wx.BoxSizer(wx.HORIZONTAL)
        self.open_button = wx.Button(panel, wx.ID_OK, tr("&Open"))
        self.rename_button = wx.Button(panel, label=tr("&Rename…"))
        self.pin_button = wx.Button(panel, label=tr("&Pin"))
        self.delete_button = wx.Button(panel, label=tr("&Delete"))
        self.clear_all_button = wx.Button(panel, label=tr("Clear &All…"))
        for button in (
            self.open_button,
            self.rename_button,
            self.pin_button,
            self.delete_button,
            self.clear_all_button,
        ):
            row.Add(button, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, pad)
        row.AddStretchSpacer()
        self.close_button = wx.Button(panel, wx.ID_CLOSE, tr("Close"))
        buttons = wx.StdDialogButtonSizer()
        buttons.AddButton(self.close_button)
        buttons.Realize()
        row.Add(buttons, 0, wx.ALIGN_CENTER_VERTICAL)
        outer.Add(row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, pad_dialog)
        panel.SetSizer(outer)

        self.filter_box.Bind(wx.EVT_TEXT, lambda _event: self._refresh())
        self.listbox.Bind(wx.EVT_LISTBOX, lambda _event: self._sync_buttons())
        self.listbox.Bind(wx.EVT_LISTBOX_DCLICK, self.on_open)
        self.open_button.Bind(wx.EVT_BUTTON, self.on_open)
        self.rename_button.Bind(wx.EVT_BUTTON, self.on_rename)
        self.pin_button.Bind(wx.EVT_BUTTON, self.on_pin)
        self.listbox.Bind(wx.EVT_KEY_DOWN, self._on_key)
        self.delete_button.Bind(wx.EVT_BUTTON, self.on_delete)
        self.clear_all_button.Bind(wx.EVT_BUTTON, self.on_clear_all)
        self.close_button.Bind(wx.EVT_BUTTON, lambda _event: self.EndModal(wx.ID_CLOSE))
        # Escape presses Close, as it does in every other dialog here.
        self.SetEscapeId(wx.ID_CLOSE)
        self.SetAffirmativeId(wx.ID_OK)

        self.reload()
        self.listbox.SetFocus()
        self.CentreOnParent()

    # ----- The list -----

    @staticmethod
    def _row_label(conversation: ConversationSummary) -> str:
        """One row, read in the order somebody listening needs it.

        The title first, because that is what is being looked for; then the
        things that separate two conversations opening with the same words.
        """
        parts = [" ".join(conversation.title.split()) or tr("Untitled")]
        if conversation.pinned:
            parts.insert(0, tr("Pinned"))
        parts.append(_messages(conversation.message_count))
        if conversation.profile_name:
            parts.append(tr("{name} profile", name=conversation.profile_name))
        else:
            parts.append(tr("no profile"))
        if conversation.account_name:
            parts.append(conversation.account_name)
        when = _when(conversation.updated_at)
        if when:
            parts.append(when)
        return ", ".join(parts)

    def reload(self, select_id: int | None = None) -> None:
        self.conversations = self.db.list_conversations()
        self._refresh(select_id)

    def _refresh(self, select_id: int | None = None) -> None:
        needle = self.filter_box.GetValue().strip().casefold()
        self.shown = [
            conversation
            for conversation in self.conversations
            if not needle or needle in conversation.title.casefold()
        ]
        self.listbox.Set([self._row_label(conversation) for conversation in self.shown])
        if self.shown:
            selection = 0
            if select_id is not None:
                for index, conversation in enumerate(self.shown):
                    if conversation.id == select_id:
                        selection = index
                        break
            self.listbox.SetSelection(selection)
        # Said in words rather than left to be counted: a filter that matches
        # nothing is otherwise a silent list.
        if not self.conversations:
            self.summary.SetLabel(tr("No conversations yet."))
        elif not self.shown:
            self.summary.SetLabel(tr("No conversations match that search."))
        else:
            count = len(self.shown)
            self.summary.SetLabel(
                tr("1 conversation listed.")
                if count == 1
                else tr("{count} conversations listed.", count=count)
            )
        self._sync_buttons()

    def selected(self) -> ConversationSummary | None:
        index = self.listbox.GetSelection()
        if index == wx.NOT_FOUND or index >= len(self.shown):
            return None
        return self.shown[index]

    def _sync_buttons(self) -> None:
        has_one = self.selected() is not None
        self.open_button.Enable(has_one)
        self.rename_button.Enable(has_one)
        self.pin_button.Enable(has_one)
        selected = self.selected()
        self.pin_button.SetLabel(tr("&Unpin") if selected and selected.pinned else tr("&Pin"))
        self.delete_button.Enable(has_one)
        # Every conversation, filtered out or not: the filter only narrows the list.
        self.clear_all_button.Enable(bool(self.conversations))

    # ----- What the buttons do -----

    def _on_destroy(self, event: wx.WindowDestroyEvent) -> None:
        if event.GetEventObject() is self:
            self._changes.close()
        event.Skip()

    def _on_key(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_F2:
            self.on_rename(event)
        elif event.GetKeyCode() == ord("P") and event.CmdDown():
            self.on_pin(event)
        elif event.GetKeyCode() == wx.WXK_DELETE:
            self.on_delete(event)
        else:
            event.Skip()

    def _change(
        self, conversation: ConversationSummary, action: Callable[[], None], status: str
    ) -> None:
        def work():
            action()
            return self.db.list_conversations()

        def done(result, error):
            if not self:
                return
            self.listbox.Enable()
            if error:
                wx.MessageBox(
                    error, tr("Could not update conversation"), wx.OK | wx.ICON_ERROR, self
                )
            else:
                self.conversations = result
                self._refresh(conversation.id)
                if self._speak:
                    self._speak(status)
            self.listbox.SetFocus()

        self.listbox.Disable()
        self._changes.start(work, done)

    def on_rename(self, event: wx.Event) -> None:
        selected = self.selected()
        if selected is None or not self.listbox.IsEnabled():
            return
        with wx.TextEntryDialog(
            self, tr("Conversation name"), tr("Rename conversation"), selected.title
        ) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            title = dialog.GetValue().strip()
        if title and title != selected.title:
            self._change(
                selected, lambda: self.db.rename_conversation(selected.id, title), tr("Renamed.")
            )

    def on_pin(self, event: wx.Event) -> None:
        selected = self.selected()
        if selected is None or not self.listbox.IsEnabled():
            return
        pinned = not selected.pinned
        self._change(
            selected,
            lambda: self.db.pin_conversation(selected.id, pinned),
            tr("Pinned.") if pinned else tr("Unpinned."),
        )

    def on_open(self, event: wx.CommandEvent) -> None:
        conversation = self.selected()
        if conversation is None:
            return
        self.chosen = conversation
        self.EndModal(wx.ID_OK)

    def on_clear_all(self, event: wx.CommandEvent) -> None:
        if not self.conversations:
            return
        messages = sum(conversation.message_count for conversation in self.conversations)
        answer = wx.MessageBox(
            tr(
                "Delete 1 conversation and its {messages}? This cannot be undone.",
                messages=_messages(messages),
            )
            if len(self.conversations) == 1
            else tr(
                "Delete all {count} conversations and their {messages}? This cannot be undone.",
                count=len(self.conversations),
                messages=_messages(messages),
            ),
            tr("Clear All Conversations"),
            wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING,
            self,
        )
        if answer != wx.YES:
            return
        deleted = self.db.delete_all_conversations()
        self.reload()
        self.listbox.SetFocus()
        if self._speak is not None:
            self._speak(
                tr("Deleted 1 conversation.")
                if deleted == 1
                else tr("Deleted {count} conversations.", count=deleted)
            )

    def on_delete(self, event: wx.CommandEvent) -> None:
        conversation = self.selected()
        if conversation is None:
            return
        answer = wx.MessageBox(
            tr(
                "Delete '{title}' and its {messages}?",
                title=conversation.title,
                messages=_messages(conversation.message_count),
            ),
            tr("Delete Conversation"),
            wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING,
            self,
        )
        if answer != wx.YES:
            return
        self.db.delete_conversation(conversation.id)
        self.reload()
        self.listbox.SetFocus()
        # The row that had focus is gone and the list reselected without a word,
        # so say what was deleted and what the reader is on now.
        remaining = self.selected()
        if self._speak is not None:
            self._speak(
                tr("Deleted {name}.", name=conversation.title)
                if remaining is None
                else tr(
                    "Deleted {name}. {remaining} is selected.",
                    name=conversation.title,
                    remaining=remaining.title,
                )
            )
