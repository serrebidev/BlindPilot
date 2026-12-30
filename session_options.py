"""One session's own instructions and Claude output style (Model and Effort)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional, Sequence

import wx

from localization import tr

MOST_CHARACTERS = 8000
# Not translated: the agent reads it. Without it an agent goes on following
# what it sees itself doing earlier in the conversation.
WITHDRAWN = (
    "The person has withdrawn the instructions given earlier for this conversation. "
    "Do not follow them, and do not copy how earlier replies followed them."
)


@dataclass(frozen=True)
class SessionOptions:
    instructions: str = ""
    # A Claude Code output style by name, or "" for the person's own setting.
    output_style: str = ""


class SessionOptionsDialog(wx.Dialog):
    """`styles` is None for an agent without output styles: no list is shown."""

    def __init__(
        self,
        parent: wx.Window,
        options: SessionOptions,
        styles: Optional[Sequence[str]],
        announce: Callable[[str], None],
    ) -> None:
        super().__init__(
            parent,
            title=tr("Instructions and Style"),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self._announce = announce
        pad = self.FromDIP(12)
        sizer = wx.BoxSizer(wx.VERTICAL)
        sizer.Add(
            wx.StaticText(self, label=tr("&Instructions the agent follows in this tab:")),
            0,
            wx.LEFT | wx.RIGHT | wx.TOP,
            pad,
        )
        self.instructions = wx.TextCtrl(
            self,
            value=options.instructions,
            style=wx.TE_MULTILINE | wx.TE_RICH2,
            name=tr("Instructions for this tab"),
        )
        self.instructions.SetMinSize(self.FromDIP(wx.Size(480, 140)))
        sizer.Add(self.instructions, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
        self.style: Optional[wx.Choice] = None
        self._styles = [""]
        if styles is not None:
            self._styles += [name for name in styles if name]
            if options.output_style not in self._styles:
                # Kept as a choice, so Save does not quietly drop it.
                self._styles.append(options.output_style)
            sizer.Add(
                wx.StaticText(self, label=tr("&Output style:")),
                0,
                wx.LEFT | wx.RIGHT | wx.TOP,
                pad,
            )
            self.style = wx.Choice(
                self, choices=[tr("Your Claude Code setting"), *self._styles[1:]]
            )
            self.style.SetName(tr("Output style"))
            self.style.SetSelection(self._styles.index(options.output_style))
            sizer.Add(self.style, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
        note = wx.StaticText(
            self,
            label=tr(
                "Kept until this tab closes. Instructions count from your next message; "
                "choose a style before the first one, as a conversation may keep its own."
            ),
        )
        note.Wrap(self.FromDIP(480))
        sizer.Add(note, 0, wx.ALL, pad)
        row = wx.BoxSizer(wx.HORIZONTAL)
        # Enter starts a new line in the instructions, so no button takes it there.
        ok = wx.Button(self, wx.ID_OK, tr("&Save"))
        ok.SetDefault()
        row.Add(ok, 0, wx.RIGHT, pad)
        row.Add(wx.Button(self, wx.ID_CANCEL, tr("Cancel")))
        sizer.Add(row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, pad)
        self.SetSizerAndFit(sizer)
        ok.Bind(wx.EVT_BUTTON, lambda _e: self._save())
        self.instructions.SetFocus()
        self.CentreOnParent()

    def options(self) -> SessionOptions:
        style = self._styles[self.style.GetSelection()] if self.style else ""
        return SessionOptions(self.instructions.GetValue().strip(), style)

    def _save(self) -> None:
        length = len(self.options().instructions)
        if length > MOST_CHARACTERS:
            self._announce(
                tr(
                    "The instructions are {length} characters. The most is {most}.",
                    length=length,
                    most=MOST_CHARACTERS,
                )
            )
            self.instructions.SetFocus()
            return
        self.EndModal(wx.ID_OK)
