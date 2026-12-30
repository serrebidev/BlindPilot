"""First-letter navigation in combo boxes on Linux.

Windows and macOS combo boxes jump to the item whose name is typed. GTK 3 ones
ignore letters, closed or open, so `install` puts a wx.Choice that answers them
in place of the plain one.
"""

from __future__ import annotations

import ctypes
import time
import weakref
from typing import Any, Optional, Sequence

import wx

# Letters typed closer together than this are one longer beginning.
PAUSE_SECONDS = 1.0


class Typed:
    """What was typed so far, and the item it means."""

    def __init__(self) -> None:
        self._text = ""
        self._at = 0.0

    def going_on(self) -> bool:
        return bool(self._text) and time.monotonic() - self._at < PAUSE_SECONDS

    def find(self, character: str, items: Sequence[str], current: int) -> Optional[int]:
        character = character.casefold()
        before = self._text if self.going_on() else ""
        found = self._find(before + character, items, current)
        if found is None and len(set(before)) == 1:
            # G, G, S goes to the second G and then to S.
            found = self._find(character, items, current)
        return found

    def _find(self, text: str, items: Sequence[str], current: int) -> Optional[int]:
        self._text = text
        self._at = time.monotonic()
        # One letter, or the same one again, goes on to the next item with it.
        same = len(set(self._text)) == 1
        wanted = self._text[0] if same else self._text
        first = current + 1 if same else max(current, 0)
        for step in range(len(items)):
            index = (first + step) % len(items)
            if items[index].strip().casefold().startswith(wanted):
                return index
        return None


_SystemChoice = wx.Choice
_choices: weakref.WeakSet[LetterChoice] = weakref.WeakSet()


class LetterChoice(_SystemChoice):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.typed = Typed()
        self.Bind(wx.EVT_CHAR, self._on_char)
        _choices.add(self)

    def _on_char(self, event: wx.KeyEvent) -> None:
        code = event.GetUnicodeKey()
        character = chr(code) if code != wx.WXK_NONE else ""
        if event.ControlDown() or event.AltDown() or event.MetaDown() or not self.takes(character):
            event.Skip()
            return
        index = self.typed.find(character, self.GetItems(), self.GetSelection())
        if index is None or index == self.GetSelection():
            return
        self.SetSelection(index)
        chosen = wx.CommandEvent(wx.wxEVT_CHOICE, self.GetId())
        chosen.SetEventObject(self)
        chosen.SetInt(index)
        chosen.SetString(self.GetString(index))
        self.GetEventHandler().ProcessEvent(chosen)

    def takes(self, character: str) -> bool:
        """Space opens the list, unless it is inside a name being typed."""
        if character == " ":
            return self.typed.going_on()
        return character.isprintable() and bool(character)


class _KeyEvent(ctypes.Structure):
    """The start of GTK 3's GdkEventKey."""

    _fields_ = [
        ("type", ctypes.c_int),
        ("window", ctypes.c_void_p),
        ("send_event", ctypes.c_int8),
        ("time", ctypes.c_uint32),
        ("state", ctypes.c_uint),
        ("keyval", ctypes.c_uint),
    ]


class _ListNode(ctypes.Structure):
    _fields_ = [("data", ctypes.c_void_p), ("next", ctypes.c_void_p), ("prev", ctypes.c_void_p)]


_KEY_PRESS = 8
_CTRL_ALT_SUPER = 0x4 | 0x8 | 0x4000000
_SNOOPER = ctypes.CFUNCTYPE(
    ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(_KeyEvent), ctypes.c_void_p
)
# GTK holds only the address, so the callback must outlive this module's calls.
_kept: list[object] = []


def _watch_open_lists() -> None:
    """Letters while the list is open: GTK gives those to its menu, never to wx."""
    gtk, gdk = ctypes.CDLL("libgtk-3.so.0"), ctypes.CDLL("libgdk-3.so.0")
    glib, gobject = ctypes.CDLL("libglib-2.0.so.0"), ctypes.CDLL("libgobject-2.0.so.0")
    pointer = ctypes.c_void_p
    declared: tuple[tuple[Any, Any, list[Any]], ...] = (
        (gtk.gtk_menu_get_type, ctypes.c_size_t, []),
        (gobject.g_type_check_instance_is_a, ctypes.c_int, [pointer, ctypes.c_size_t]),
        (gtk.gtk_menu_get_attach_widget, pointer, [pointer]),
        (gtk.gtk_container_get_children, pointer, [pointer]),
        (gtk.gtk_menu_shell_get_selected_item, pointer, [pointer]),
        (gtk.gtk_menu_shell_select_item, None, [pointer, pointer]),
        (glib.g_list_free, None, [pointer]),
        (gdk.gdk_keyval_to_unicode, ctypes.c_uint32, [ctypes.c_uint]),
        (gtk.gtk_key_snooper_install, ctypes.c_uint, [_SNOOPER, pointer]),
    )
    for function, result, arguments in declared:
        function.restype, function.argtypes = result, arguments

    def items_of(menu: int) -> list[int]:
        head = node = gtk.gtk_container_get_children(menu)
        found = []
        while node:
            entry = _ListNode.from_address(node)
            found.append(entry.data)
            node = entry.next
        glib.g_list_free(head)
        return found

    def on_key(widget: int, event: Any, _data: object) -> int:
        key = event.contents
        if key.type != _KEY_PRESS or key.state & _CTRL_ALT_SUPER or not widget:
            return 0
        if not gobject.g_type_check_instance_is_a(widget, gtk.gtk_menu_get_type()):
            return 0
        owner = gtk.gtk_menu_get_attach_widget(widget)
        choice = next((c for c in list(_choices) if c and int(c.GetGtkWidget()) == owner), None)
        if choice is None:
            return 0
        code = gdk.gdk_keyval_to_unicode(key.keyval)
        rows, names = items_of(widget), choice.GetItems()
        if not code or not choice.takes(chr(code)) or len(rows) != len(names):
            return 0
        now = gtk.gtk_menu_shell_get_selected_item(widget)
        index = choice.typed.find(chr(code), names, rows.index(now) if now in rows else -1)
        if index is not None:
            gtk.gtk_menu_shell_select_item(widget, rows[index])
        return 1

    callback = _SNOOPER(on_key)
    _kept.append(callback)
    gtk.gtk_key_snooper_install(callback, None)


def install() -> None:
    """Use it for every combo box made from now on. Only GTK needs it."""
    if "__WXGTK__" not in wx.PlatformInfo or wx.Choice is LetterChoice:
        return
    setattr(wx, "Choice", LetterChoice)  # noqa: B010 - mypy refuses to assign a type
    try:
        _watch_open_lists()
    except (OSError, AttributeError):
        # Another GTK: letters still work while the list is closed.
        pass
