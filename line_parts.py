"""What each line of Recent Conversations and Express says, and in what order."""

from __future__ import annotations

from typing import Callable, Mapping, Sequence

import wx

from localization import tr

CONFIG_KEY = "line_parts"
HISTORY, EXPRESS = "history", "express"
PARTS: dict[str, tuple[tuple[str, str], ...]] = {
    HISTORY: (
        ("title", "Title"),
        ("age", "Last activity"),
        ("read_only", "Read only"),
        ("pinned", "Pinned"),
        ("hidden", "Hidden"),
        ("groups", "Groups"),
        ("folder", "Folder"),
        ("agent", "Agent"),
    ),
    EXPRESS: (
        ("title", "Title"),
        ("agent", "Agent"),
        ("state", "Status"),
        ("new", "New reply"),
        ("waiting", "What it waits for"),
        ("reply", "Start of the last reply"),
    ),
}
Order = list[tuple[str, bool]]


def order(saved: object, which: str) -> Order:
    """(part, read) in the order chosen; a part never chosen about is read, last."""
    known = [part for part, _name in PARTS[which]]
    rows = saved.get(which) if isinstance(saved, dict) else None
    found: Order = []
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, list) and len(row) == 2 and row[0] in known:
            if row[0] not in [part for part, _shown in found]:
                found.append((row[0], bool(row[1])))
    chosen = [part for part, _shown in found]
    found += [(part, True) for part in known if part not in chosen]
    return found if any(shown for _part, shown in found) else [(part, True) for part in known]


def line(saved: object, which: str, values: Mapping[str, str]) -> str:
    """The parts that have something to say, in the chosen order.

    A line with nothing to say would be an empty row, so it says its title.
    """
    parts = [part for part, shown in order(saved, which) if shown and values.get(part)]
    if not parts:
        return values["title"]
    if which == HISTORY:
        return " — ".join(values[part] for part in parts)
    if parts[-1] == "reply" and len(parts) > 1:
        return ", ".join(values[part] for part in parts[:-1]) + ": " + values["reply"]
    return ", ".join(values[part] for part in parts)


class LinePartsDialog(wx.Dialog):
    """One list: Space reads a part or leaves it out, Alt+Up and Alt+Down move it."""

    def __init__(
        self, parent: wx.Window, saved: object, which: str, announce: Callable[[str], None]
    ) -> None:
        super().__init__(
            parent,
            title=tr("What Each Line Says"),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self._names = dict(PARTS[which])
        self._usual: Order = [(part, True) for part, _name in PARTS[which]]
        self.rows = order(saved, which)
        self._announce = announce
        pad = self.FromDIP(12)
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(
            wx.StaticText(self, label=tr("&Parts, in the order they are read:")), 0, wx.ALL, pad
        )
        self.list = wx.ListBox(
            self, name=tr("Parts of the line"), size=self.FromDIP(wx.Size(420, 180))
        )
        sizer.Add(self.list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
        row = wx.BoxSizer(wx.HORIZONTAL)
        actions: Sequence[tuple[str, Callable[[], None]]] = (
            (tr("&Read or Leave Out"), self.toggle),
            (tr("Move &Up"), lambda: self.move(-1)),
            (tr("Move &Down"), lambda: self.move(1)),
            (tr("Re&set"), self.reset),
        )
        for label, action in actions:
            button = wx.Button(self, label=label)

            def on_button(_event: wx.CommandEvent, run: Callable[[], None] = action) -> None:
                run()

            button.Bind(wx.EVT_BUTTON, on_button)
            row.Add(button, 0, wx.RIGHT, pad)
        sizer.Add(row, 0, wx.LEFT | wx.RIGHT | wx.TOP, pad)
        ends = wx.BoxSizer(wx.HORIZONTAL)
        ok = wx.Button(self, wx.ID_OK, tr("OK"))
        ok.SetDefault()
        ends.Add(ok, 0, wx.RIGHT, pad)
        ends.Add(wx.Button(self, wx.ID_CANCEL, tr("Cancel")))
        sizer.Add(ends, 0, wx.ALL, pad)
        self.SetSizerAndFit(sizer)
        self.list.Bind(wx.EVT_KEY_DOWN, self._on_key)
        self._fill(0)
        self.list.SetFocus()
        self.CentreOnParent()

    def _text(self, index: int) -> str:
        part, shown = self.rows[index]
        return f"{tr(self._names[part])}, {tr('read') if shown else tr('left out')}"

    def _fill(self, index: int) -> None:
        self.list.Set([self._text(n) for n in range(len(self.rows))])
        self.list.SetSelection(index)

    def _on_key(self, event: wx.KeyEvent) -> None:
        key = event.GetKeyCode()
        if key == wx.WXK_SPACE and not event.HasAnyModifiers():
            self.toggle()
        elif event.AltDown() and key in (wx.WXK_UP, wx.WXK_DOWN):
            self.move(-1 if key == wx.WXK_UP else 1)
        else:
            event.Skip()

    def toggle(self) -> None:
        index = self.list.GetSelection()
        part, shown = self.rows[index]
        if shown and sum(on for _part, on in self.rows) == 1:
            self._announce(tr("A line has to say something."))
            return
        self.rows[index] = (part, not shown)
        self._fill(index)
        self._announce(self._text(index))

    def move(self, step: int) -> None:
        index = self.list.GetSelection()
        to = index + step
        if not 0 <= to < len(self.rows):
            self._announce(tr("Already first") if step < 0 else tr("Already last"))
            return
        self.rows.insert(to, self.rows.pop(index))
        self._fill(to)
        self._announce(f"{self._text(to)}, {to + 1} / {len(self.rows)}")

    def reset(self) -> None:
        self.rows = list(self._usual)
        self._fill(0)
        self._announce(tr("Back to the usual line"))


def ask(
    parent: wx.Window, saved: object, which: str, announce: Callable[[str], None]
) -> dict[str, list[list[object]]] | None:
    """The new choices for both lists, or None when cancelled."""
    with LinePartsDialog(parent, saved, which, announce) as dialog:
        if dialog.ShowModal() != wx.ID_OK:
            return None
        chosen = {w: [list(row) for row in order(saved, w)] for w in PARTS}
        chosen[which] = [list(row) for row in dialog.rows]
        return chosen
