"""Messages marked to come back to, after The Chat Place 0.6.9 (AIChat #312).

A copy of each message is kept, so it can still be read when its conversation
is gone. They live in the settings file, which backups already include.
"""

from __future__ import annotations

import time
from typing import Callable

import wx

from conversation_items import collect_items
from localization import tr

PAD_DIALOG = 12
CONFIG_KEY = "favorite_messages"


def read(config: dict) -> list[dict]:
    """The stored favorites, newest first; a damaged entry is left out."""
    found = config.get(CONFIG_KEY)
    if not isinstance(found, list):
        return []
    return [
        item
        for item in found
        if isinstance(item, dict)
        and isinstance(item.get("text"), str)
        and item["text"].strip()
        and isinstance(item.get("session"), str)
    ]


def same(one: dict, other: dict) -> bool:
    return all(one.get(key) == other.get(key) for key in ("backend", "session", "who", "text"))


def toggled(favorites: list[dict], item: dict) -> tuple[list[dict], bool]:
    """The list with ``item`` taken out if it was there, else put first."""
    kept = [one for one in favorites if not same(one, item)]
    if len(kept) != len(favorites):
        return kept, False
    return [{**item, "at": time.time()}, *kept], True


def line(item: dict) -> str:
    said = " ".join(item["text"].split())
    if len(said) > 100:
        said = said[:100].rsplit(" ", 1)[0] + "…"
    when = item.get("at")
    date = time.strftime("%Y-%m-%d", time.localtime(when)) if isinstance(when, (int, float)) else ""
    return ", ".join(
        part
        for part in (said, str(item.get("title") or ""), str(item.get("who") or ""), date)
        if part
    )


class FavoritesDialog(wx.Dialog):
    """Conversation, Browse, Favorite Messages. Enter goes to the message."""

    def __init__(
        self,
        parent: wx.Window,
        favorites: list[dict],
        *,
        save: Callable[[list[dict]], bool],
        copy: Callable[[str], bool],
        announce: Callable[[str], None],
    ) -> None:
        super().__init__(
            parent, title=tr("Favorite Messages"), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER
        )
        self.favorites = favorites
        self.chosen: dict | None = None
        self._save, self._copy_text, self._announce = save, copy, announce
        pad = self.FromDIP(PAD_DIALOG)
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(
            wx.StaticText(self, label=tr("&Favorite messages:")),
            0,
            wx.LEFT | wx.RIGHT | wx.TOP,
            pad,
        )
        self.list = wx.ListBox(self, name=tr("Favorite messages"))
        self.list.SetMinSize(self.FromDIP(wx.Size(640, 200)))
        sizer.Add(self.list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
        sizer.Add(wx.StaticText(self, label=tr("&Message:")), 0, wx.LEFT | wx.RIGHT | wx.TOP, pad)
        self.text = wx.TextCtrl(
            self, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2, name=tr("Message")
        )
        self.text.SetMinSize(self.FromDIP(wx.Size(640, 160)))
        sizer.Add(self.text, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.go = wx.Button(self, wx.ID_OK, tr("&Go to Message"))
        self.copy = wx.Button(self, label=tr("&Copy Message"))
        self.code = wx.Button(self, label=tr("Copy Code &Block"))
        self.remove = wx.Button(self, label=tr("&Remove from Favorites"))
        for button, action in (
            (self.go, self._go),
            (self.copy, self._copy),
            (self.code, self._copy_code),
            (self.remove, self._remove),
        ):

            def pressed(_event: wx.CommandEvent, run: Callable[[], None] = action) -> None:
                run()

            button.Bind(wx.EVT_BUTTON, pressed)
            row.Add(button, 0, wx.RIGHT, pad)
        row.Add(wx.Button(self, wx.ID_CANCEL, tr("Close")), 0)
        sizer.Add(row, 0, wx.ALL, pad)
        self.SetSizerAndFit(sizer)
        self.SetEscapeId(wx.ID_CANCEL)
        self.go.SetDefault()
        self.list.Bind(wx.EVT_LISTBOX, lambda _e: self._show())
        self.list.Bind(wx.EVT_LISTBOX_DCLICK, lambda _e: self._go())
        self.list.Bind(wx.EVT_KEY_DOWN, self._on_list_key)
        self._refresh(0)
        self.list.SetFocus()
        self.CentreOnParent()

    def _refresh(self, selection: int) -> None:
        self.list.Set([line(item) for item in self.favorites])
        if self.favorites:
            self.list.SetSelection(max(0, min(selection, len(self.favorites) - 1)))
        for button in (self.go, self.copy, self.remove):
            button.Enable(bool(self.favorites))
        self._show()

    def _current(self) -> dict | None:
        index = self.list.GetSelection()
        return self.favorites[index] if 0 <= index < len(self.favorites) else None

    def _blocks(self) -> list:
        item = self._current()
        return collect_items([("", item["text"])], "code") if item else []

    def _show(self) -> None:
        item = self._current()
        self.text.ChangeValue(item["text"] if item else "")
        self.code.Enable(bool(self._blocks()))

    def _go(self) -> None:
        self.chosen = self._current()
        if self.chosen is not None:
            self.EndModal(wx.ID_OK)

    def _put(self, text: str, said: str) -> None:
        self._announce(said if self._copy_text(text) else tr("Error: Could not access clipboard"))

    def _copy(self) -> None:
        item = self._current()
        if item:
            self._put(item["text"], tr("Message copied"))

    def _copy_code(self) -> None:
        blocks = self._blocks()
        if not blocks:
            return
        index = 0
        if len(blocks) > 1:
            with wx.SingleChoiceDialog(
                self,
                tr("Choose a code block to copy:"),
                tr("Copy Code Block"),
                [
                    f"{number}. {' '.join(block.payload.split())[:100]}"
                    for number, block in enumerate(blocks, 1)
                ],
            ) as pick:
                if pick.ShowModal() != wx.ID_OK:
                    return
                index = pick.GetSelection()
        self._put(blocks[index].payload, tr("Code block copied"))

    def _remove(self) -> None:
        index = self.list.GetSelection()
        item = self._current()
        if item is None:
            return
        kept = [one for one in self.favorites if one is not item]
        if not self._save(kept):
            return
        self.favorites = kept
        self._refresh(index)
        self.list.SetFocus()
        self._announce(tr("Removed from favorites"))

    def _on_list_key(self, event: wx.KeyEvent) -> None:
        key = event.GetKeyCode()
        if key == wx.WXK_DELETE:
            self._remove()
        elif key == ord("C") and event.CmdDown():
            self._copy()
        else:
            event.Skip()
