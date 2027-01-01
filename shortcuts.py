"""Keyboard shortcuts the person chose, and the window that changes them.

A command is known by its English menu text without the "&", so a choice stays
with its command in every language. `localization.menu_label` puts a chosen key
into every menu that names the command; this module only keeps the choices.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Callable, Iterable, Optional, Sequence

import wx

import localization
from localization import menu_label, tr

CONFIG_KEY = "shortcuts"
PAD_DIALOG = 12
# One command that goes by two names keeps one key.
ALIASES = {
    "New Chat": "New Session…",
    "Close Chat": "Close Session",
    "Hang Up Muse": "Call Muse",
}
_FIXED = {
    wx.WXK_RETURN,
    wx.WXK_NUMPAD_ENTER,
    wx.WXK_TAB,
    wx.WXK_ESCAPE,
    wx.WXK_SPACE,
    wx.WXK_BACK,
    wx.WXK_DELETE,
    wx.WXK_INSERT,
    wx.WXK_UP,
    wx.WXK_DOWN,
    wx.WXK_LEFT,
    wx.WXK_RIGHT,
    wx.WXK_HOME,
    wx.WXK_END,
    wx.WXK_PAGEUP,
    wx.WXK_PAGEDOWN,
    wx.WXK_F6,
    wx.WXK_F10,
}
_MODIFIERS = {
    wx.WXK_SHIFT,
    wx.WXK_CONTROL,
    wx.WXK_RAW_CONTROL,
    wx.WXK_ALT,
    wx.WXK_CAPITAL,
    wx.WXK_NUMLOCK,
    wx.WXK_WINDOWS_LEFT,
    wx.WXK_WINDOWS_RIGHT,
    wx.WXK_WINDOWS_MENU,
}
Chord = tuple[int, int]


@dataclass(frozen=True)
class Command:
    name: str
    label: str
    menu: str
    default: str


def parse(text: str) -> Optional[Chord]:
    """(flags, key code) of a written key such as "Ctrl+Shift+A"."""
    entry = wx.AcceleratorEntry()
    if not text or not entry.FromString(text):
        return None
    code = entry.GetKeyCode()
    return entry.GetFlags(), ord(chr(code).upper()) if 0 < code < 128 else code


def written(chord: Chord) -> str:
    return str(wx.AcceleratorEntry(chord[0], chord[1]).ToRawString())


def spoken(text: str) -> str:
    """A key as this system names it."""
    if not text:
        return tr("no key")
    if sys.platform == "darwin":
        for plain, mac in (("RawCtrl", "Control"), ("Ctrl", "Command"), ("Alt", "Option")):
            text = text.replace(plain + "+", mac + "+")
    return text


def of_event(event: wx.KeyEvent) -> Optional[Chord]:
    """The keys being pressed, or None while only Ctrl, Alt or Shift is down."""
    code = event.GetKeyCode()
    if code in _MODIFIERS or code == wx.WXK_NONE:
        return None
    flags = int(wx.ACCEL_NORMAL)
    if event.ControlDown():
        flags |= wx.ACCEL_CTRL
    if event.AltDown():
        flags |= wx.ACCEL_ALT
    if event.ShiftDown():
        flags |= wx.ACCEL_SHIFT
    if sys.platform == "darwin" and event.RawControlDown():
        flags |= wx.ACCEL_RAW_CTRL
    return flags, ord(chr(code).upper()) if 0 < code < 128 else code


def refusal(chord: Chord) -> str:
    """Why a command cannot have these keys, or nothing."""
    flags, code = chord
    ctrl, alt = bool(flags & wx.ACCEL_CTRL), bool(flags & wx.ACCEL_ALT)
    raw = sys.platform == "darwin" and bool(flags & wx.ACCEL_RAW_CTRL)
    function_key = wx.WXK_F1 <= code <= wx.WXK_F24
    if code in _FIXED or (function_key and alt and code == wx.WXK_F4):
        return tr("The window keeps that key for itself.")
    if function_key:
        return ""
    if not 32 < code < 127:
        return tr("That key cannot be a shortcut.")
    if not ctrl and not raw:
        if alt:
            return tr("Alt with a character opens menus and presses buttons.")
        return tr("A character needs Ctrl with it, or it could not be typed.")
    character = chr(code)
    if ctrl and alt and sys.platform == "win32":
        return tr("Ctrl+Alt with a character types a letter on many keyboards.")
    if ctrl and not alt and (character in "CV" or (character in "XAZY" and flags == wx.ACCEL_CTRL)):
        return tr("That key copies, pastes, selects or undoes.")
    if flags == wx.ACCEL_CTRL and character in "123456789":
        return tr("Ctrl with 1 to 9 goes to a tab.")
    if ctrl and character in "[]{}" and flags & wx.ACCEL_SHIFT:
        return tr("That key moves between tabs.")
    if sys.platform == "darwin" and flags == wx.ACCEL_CTRL and character in "QHM":
        return tr("macOS keeps that key for itself.")
    return ""


def valid(saved: object) -> dict[str, str]:
    """The usable part of what the settings file holds; "" means no key."""
    if not isinstance(saved, dict):
        return {}
    kept: dict[str, str] = {}
    for name, key in saved.items():
        if not isinstance(name, str) or not isinstance(key, str):
            continue
        chord = parse(key)
        if not key or (chord and not refusal(chord)):
            kept[name] = key
    return kept


def key_of(name: str, default: str) -> str:
    return localization.chosen_keys.get(ALIASES.get(name, name), default)


def set_chosen(chosen: dict[str, str]) -> None:
    localization.chosen_keys = {
        **chosen,
        **{alias: chosen[name] for alias, name in ALIASES.items() if name in chosen},
    }


def _items(menu: wx.Menu, path: str) -> Iterable[tuple[wx.MenuItem, str]]:
    for item in menu.GetMenuItems():
        if item.IsSubMenu():
            yield from _items(item.GetSubMenu(), f"{path}, {item.GetItemLabelText()}")
        elif not item.IsSeparator():
            yield item, path


def _named(bar: wx.MenuBar) -> Iterable[tuple[wx.MenuItem, str, str]]:
    """(item, English label with its default key, menu path) for every command."""
    for index in range(bar.GetMenuCount()):
        for item, path in _items(bar.GetMenu(index), bar.GetMenuLabelText(index)):
            source = localization.menu_sources.get(item.GetItemLabel().partition("\t")[0])
            if source:
                yield item, source, path


def commands(bar: wx.MenuBar, others: Sequence[tuple[str, str]] = ()) -> list[Command]:
    """Every command that can have a key, in menu order.

    `others` are the ones without a menu item now, as (English name, default
    key). A text two items share names neither, so it is left out.
    """
    rows: list[Command] = []
    for item, source, path in _named(bar):
        text, _tab, default = source.partition("\t")
        name = localization.command_name(text)
        rows.append(Command(ALIASES.get(name, name), item.GetItemLabelText(), path, default))
    names = [row.name for row in rows]
    kept = [
        row
        for row in rows
        # Ctrl+Tab stays with the tabs whatever is chosen, so it is not offered.
        if names.count(row.name) == 1 and not row.default.endswith("Tab")
    ]
    for name, default in others:
        if name not in names:
            kept.append(Command(name, tr(name).rstrip("…"), tr("not in a menu now"), default))
            names.append(name)
    return kept


def relabel(bar: wx.MenuBar) -> None:
    """Show the keys now chosen in the menus, which is also what binds them."""
    for item, source, _path in list(_named(bar)):
        label = menu_label(source)
        if item.GetItemLabel() != label:
            item.SetItemLabel(label)


def assign(chosen: dict[str, str], rows: Sequence[Command], name: str, key: str) -> dict[str, str]:
    """`chosen` with `key` on one command and taken off the one that had it."""
    after = dict(chosen)
    wanted = parse(key)
    for row in rows:
        now = after.get(row.name, row.default)
        if row.name == name:
            if key == row.default:
                after.pop(name, None)
            else:
                after[name] = key
        elif wanted and parse(now) == wanted:
            after[row.name] = ""
    return after


def press_shifted_digit(frame: wx.Frame, event: wx.KeyEvent) -> bool:
    """Run the menu command of a key such as Ctrl+Shift+4 on Linux; True when one ran.

    GTK reads that key as Ctrl+Shift+$, so its menus never match it. Called
    before they see the key, so a keyboard they do match runs it once.
    """
    chord = of_event(event) if "gtk3" in wx.PlatformInfo else None
    bar = frame.GetMenuBar() if chord else None
    if not chord or not bar or not chord[0] & wx.ACCEL_SHIFT or chr(chord[1]) not in "0123456789":
        return False
    for index in range(bar.GetMenuCount()):
        for item, _path in _items(bar.GetMenu(index), ""):
            if item.IsEnabled() and parse(item.GetItemLabel().partition("\t")[2]) == chord:
                if item.IsCheckable():
                    item.Check(item.GetKind() == wx.ITEM_RADIO or not item.IsChecked())
                command = wx.CommandEvent(wx.wxEVT_MENU, item.GetId())
                command.SetInt(int(item.IsCheckable() and item.IsChecked()))
                return bool(frame.ProcessEvent(command))
    return False


def owner(chosen: dict[str, str], rows: Sequence[Command], chord: Chord) -> Optional[Command]:
    return next((r for r in rows if parse(chosen.get(r.name, r.default)) == chord), None)


class KeyDialog(wx.Dialog):
    """Press the new keys for one command."""

    def __init__(
        self,
        parent: wx.Window,
        command: Command,
        rows: Sequence[Command],
        chosen: dict[str, str],
        announce: Callable[[str], None],
    ) -> None:
        super().__init__(parent, title=tr("Change Key for {name}", name=command.label))
        self._command, self._rows, self._chosen = command, rows, chosen
        self._announce = announce
        self.key = ""
        pad = self.FromDIP(PAD_DIALOG)
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(wx.StaticText(self, label=tr("&Key. Press the keys you want:")), 0, wx.ALL, pad)
        self.box = wx.TextCtrl(self, style=wx.TE_READONLY, name=tr("Key"))
        self.box.SetValue(spoken(chosen.get(command.name, command.default)))
        sizer.Add(self.box, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
        self.note = wx.StaticText(self, label=" ")
        sizer.Add(self.note, 0, wx.EXPAND | wx.ALL, pad)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.ok = wx.Button(self, wx.ID_OK, tr("&Assign"))
        self.ok.SetDefault()
        self.ok.Disable()
        row.Add(self.ok, 0, wx.RIGHT, pad)
        row.Add(wx.Button(self, wx.ID_CANCEL, tr("Cancel")))
        sizer.Add(row, 0, wx.ALL, pad)
        self.SetSizerAndFit(sizer)
        self.SetMinSize(self.FromDIP(wx.Size(460, -1)))
        self.Fit()
        self.Bind(wx.EVT_CHAR_HOOK, self._on_key)
        self.box.SetFocus()
        self.CentreOnParent()

    def _on_key(self, event: wx.KeyEvent) -> None:
        chord = of_event(event)
        leaves = (wx.WXK_TAB, wx.WXK_ESCAPE, wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER)
        alt_only = event.AltDown() and not event.ControlDown() and sys.platform != "darwin"
        if (
            wx.Window.FindFocus() is not self.box
            or event.GetKeyCode() in leaves
            or (alt_only and event.GetKeyCode() < 256)
        ):
            event.Skip()
        elif chord is not None:
            self.press(chord)

    def press(self, chord: Chord) -> None:
        why = refusal(chord)
        text = written(chord)
        self.key = "" if why else text
        if why:
            said = why
        else:
            had = owner(self._chosen, self._rows, chord)
            if had is None:
                said = tr("No command has it.")
            elif had.name == self._command.name:
                said = tr("This command has it already.")
            else:
                said = tr("{name} has it now, and would have no key.", name=had.label)
        self.box.SetValue(spoken(text))
        self.note.SetLabel(said)
        self.ok.Enable(not why)
        self._announce(f"{spoken(text)}. {said}")


class ShortcutsDialog(wx.Dialog):
    """Every command whose key can change (Help, Customize Keyboard Shortcuts)."""

    def __init__(
        self,
        parent: wx.Window,
        rows: Sequence[Command],
        chosen: dict[str, str],
        apply: Callable[[dict[str, str]], bool],
        announce: Callable[[str], None],
    ) -> None:
        super().__init__(
            parent,
            title=tr("Customize Keyboard Shortcuts"),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.rows, self.chosen = list(rows), dict(chosen)
        self._apply, self._announce = apply, announce
        self.shown: list[Command] = []
        pad = self.FromDIP(PAD_DIALOG)
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(wx.StaticText(self, label=tr("&Filter:")), 0, wx.LEFT | wx.RIGHT | wx.TOP, pad)
        self.filter = wx.TextCtrl(self, name=tr("Filter"))
        sizer.Add(self.filter, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
        sizer.Add(wx.StaticText(self, label=tr("Co&mmands:")), 0, wx.LEFT | wx.RIGHT | wx.TOP, pad)
        self.list = wx.ListBox(self, name=tr("Commands"), size=self.FromDIP(wx.Size(620, 320)))
        sizer.Add(self.list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.change = wx.Button(self, label=tr("&Change Key…"))
        self.change.SetDefault()
        self.remove = wx.Button(self, label=tr("&Remove Key"))
        self.reset = wx.Button(self, label=tr("Reset to &Default"))
        self.reset_all = wx.Button(self, label=tr("Reset &All…"))
        close = wx.Button(self, wx.ID_CANCEL, tr("Close"))
        for button in (self.change, self.remove, self.reset, self.reset_all, close):
            row.Add(button, 0, wx.RIGHT, pad)
        sizer.Add(row, 0, wx.ALL, pad)
        self.SetSizerAndFit(sizer)
        self.SetEscapeId(wx.ID_CANCEL)
        self.filter.Bind(wx.EVT_TEXT, lambda _e: self.fill())
        self.list.Bind(wx.EVT_LISTBOX_DCLICK, lambda _e: self._change())
        self.list.Bind(wx.EVT_KEY_DOWN, self._on_key)
        self.change.Bind(wx.EVT_BUTTON, lambda _e: self._change())
        self.remove.Bind(wx.EVT_BUTTON, lambda _e: self.set_key(""))
        self.reset.Bind(wx.EVT_BUTTON, lambda _e: self._reset())
        self.reset_all.Bind(wx.EVT_BUTTON, lambda _e: self._reset_all())
        self.fill()
        self.list.SetFocus()
        self.CentreOnParent()

    def line(self, row: Command) -> str:
        parts = [row.label.rstrip("…"), spoken(self.chosen.get(row.name, row.default))]
        if row.name in self.chosen:
            parts.append(tr("changed"))
        return ", ".join([*parts, row.menu])

    def fill(self) -> None:
        kept = self.current()
        words = self.filter.GetValue().lower().split()
        self.shown = [r for r in self.rows if all(w in self.line(r).lower() for w in words)]
        self.list.Set([self.line(row) for row in self.shown] or [tr("No commands match")])
        self.list.SetSelection(self.shown.index(kept) if kept in self.shown else 0)
        for button in (self.change, self.remove, self.reset):
            button.Enable(bool(self.shown))

    def current(self) -> Optional[Command]:
        index = self.list.GetSelection()
        return self.shown[index] if 0 <= index < len(self.shown) else None

    def _on_key(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_DELETE and not event.HasAnyModifiers():
            self.set_key("")
        else:
            event.Skip()

    def _store(self, chosen: dict[str, str], said: str) -> None:
        self.chosen = chosen
        saved = self._apply(chosen)
        self.fill()
        self._announce(said if saved else tr("{said} It could not be saved.", said=said))

    def set_key(self, key: str) -> None:
        row = self.current()
        if row is None:
            return
        self._store(
            assign(self.chosen, self.rows, row.name, key),
            f"{row.label.rstrip('…')}, {spoken(key)}.",
        )

    def _change(self) -> None:
        row = self.current()
        if row is None:
            return
        with KeyDialog(self, row, self.rows, self.chosen, self._announce) as dialog:
            changed = dialog.ShowModal() == wx.ID_OK and dialog.key
            key = dialog.key
        if changed:
            self.set_key(key)
        self.list.SetFocus()

    def _reset(self) -> None:
        row = self.current()
        if row is not None:
            self.set_key(row.default)

    def _reset_all(self) -> None:
        if not self.chosen:
            self._announce(tr("No key was changed."))
        elif (
            wx.MessageBox(
                tr("Give every command its own key back?"),
                tr("Reset All"),
                wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION,
                self,
            )
            == wx.YES
        ):
            self._store({}, tr("Every command has its own key again."))
        self.list.SetFocus()


def changed_lines(rows: Sequence[Command], chosen: dict[str, str]) -> str:
    """What Keyboard Shortcuts (F1) says first when keys were changed."""
    lines = [
        f"{row.label.rstrip('…')}: {spoken(chosen[row.name])}" for row in rows if row.name in chosen
    ]
    if not lines:
        return ""
    return "\n".join([tr("Keys you changed. The rest of this list gives the usual ones."), *lines])
