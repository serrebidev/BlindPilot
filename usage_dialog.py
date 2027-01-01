"""Usage Limits and Spending: every backend's limits and API spending in one list.

After The Chat Place 0.6.8 (AIChat #970). Session Status answers for one tab's
backend; this asks every installed one at once, without starting a turn, and
says how old each answer is by saying when it was read.
"""

from __future__ import annotations

import threading
import time
from typing import Callable

import wx

from localization import tr

import agent_backends as backends
import api_credits

PAD_DIALOG = 12
COMPANIES = {"claude": "Anthropic", "codex": "OpenAI"}


def spending_lines() -> list[str]:
    """What API credits have cost, from BlindPilot's own record."""
    lines = []
    for provider, company in COMPANIES.items():
        spent = api_credits.spent(provider)
        balance = api_credits.balance_line(provider)
        if spent or balance:
            lines.append(
                tr(
                    "{company} API credits: {spent} spent since the total was last reset, of a {limit} limit",
                    company=company,
                    spent=api_credits.money(spent),
                    limit=api_credits.money(api_credits.overall_limit(provider)),
                )
            )
        if balance:
            lines.append(tr("{company} API credits: {balance}", company=company, balance=balance))
    return lines


def backend_lines(backend: str) -> list[str] | None:
    """One backend's limits, each line named for it, or None when it is not
    installed. Worker thread only."""
    label = backends.backend_label(backend)
    try:
        binary = backends.find_backend_cli(backend)
        if not binary:
            return None
        lines = backends.backend_usage_lines(backend, binary)
    except Exception as exc:
        return [tr("{label}: could not be read: {exc}", label=label, exc=exc)]
    return [f"{label}: {line}" for line in lines]


class UsageDialog(wx.Dialog):
    """The list. Rows only ever join the end, so the one being read stays put."""

    def __init__(
        self,
        parent: wx.Window,
        announce: Callable[[str], None],
        copy: Callable[[str], bool],
    ) -> None:
        super().__init__(
            parent,
            title=tr("Usage Limits and Spending"),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self._announce = announce
        self._copy = copy
        self._reading = 0
        self._waiting = 0
        self._quiet: list[str] = []
        pad = self.FromDIP(PAD_DIALOG)
        sizer = wx.BoxSizer(wx.VERTICAL)
        self.status = wx.StaticText(self, label=tr("Reading usage…"))
        sizer.Add(self.status, 0, wx.LEFT | wx.RIGHT | wx.TOP, pad)
        sizer.Add(wx.StaticText(self, label=tr("&Usage:")), 0, wx.LEFT | wx.RIGHT | wx.TOP, pad)
        self.list = wx.ListBox(self)
        self.list.SetName(tr("Usage"))
        self.list.SetMinSize(self.FromDIP(wx.Size(640, 300)))
        self.list.Bind(wx.EVT_KEY_DOWN, self._on_list_key)
        sizer.Add(self.list, 1, wx.EXPAND | wx.ALL, pad)
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        refresh = wx.Button(self, label=tr("&Refresh"))
        refresh.Bind(wx.EVT_BUTTON, lambda _e: self.refresh())
        balance = wx.Button(self, label=tr("Set Starting &Balance…"))
        balance.Bind(wx.EVT_BUTTON, lambda _e: self._set_balance())
        for button in (refresh, balance):
            buttons.Add(button, 0, wx.RIGHT, pad)
        buttons.Add(wx.Button(self, wx.ID_CANCEL, tr("Close")), 0)
        sizer.Add(buttons, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, pad)
        self.SetSizerAndFit(sizer)
        self.SetEscapeId(wx.ID_CANCEL)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_key)
        self.CentreOnParent()
        self.list.SetFocus()
        self.refresh()

    def refresh(self) -> None:
        """Ask every backend again, each on a thread of its own."""
        self._reading += 1
        self._quiet = []
        self._waiting = len(backends.BACKEND_IDS)
        self.status.SetLabel(tr("Reading usage…"))
        self.list.Set(spending_lines())
        if self.list.GetCount():
            self.list.SetSelection(0)
        self._announce(tr("Reading usage"))
        for backend in backends.BACKEND_IDS:
            threading.Thread(target=self._read, args=(self._reading, backend), daemon=True).start()

    def _read(self, reading: int, backend: str) -> None:
        lines = backend_lines(backend)
        try:
            wx.CallAfter(self._add, reading, backend, lines)
        except (AssertionError, RuntimeError):
            pass  # the application is closing

    def _add(self, reading: int, backend: str, lines: list[str] | None) -> None:
        if not self or reading != self._reading:
            return
        empty = not self.list.GetCount()
        for line in lines or []:
            self.list.Append(line)
        if empty and lines:
            self.list.SetSelection(0)
        if lines == []:
            self._quiet.append(backends.backend_label(backend))
        self._waiting -= 1
        if self._waiting:
            return
        # One row, rather than one to arrow past for each.
        if self._quiet:
            names = ", ".join(sorted(self._quiet, key=str.casefold))
            self.list.Append(tr("No usage limits reported: {names}", names=names))
        if not self.list.GetCount():
            self.list.Append(tr("Nothing to show. No coding agent is installed."))
        if self.list.GetSelection() == wx.NOT_FOUND:
            self.list.SetSelection(0)
        count = self.list.GetCount()
        clock = time.strftime("%H:%M")
        said = (
            tr("1 line, read at {time}", time=clock)
            if count == 1
            else tr("{count} lines, read at {time}", count=count, time=clock)
        )
        self.status.SetLabel(said)
        self._announce(said)

    def _set_balance(self) -> None:
        names = list(COMPANIES.values())
        with wx.SingleChoiceDialog(
            self, tr("Whose API credit did you buy or get?"), tr("Set Starting Balance"), names
        ) as pick:
            if pick.ShowModal() != wx.ID_OK:
                return
            company = pick.GetStringSelection()
        provider = next(key for key, name in COMPANIES.items() if name == company)
        with wx.TextEntryDialog(
            self,
            tr(
                "{company} API credit you have now, in dollars. BlindPilot takes off what its own tabs spend from here on; spending anywhere else is not counted. Leave it empty to stop tracking.",
                company=company,
            ),
            tr("Set Starting Balance"),
        ) as entry:
            if entry.ShowModal() != wx.ID_OK:
                return
            text = entry.GetValue().strip().lstrip("$").replace(",", "")
        try:
            api_credits.set_balance(float(text) if text else None, provider)
        except (ValueError, OSError):
            self._announce(
                tr("Error: {text} could not be saved as an amount", text=text)
                if text
                else tr("Error: the balance could not be saved as an amount")
            )
            return
        self.list.SetFocus()
        self.refresh()

    def _on_key(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_F5:
            self.refresh()
            return
        event.Skip()

    def _on_list_key(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == ord("C") and event.CmdDown():
            line = self.list.GetStringSelection()
            if line:
                self._announce(tr("Copied") if self._copy(line) else tr("Error: Could not copy"))
            return
        event.Skip()
