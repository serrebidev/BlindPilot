"""Yes or No questions that Escape answers No.

Windows' own message box ignores Escape when it only has Yes and No, so a
question somebody did not mean to open could not be left the way every other
window is. Other systems already leave theirs with Escape.
"""

from __future__ import annotations

import sys

import wx

from localization import tr

PAD_DIALOG = 12


class YesNoDialog(wx.Dialog):
    def __init__(self, parent: wx.Window | None, message: str, title: str, style: int) -> None:
        super().__init__(parent, title=title)
        pad = self.FromDIP(PAD_DIALOG)
        sizer = wx.BoxSizer(wx.VERTICAL)
        # "&" in a label marks an access key; here it is part of the question.
        text = wx.StaticText(self, label=message.replace("&", "&&"))
        text.Wrap(self.FromDIP(520))
        sizer.Add(text, 0, wx.ALL, pad)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.yes = wx.Button(self, wx.ID_YES, tr("&Yes"))
        self.no = wx.Button(self, wx.ID_NO, tr("&No"))
        for button in (self.yes, self.no):
            button.Bind(wx.EVT_BUTTON, lambda event: self.EndModal(event.GetId()))
            row.Add(button, 0, wx.LEFT, pad)
        sizer.Add(row, 0, wx.ALIGN_RIGHT | wx.RIGHT | wx.BOTTOM, pad)
        self.SetSizerAndFit(sizer)
        self.SetEscapeId(wx.ID_NO)
        first = self.no if style & wx.NO_DEFAULT else self.yes
        first.SetDefault()
        first.SetFocus()
        self.Bind(wx.EVT_CHAR_HOOK, self._on_key)
        self.CentreOnParent()

    def _on_key(self, event: wx.KeyEvent) -> None:
        """Y and N answer without Alt, as they do in the system's own box."""
        answer = {ord("Y"): wx.ID_YES, ord("N"): wx.ID_NO}.get(event.GetKeyCode())
        if answer is None or event.HasAnyModifiers():
            event.Skip()
        else:
            self.EndModal(answer)


_system_box = wx.MessageBox


def message_box(
    message: str,
    caption: str = "Message",
    style: int = wx.OK | wx.CENTRE,
    parent: wx.Window | None = None,
    x: int = wx.DefaultCoord,
    y: int = wx.DefaultCoord,
) -> int:
    """wx.MessageBox, with this module's window for a plain Yes or No."""
    if style & wx.YES_NO != wx.YES_NO or style & wx.CANCEL:
        return _system_box(message, caption, style, parent, x, y)
    with YesNoDialog(parent, message, caption, style) as dialog:
        return wx.YES if dialog.ShowModal() == wx.ID_YES else wx.NO


def install() -> None:
    """Every question in the app goes through wx.MessageBox, so it is replaced
    once, at start, and no question can be missed."""
    if sys.platform == "win32":
        wx.MessageBox = message_box
