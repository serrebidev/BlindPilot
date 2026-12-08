"""GTK gives a list no name from the label before it; BlindPilot passes one on."""

from __future__ import annotations

import sys

import pytest
import wx

import linux_accessibility

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="GTK only")


def _names(monkeypatch, build) -> list[str]:
    named: list[str] = []
    monkeypatch.setattr(
        linux_accessibility, "set_accessible_name", lambda _handle, name: named.append(name)
    )
    app = wx.GetApp()
    linux_accessibility.name_controls_when_created(app)
    frame = wx.Frame(None)
    try:
        dialog = build(frame)
        dialog.Show()
        for _ in range(20):
            app.Yield(True)
        dialog.Destroy()
    finally:
        frame.Destroy()
        app.Unbind(wx.EVT_WINDOW_CREATE)
    return named


def test_a_list_takes_the_label_created_before_it(wx_app, monkeypatch):
    def build(frame):
        dialog = wx.Dialog(frame)
        wx.StaticText(dialog, label="Settings &files:")
        wx.ListBox(dialog, choices=["a"])
        return dialog

    assert _names(monkeypatch, build) == ["Settings files"]


def test_a_choice_dialog_list_takes_its_question(wx_app, monkeypatch):
    def build(frame):
        return wx.SingleChoiceDialog(frame, "What should Codex review?", "Review", ["a", "b"])

    assert _names(monkeypatch, build) == ["What should Codex review?"]
