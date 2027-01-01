"""Show one Chat account's usage, cost and balance report."""

from __future__ import annotations


from localization import tr
from threading import Event
from typing import Callable

from accessible_ai.providers.provider_reports import format_report, usage_report

PAD = 8
PAD_DIALOG = 12


def show_usage_dialog(parent, account, credentials, speak: Callable[[str], None]) -> None:
    import wx
    from dialog_tasks import TaskSlot

    class UsageDialog(wx.Dialog):
        def __init__(self):
            super().__init__(parent, title=tr("Usage Report"), style=wx.DEFAULT_DIALOG_STYLE)
            self._tasks = TaskSlot(wx.CallAfter)
            self._cancel = Event()
            outer = wx.BoxSizer(wx.VERTICAL)
            pad = self.FromDIP(PAD)
            # A read-only text, not a label: Tab reaches it, and focus goes there
            # when the report arrives, so it is read rather than only announced.
            self.report = wx.TextCtrl(
                self,
                value=tr("Checking…"),
                size=self.FromDIP(wx.Size(460, 160)),
                style=wx.TE_MULTILINE | wx.TE_READONLY,
            )
            self.report.SetName(tr("Usage report"))
            outer.Add(self.report, 1, wx.EXPAND | wx.ALL, pad)
            row = wx.BoxSizer(wx.HORIZONTAL)
            self.refresh = wx.Button(self, label=tr("&Refresh"))
            close = wx.Button(self, wx.ID_CANCEL, tr("Close"))
            row.Add(self.refresh, 0, wx.RIGHT, pad)
            row.Add(close, 0, wx.RIGHT, pad)
            outer.Add(row, 0, wx.ALL, pad)
            self.SetSizer(outer)
            self.refresh.Bind(wx.EVT_BUTTON, lambda _event: self._fetch())
            close.Bind(wx.EVT_BUTTON, self._close)
            self.Bind(wx.EVT_CLOSE, self._close)
            self._fetch()
            self.refresh.SetFocus()
            self.CentreOnParent()

        def _fetch(self) -> None:
            self.report.SetValue(tr("Checking…"))

            def work() -> str:
                return format_report(usage_report(account, credentials))

            self._tasks.start(work, self._shown)

        def _shown(self, text, error) -> None:
            if error:
                self.report.SetValue(tr("Could not check usage: {error}", error=error))
                speak(tr("Could not check usage: {error}", error=error))
                return
            self.report.SetValue(str(text))
            self.report.SetFocus()

        def _close(self, _event) -> None:
            self._cancel.set()
            self._tasks.close()
            self.EndModal(wx.ID_CLOSE)

    with UsageDialog() as dialog:
        dialog.ShowModal()
