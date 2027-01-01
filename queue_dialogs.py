"""Review and manage the current session's queued messages."""

from __future__ import annotations


from localization import tr
from typing import Callable

PAD = 8
PAD_DIALOG = 12


def show_queue_dialog(parent, panel, speak: Callable[[str], None]) -> None:
    import wx

    class QueueDialog(wx.Dialog):
        def __init__(self):
            super().__init__(
                parent,
                title=tr("Queued Messages"),
                style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
            )
            self.SetSize(self.FromDIP(wx.Size(640, 380)))
            self._panel = panel
            outer = wx.BoxSizer(wx.VERTICAL)
            pad = self.FromDIP(PAD)
            outer.Add(
                wx.StaticText(self, label=tr("&Messages waiting for this session:")), 0, wx.ALL, pad
            )
            self.list = wx.ListBox(self, style=wx.LB_EXTENDED)
            self.list.SetName(tr("Queued messages"))
            outer.Add(self.list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
            self.status = wx.StaticText(self, label="")
            outer.Add(self.status, 0, wx.ALL, pad)
            row = wx.BoxSizer(wx.HORIZONTAL)
            self.remove = wx.Button(self, label=tr("&Remove selected"))
            self.edit = wx.Button(self, label=tr("&Edit"))
            self.now = wx.Button(self, label=tr("Send &Next"))
            self.clear = wx.Button(self, label=tr("C&lear all"))
            self.pause = wx.Button(self, label=tr("&Pause queue"))
            close = wx.Button(self, wx.ID_CANCEL, tr("Close"))
            for button in (self.edit, self.now, self.remove, self.clear, self.pause):
                row.Add(button, 0, wx.RIGHT, pad)
            row.Add(close, 0, wx.RIGHT, pad)
            outer.Add(row, 0, wx.ALL, pad)
            self.SetSizer(outer)
            self.edit.Bind(wx.EVT_BUTTON, self._edit)
            self.now.Bind(wx.EVT_BUTTON, self._send_next)
            self.list.Bind(wx.EVT_KEY_DOWN, self._on_list_key)
            self.remove.Bind(wx.EVT_BUTTON, self._remove)
            self.clear.Bind(wx.EVT_BUTTON, self._clear)
            self.pause.Bind(wx.EVT_BUTTON, self._pause)
            close.Bind(wx.EVT_BUTTON, self._close)
            self.Bind(wx.EVT_CLOSE, self._close)
            self._refresh()
            self.list.SetFocus()
            self.CentreOnParent()

        def _pending(self) -> list:
            return list(getattr(self._panel, "_pending_messages", []))

        def _refresh(self) -> None:
            pending = self._shown = self._pending()
            self.list.Clear()
            for text, _files, _backend in pending:
                self.list.Append(text if text and text.strip() else tr("Attached files"))
            paused = bool(getattr(self._panel, "_queue_paused", False))
            self.pause.SetLabel(tr("Res&ume queue") if paused else tr("&Pause queue"))
            for button in (self.edit, self.now, self.remove):
                button.Enable(bool(pending))
            self.clear.Enable(bool(pending))
            self.status.SetLabel(
                tr("{count} waiting.", count=len(pending))
                + (" " + tr("The queue is paused.") if paused else "")
            )

        def _one(self):
            """The one queued message chosen, if it has not been sent meanwhile."""
            selections = self.list.GetSelections()
            if len(selections) != 1:
                speak(tr("Select one queued message."))
                return None
            item = self._shown[selections[0]]
            if any(one is item for one in self._pending()):
                return item
            speak(tr("That message has already been sent."))
            self._refresh()
            return None

        def _edit(self, _event) -> None:
            """Take a message back into the prompt, with its files."""
            item = self._one()
            if item is None:
                return
            if self._panel.prompt.GetValue().strip() or self._panel._attachments:
                speak(tr("Send or clear what is in the prompt first."))
                return
            self._panel._pending_messages = [one for one in self._pending() if one is not item]
            text, files, _backend = item
            self._panel._attachments = list(files)
            self._panel.prompt.SetValue(text)
            self._panel.prompt.SetInsertionPointEnd()
            speak(tr("Queued message is back in the prompt."))
            self.EndModal(wx.ID_OK)

        def _send_next(self, _event) -> None:
            """Put a message first, so it goes when the running turn ends."""
            item = self._one()
            if item is None:
                return
            rest = [one for one in self._pending() if one is not item]
            self._panel._pending_messages = [item, *rest]
            self._refresh()
            self.list.SetSelection(0)
            speak(tr("This message is sent next."))

        def _on_list_key(self, event) -> None:
            if event.GetKeyCode() == wx.WXK_DELETE:
                self._remove(event)
            else:
                event.Skip()

        def _remove(self, _event) -> None:
            selections = self.list.GetSelections()
            if not selections:
                speak(tr("Select a queued message to remove."))
                return
            # The queue moves on while this window is open, so the rows chosen are
            # found by the message itself, not by where they stood.
            chosen = [self._shown[index] for index in selections]
            pending = self._pending()
            kept = [item for item in pending if not any(item is one for one in chosen)]
            self._panel._pending_messages = kept
            if not kept:
                self._panel._queue_paused = False
            speak(tr("Removed {count} queued messages.", count=len(pending) - len(kept)))
            self._refresh()

        def _clear(self, _event) -> None:
            self._panel._pending_messages = []
            self._panel._steering_context = ""
            self._panel._queue_paused = False
            speak(tr("Queued messages cleared."))
            self._refresh()

        def _pause(self, _event) -> None:
            paused = bool(getattr(self._panel, "_queue_paused", False))
            self._panel._queue_paused = not paused
            if not paused:
                speak(tr("Queue paused."))
            else:
                speak(tr("Queue resumed."))
                self._panel._send_queued_message()
            self._refresh()

        def _close(self, _event) -> None:
            self.EndModal(wx.ID_CLOSE)

    with QueueDialog() as dialog:
        edited = dialog.ShowModal() == wx.ID_OK
    if edited:
        panel.prompt.SetFocus()
