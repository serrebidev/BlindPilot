"""A conversation list that wraps its rows and still reads as a list.

wx.ListBox draws one native line per row and cannot wrap, so a paragraph is
cut off at the right edge of the window. wx.VListBox draws whatever it is
told, but a screen reader sees nothing inside it unless it is given an
accessible object. This module holds both the drawing and the accessible
object, kept together here so they agree on what a row is.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence, Union

import wx
from wx.lib.wordwrap import wordwrap

from markdown_rows import Row
from localization import tr


@dataclass(frozen=True)
class RowStyle:
    bold: bool = False
    muted: bool = False
    mono: bool = False
    indented: bool = False
    error: bool = False


_STYLES = {
    "you": RowStyle(bold=True),
    "header": RowStyle(bold=True),
    "heading": RowStyle(bold=True),
    "prose": RowStyle(),
    "list": RowStyle(),
    "quote": RowStyle(),
    "thinking": RowStyle(muted=True),
    "tool": RowStyle(indented=True),
    "result": RowStyle(indented=True),
    "step": RowStyle(indented=True, muted=True),
    "code": RowStyle(mono=True),
    "error": RowStyle(error=True),
}


def style_for(kind: str) -> RowStyle:
    return _STYLES.get(kind, _STYLES["prose"])


def as_rows(items: Sequence[Union[Row, str]]) -> list[Row]:
    """Rows as given; bare strings become prose rows so plain lists can use this."""
    rows: list[Row] = []
    for item in items:
        if isinstance(item, Row):
            rows.append(item)
        else:
            rows.append(Row(kind="prose", label=item, payload=item, response_number=0))
    return rows


# wx.Accessible is only implemented in the Windows (MSW) build of wxWidgets.
# On GTK and Cocoa, constructing it raises NotImplementedError, so those
# builds fall back to a native control; their screen readers already read a
# native wx.ListBox by themselves without any accessible object from us.
ACCESSIBLE_AVAILABLE = wx.Platform == "__WXMSW__"

_GWL_STYLE = -16
_WS_TABSTOP = 0x00010000


def _add_tab_stop(window: wx.Window) -> None:
    """Let Windows' own Tab traversal stop on this window.

    wxMSW gives WS_TABSTOP to native controls only. A wx.VListBox is drawn by
    wx, so its window lacks the style, and the dialog manager that moves focus
    on Tab walked straight past the list: arrows worked inside it, but Tab and
    Shift+Tab never came back to it.
    """
    import ctypes

    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    hwnd = window.GetHandle()
    user32.SetWindowLongW(hwnd, _GWL_STYLE, user32.GetWindowLongW(hwnd, _GWL_STYLE) | _WS_TABSTOP)


class _WrapMetrics:
    """wxMSW measures UTF-16 units. wordwrap indexes Python characters."""

    def __init__(self, dc: wx.DC):
        self.dc = dc
        self.GetTextExtent = dc.GetTextExtent

    def GetPartialTextExtents(self, line: str) -> list[int]:
        widths = self.dc.GetPartialTextExtents(line)
        if len(widths) == len(line):
            return widths
        end = 0
        result = []
        for char in line:
            end += 2 if ord(char) > 0xFFFF else 1
            result.append(widths[end - 1])
        return result


class ConversationList(wx.VListBox):
    """Rows that wrap to the width of the control and are drawn by kind."""

    def __init__(self, parent: wx.Window, name: str = "Responses"):
        super().__init__(parent, style=wx.BORDER_THEME)
        self.SetName(name)
        self._rows: list[Row] = []
        # (row index, client width) -> height. Cleared when either changes.
        self._measured: dict[tuple[int, int], tuple[int, str]] = {}
        # The width measurements are taken at, held across a resize. On GTK
        # SetSize reaches the window through the event loop, so measuring
        # during that gap asks the control for its client size and gets first
        # the old width and then the new one: one measurement lands in the
        # cache under a width the control no longer reports. The real list
        # never reads that entry - the next EVT_SIZE clears the cache - but a
        # test that counts the entries cannot pass while the key wanders. So
        # the first measurement after a Set pins the width until the cache is
        # next cleared, keeping one measurement session on one key.
        self._frozen_width: int | None = None
        self.Bind(wx.EVT_SIZE, self._on_size)
        self._accessible: RowsAccessible | None = None
        if ACCESSIBLE_AVAILABLE:
            self._accessible = RowsAccessible(self)
            self.SetAccessible(self._accessible)
            _add_tab_stop(self)
        self.Bind(wx.EVT_SET_FOCUS, self._on_focus)
        self.Bind(wx.EVT_KEY_DOWN, self._on_key_down)

    # ----- rows -----
    def GetRows(self) -> list[Row]:
        return list(self._rows)

    def GetCount(self) -> int:  # type: ignore[override]
        return len(self._rows)

    def Set(self, items: Sequence[Union[Row, str]]) -> None:
        keep = self.GetSelection()
        self._rows = as_rows(items)
        # Cleared before the count changes so no stale height survives.
        self._measured.clear()
        self._drop_frozen_width()
        self.SetItemCount(len(self._rows))
        if self._rows and keep != wx.NOT_FOUND:
            self.SetSelection(min(keep, len(self._rows) - 1))
        self.RefreshAll()

    def AppendItems(self, items: Sequence[Union[Row, str]]) -> None:
        self._rows.extend(as_rows(items))
        # Heights of the rows that stayed are still right. Only the count grows.
        self.SetItemCount(len(self._rows))
        self.RefreshAll()

    def ReplaceLast(self, item: Union[Row, str]) -> None:
        """Change the last row in place: no rebuild, so the selection and the
        reader stay where they are. A live status line uses it."""
        if not self._rows:
            self.AppendItems([item])
            return
        self.ReplaceRow(len(self._rows) - 1, item)

    def ReplaceRow(self, index: int, item: Union[Row, str]) -> None:
        """Change one row in place, leaving the selection alone."""
        self._rows[index] = as_rows([item])[0]
        self._measured.pop((index, self._measure_width()), None)
        self.RefreshRow(index)

    def SetSelection(self, index: int) -> None:  # type: ignore[override]
        if not self._rows:
            return
        if index == wx.NOT_FOUND:
            super().SetSelection(wx.NOT_FOUND)
            return
        index = max(0, min(index, len(self._rows) - 1))
        super().SetSelection(index)
        if not self.IsVisible(index):
            self.ScrollToRow(index)

    # ----- measuring and drawing -----
    def _measure_width(self) -> int:
        """The width to measure at: pinned across a resize until cleared.

        Set by the first measurement taken while the cache is empty, and
        dropped whenever the cache is cleared - a Set or a resize. Between
        those, every measurement in the session keys on the same width even
        if GTK has not applied the size the control was given yet.
        """
        if self._frozen_width is None:
            self._frozen_width = self.GetClientSize().width
        return self._frozen_width

    def _drop_frozen_width(self) -> None:
        self._frozen_width = None

    def _pad(self) -> int:
        return self.FromDIP(6)

    def _side(self) -> int:
        return self.FromDIP(8)

    def _indent(self) -> int:
        return self.FromDIP(16)

    def _font_for(self, style: RowStyle) -> wx.Font:
        font = self.GetFont()
        if style.mono:
            font = wx.Font(wx.FontInfo(font.GetPointSize()).Family(wx.FONTFAMILY_TELETYPE))
        if style.bold:
            font = font.Bold()
        return font

    def _text_width(self, style: RowStyle) -> int:
        width = self.GetClientSize().width - 2 * self._side()
        if style.indented:
            width -= self._indent()
        return max(width, self.FromDIP(20))

    def _wrapped(self, dc: wx.DC, n: int) -> str:
        row = self._rows[n]
        style = style_for(row.kind)
        dc.SetFont(self._font_for(style))
        # Native measurement truncates at NUL and can fail on very long lines.
        label = row.label.replace("\0", "\ufffd")
        width = self._text_width(style)
        metrics = _WrapMetrics(dc)
        return "\n".join(
            wordwrap(label[start : start + 4096], width, metrics)
            for start in range(0, len(label), 4096)
        )

    def OnMeasureItem(self, n: int) -> int:
        key = (n, self._measure_width())
        cached = self._measured.get(key)
        if cached is not None:
            return cached[0]
        dc = wx.ClientDC(self)
        text = self._wrapped(dc, n) or " "
        height = dc.GetMultiLineTextExtent(text).height + 2 * self._pad()
        self._measured[key] = (height, text)
        return height

    def OnDrawBackground(
        self, dc: wx.DC, rect: wx.Rect | tuple[int, int, int, int], n: int
    ) -> None:
        if self.IsSelected(n):
            super().OnDrawBackground(dc, rect, n)
            return
        style = style_for(self._rows[n].kind)
        if style.error:
            dc.SetBrush(wx.Brush(wx.SystemSettings.GetColour(wx.SYS_COLOUR_INFOBK)))
            dc.SetPen(wx.TRANSPARENT_PEN)
            dc.DrawRectangle(rect)
        else:
            super().OnDrawBackground(dc, rect, n)

    def OnDrawItem(self, dc: wx.DC, rect: wx.Rect | tuple[int, int, int, int], n: int) -> None:
        style = style_for(self._rows[n].kind)
        cached = self._measured.get((n, self._measure_width()))
        if cached is None:
            text = self._wrapped(dc, n)
        else:
            dc.SetFont(self._font_for(style))
            text = cached[1]
        if self.IsSelected(n):
            colour = wx.SYS_COLOUR_HIGHLIGHTTEXT
        elif style.muted:
            colour = wx.SYS_COLOUR_GRAYTEXT
        else:
            colour = wx.SYS_COLOUR_WINDOWTEXT
        dc.SetTextForeground(wx.SystemSettings.GetColour(colour))
        inner = (
            wx.Rect(rect.x, rect.y, rect.width, rect.height)
            if isinstance(rect, wx.Rect)
            else wx.Rect(*rect)
        )
        inner.Deflate(self._side(), self._pad())
        if style.indented:
            inner.x += self._indent()
            inner.width -= self._indent()
        dc.DrawLabel(text, inner, wx.ALIGN_LEFT | wx.ALIGN_TOP)

    def _on_size(self, event: wx.SizeEvent) -> None:
        self._measured.clear()
        self._drop_frozen_width()
        self.RefreshAll()
        event.Skip()

    # ----- what the screen reader is told -----
    def _announce_selection(self) -> None:
        if self._accessible is None:
            return
        if not self:
            return
        sel = self.GetSelection()
        if sel == wx.NOT_FOUND:
            return
        wx.Accessible.NotifyEvent(wx.ACC_EVENT_OBJECT_FOCUS, self, wx.OBJID_CLIENT, sel + 1)
        wx.Accessible.NotifyEvent(wx.ACC_EVENT_OBJECT_SELECTION, self, wx.OBJID_CLIENT, sel + 1)

    def TryBefore(self, event: wx.Event) -> bool:
        # Notify before a caller's selection handler can consume the event.
        if event.GetEventType() == wx.wxEVT_LISTBOX and event.GetId() == self.GetId():
            self._announce_selection()
        return super().TryBefore(event)

    def _on_key_down(self, event: wx.KeyEvent) -> None:
        # wx.VListBox answers Home by selecting row 0 even when there is none,
        # which fails an assertion.
        if self._rows or event.GetKeyCode() != wx.WXK_HOME:
            event.Skip()

    def _on_focus(self, event: wx.FocusEvent) -> None:
        if self.GetSelection() == wx.NOT_FOUND and self._rows:
            self.SetSelection(0)
        # The reader finds the focused row through GetFocus by itself, so announcing here would speak the row twice.
        event.Skip()


class RowsAccessible(wx.Accessible):
    """Each row is a list item to MSAA; the control is the list.

    Child ids are 1-based row indexes. Zero is the list itself. NVDA speaks
    the name on every move and the description after it, so the description
    stays empty to match the native list.
    """

    def __init__(self, ctrl):
        super().__init__(ctrl if isinstance(ctrl, wx.Window) else None)
        self._ctrl = ctrl

    def _count(self) -> int:
        return self._ctrl.GetCount()

    def GetChildCount(self):
        return (wx.ACC_OK, self._count())

    def GetChild(self, childId):
        return (wx.ACC_OK, None)

    def GetRole(self, childId):
        if childId != 0 and not 1 <= childId <= self._count():
            return (wx.ACC_INVALID_ARG, 0)
        return (wx.ACC_OK, wx.ROLE_SYSTEM_LIST if childId == 0 else wx.ROLE_SYSTEM_LISTITEM)

    def GetName(self, childId):
        if childId == 0:
            return (wx.ACC_OK, self._ctrl.GetName())
        rows = self._ctrl._rows
        if not 1 <= childId <= len(rows):
            return (wx.ACC_INVALID_ARG, "")
        return (wx.ACC_OK, rows[childId - 1].label)

    def GetDescription(self, childId):
        # The native list spoke no position, and the baseline recording is
        # the contract, so this stays empty.
        return (wx.ACC_OK, "")

    def GetState(self, childId):
        if childId == 0:
            state = wx.ACC_STATE_SYSTEM_FOCUSABLE
            if self._ctrl.HasFocus():
                state |= wx.ACC_STATE_SYSTEM_FOCUSED
            return (wx.ACC_OK, state)
        if not 1 <= childId <= self._count():
            return (wx.ACC_INVALID_ARG, 0)
        focused = self._ctrl.HasFocus()
        state = wx.ACC_STATE_SYSTEM_SELECTABLE | wx.ACC_STATE_SYSTEM_FOCUSABLE
        if self._ctrl.GetSelection() == childId - 1:
            state |= wx.ACC_STATE_SYSTEM_SELECTED
            if focused:
                state |= wx.ACC_STATE_SYSTEM_FOCUSED
        if not self._ctrl.IsVisible(childId - 1):
            state |= wx.ACC_STATE_SYSTEM_INVISIBLE
        return (wx.ACC_OK, state)

    def GetLocation(self, childId):
        if childId == 0:
            return (wx.ACC_OK, self._ctrl.GetScreenRect())
        if not 1 <= childId <= self._count():
            return (wx.ACC_INVALID_ARG, wx.Rect())
        rect = self._ctrl.GetItemRect(childId - 1)
        pos = self._ctrl.ClientToScreen(rect.GetPosition())
        return (wx.ACC_OK, wx.Rect(pos, rect.GetSize()))

    def GetFocus(self):
        sel = self._ctrl.GetSelection()
        return (wx.ACC_OK, 0 if sel == wx.NOT_FOUND else sel + 1, None)

    def GetSelections(self):
        sel = self._ctrl.GetSelection()
        return (wx.ACC_OK, None if sel == wx.NOT_FOUND else sel + 1)

    def GetDefaultAction(self, childId):
        if childId != 0 and not 1 <= childId <= self._count():
            return (wx.ACC_INVALID_ARG, "")
        return (wx.ACC_OK, tr("Open") if childId else "")

    def GetValue(self, childId):
        return (wx.ACC_OK, "")

    def GetHelpText(self, childId):
        return (wx.ACC_OK, "")

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_OK, "")

    def HitTest(self, pt):
        item = self._ctrl.VirtualHitTest(self._ctrl.ScreenToClient(pt).y)
        return (wx.ACC_OK, 0 if item == wx.NOT_FOUND else item + 1, None)

    def Navigate(self, navDir, fromId):
        count = self._count()
        if fromId == 0 and navDir == wx.NAVDIR_FIRSTCHILD:
            return (wx.ACC_OK, 1, None) if count else (wx.ACC_FALSE, 0, None)
        if fromId == 0 and navDir == wx.NAVDIR_LASTCHILD:
            return (wx.ACC_OK, count, None) if count else (wx.ACC_FALSE, 0, None)
        if navDir in (wx.NAVDIR_NEXT, wx.NAVDIR_DOWN) and 0 < fromId < count:
            return (wx.ACC_OK, fromId + 1, None)
        if navDir in (wx.NAVDIR_PREVIOUS, wx.NAVDIR_UP) and fromId > 1:
            return (wx.ACC_OK, fromId - 1, None)
        return (wx.ACC_FALSE, 0, None)


class NativeConversationList(wx.ListBox):
    """The native list a reader already knows.

    Used on the platforms where the drawn list cannot be given an
    accessible object, so a plain wx.ListBox stands in instead. It does
    not wrap.
    """

    def __init__(self, parent: wx.Window, name: str = "Responses"):
        super().__init__(parent, style=wx.LB_SINGLE | wx.LB_NEEDED_SB)
        self.SetName(name)
        self._rows: list[Row] = []

    def GetRows(self) -> list[Row]:
        return list(self._rows)

    def Set(self, items: Sequence[Union[Row, str]]) -> None:
        keep = self.GetSelection()
        self._rows = as_rows(items)
        wx.ListBox.Set(self, [row.label for row in self._rows])
        if self._rows and keep != wx.NOT_FOUND:
            self.SetSelection(min(keep, len(self._rows) - 1))

    def AppendItems(self, items: Sequence[Union[Row, str]]) -> None:
        new_rows = as_rows(items)
        self._rows.extend(new_rows)
        super().AppendItems([row.label for row in new_rows])

    def ReplaceLast(self, item: Union[Row, str]) -> None:
        """Change the last row in place, leaving the selection alone."""
        if not self._rows:
            self.AppendItems([item])
            return
        self.ReplaceRow(len(self._rows) - 1, item)

    def ReplaceRow(self, index: int, item: Union[Row, str]) -> None:
        """Change one row in place, leaving the selection alone."""
        row = as_rows([item])[0]
        self._rows[index] = row
        self.SetString(index, row.label)

    def SetSelection(self, index: int) -> None:  # type: ignore[override]
        if not self._rows:
            return
        if index == wx.NOT_FOUND:
            super().SetSelection(wx.NOT_FOUND)
            return
        index = max(0, min(index, len(self._rows) - 1))
        super().SetSelection(index)


def make_conversation_list(parent: wx.Window, name: str = "Responses"):
    """A ConversationList where wx.Accessible exists, else a native list."""
    if ACCESSIBLE_AVAILABLE:
        return ConversationList(parent, name)
    return NativeConversationList(parent, name)
