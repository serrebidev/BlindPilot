"""The Mac status bar carries a text VoiceOver can read, kept in step with the bar."""

from types import SimpleNamespace

import wx

import blindpilot_app as app


def test_the_status_text_is_laid_over_the_bar_and_follows_it(wx_app):
    frame = wx.Frame(None)
    try:
        bar = frame.CreateStatusBar()
        label = app._readable_status_bar(bar)
        assert label.GetParent() is bar
        frame_stub = SimpleNamespace(statusbar=bar, _status_label=label)
        app.MainFrame._set_status_text(frame_stub, "Ready & waiting")
        assert bar.GetStatusText() == "Ready & waiting"
        assert label.GetLabelText() == "Ready & waiting"
    finally:
        frame.Destroy()


def test_elsewhere_only_the_usual_status_bar_is_set():
    calls = []
    stub = SimpleNamespace(statusbar=SimpleNamespace(SetStatusText=calls.append))
    app.MainFrame._set_status_text(stub, "Ready")
    assert calls == ["Ready"]
