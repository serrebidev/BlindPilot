"""Search the same catalog as the quick model choice, with the provider's details."""

from __future__ import annotations

from typing import Any

import wx

from accessible_ai.models import (
    API_MODE_AUTO,
    API_MODE_CHAT,
    API_MODE_RESPONSES,
    Account,
    PROVIDER_CHATGPT,
    PROVIDER_OPENAI,
    PROVIDER_OPENROUTER,
)
from accessible_ai.providers.effort import EFFORT_PROVIDERS, effort_levels
from localization import tr

PAD = 8
PAD_DIALOG = 12


def available_efforts(account: Account, model: str, details: dict[str, Any]) -> tuple[str, ...]:
    if account.provider == PROVIDER_OPENAI:
        astra = model.startswith("gpt-6.3-astra")
        if account.api_mode not in (API_MODE_AUTO, API_MODE_RESPONSES) and not (
            account.api_mode == API_MODE_CHAT and astra
        ):
            return ()
        if "efforts" not in details and not astra:
            return ()
    elif account.provider == PROVIDER_OPENROUTER:
        if "efforts" not in details:
            return ()
    elif account.provider != PROVIDER_CHATGPT and account.provider not in EFFORT_PROVIDERS:
        return ()
    return effort_levels(account.provider, model, details)


def describe_model(account: Account, model: str, details: dict[str, Any]) -> str:
    parts = [model]
    if details.get("context_window"):
        parts.append(tr("Context window in tokens: {size}", size=details["context_window"]))
    if "prompt_per_million" in details:
        parts.append(
            tr("USD per million input tokens: {price}", price=f"{details['prompt_per_million']:g}")
        )
    if "completion_per_million" in details:
        parts.append(
            tr(
                "USD per million output tokens: {price}",
                price=f"{details['completion_per_million']:g}",
            )
        )
    if details.get("vision"):
        parts.append(tr("Understands images"))
    if "tools" in details:
        parts.append(tr("Supports tools") if details["tools"] else tr("No tools"))
    if available_efforts(account, model, details):
        parts.append(tr("Adjustable thinking effort"))
    return ". ".join(parts)


class ModelPicker(wx.Dialog):
    def __init__(self, parent: wx.Window, rows: list[tuple[str, str]], selected: str):
        super().__init__(
            parent, title=tr("Search Models"), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER
        )
        self.rows = rows
        self.matches: list[str] = []
        layout = wx.BoxSizer(wx.VERTICAL)
        pad = self.FromDIP(PAD)
        layout.Add(wx.StaticText(self, label=tr("&Filter models:")), 0, wx.ALL, pad)
        self.query = wx.TextCtrl(self)
        self.query.SetName(tr("Filter models"))
        layout.Add(self.query, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
        layout.Add(wx.StaticText(self, label=tr("&Models:")), 0, wx.ALL, pad)
        self.results = wx.ListBox(self, style=wx.LB_SINGLE | wx.LB_HSCROLL)
        self.results.SetName(tr("Models"))
        layout.Add(self.results, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
        layout.Add(
            self.CreateSeparatedButtonSizer(wx.OK | wx.CANCEL),
            0,
            wx.ALL | wx.EXPAND,
            self.FromDIP(PAD_DIALOG),
        )
        self.SetSizer(layout)
        self.SetSize(self.FromDIP(wx.Size(650, 470)))
        self.SetMinSize(self.FromDIP(wx.Size(320, 260)))
        self.query.Bind(wx.EVT_TEXT, lambda _: self._filter(self.selected_model()))
        self.query.Bind(wx.EVT_KEY_DOWN, self._on_key)
        self.results.Bind(wx.EVT_LISTBOX_DCLICK, lambda _: self.EndModal(wx.ID_OK))
        self._filter(selected)
        self.query.SetFocus()

    def selected_model(self) -> str:
        index = self.results.GetSelection()
        return self.matches[index] if 0 <= index < len(self.matches) else ""

    def _filter(self, selected: str) -> None:
        words = self.query.GetValue().casefold().split()
        rows = [
            (model, text)
            for model, text in self.rows
            if all(word in text.casefold() for word in words)
        ]
        self.matches = [model for model, _ in rows]
        self.results.Set([text for _, text in rows])
        self.FindWindow(wx.ID_OK).Enable(bool(rows))
        if rows:
            self.results.SetSelection(
                self.matches.index(selected) if selected in self.matches else 0
            )

    def _on_key(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_DOWN and self.matches:
            self.results.SetFocus()
        else:
            event.Skip()
