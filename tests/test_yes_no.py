"""Yes or No questions: Escape is No, and other message boxes stay the system's."""

from __future__ import annotations

import pytest

wx = pytest.importorskip("wx")

import yes_no  # noqa: E402


@pytest.mark.parametrize("style", [wx.YES_NO, wx.YES_NO | wx.NO_DEFAULT])
def test_escape_is_no_and_the_default_is_the_one_asked_for(wx_app, style):
    with yes_no.YesNoDialog(None, "Save R&D?", "Save", style) as dialog:
        assert dialog.GetEscapeId() == wx.ID_NO
        wanted = wx.ID_NO if style & wx.NO_DEFAULT else wx.ID_YES
        assert dialog.GetDefaultItem().GetId() == wanted
        text = next(c for c in dialog.GetChildren() if isinstance(c, wx.StaticText))
        assert text.GetLabelText() == "Save R&D?"


@pytest.mark.parametrize(("key", "answer"), [("Y", wx.ID_YES), ("N", wx.ID_NO)])
def test_y_and_n_answer_without_alt(wx_app, key, answer):
    with yes_no.YesNoDialog(None, "Go?", "Go", wx.YES_NO) as dialog:
        ended = []
        dialog.EndModal = ended.append
        event = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
        event.SetKeyCode(ord(key))
        dialog._on_key(event)
        assert ended == [answer]


def test_only_a_plain_yes_or_no_uses_this_window(monkeypatch):
    system, asked = [], []
    monkeypatch.setattr(yes_no, "_system_box", lambda *args: system.append(args[2]) or wx.OK)

    class Dialog:
        def __init__(self, *_args):
            asked.append(True)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def ShowModal(self):
            return wx.ID_CANCEL

    monkeypatch.setattr(yes_no, "YesNoDialog", Dialog)
    assert yes_no.message_box("Hi", "Title") == wx.OK
    yes_no.message_box("Save?", "Title", wx.YES_NO | wx.CANCEL)
    assert len(system) == 2 and not asked
    assert yes_no.message_box("Go?", "Title", wx.YES_NO | wx.ICON_QUESTION) == wx.NO
    assert asked == [True]


def test_only_windows_needs_it(monkeypatch):
    before = wx.MessageBox
    monkeypatch.setattr(wx, "MessageBox", before)
    monkeypatch.setattr(yes_no.sys, "platform", "linux")
    yes_no.install()
    assert wx.MessageBox is before
    monkeypatch.setattr(yes_no.sys, "platform", "win32")
    yes_no.install()
    assert wx.MessageBox is yes_no.message_box
