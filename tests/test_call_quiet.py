"""A voice call owns the ear and the screen while it lasts.

Two things used to interrupt one. A backend's question opened its modal
dialog over the call, stealing the window and the focus and leaving the
person dismissing boxes instead of talking. And the event stream -
notices, tool steps, results, thinking - kept being read out over the
conversation, because the call is carried by muse-cli while BlindPilot's
own narration never knew one was running.

So while a call is up: a question is announced and written into the list
as a notice row, options spelled out, with no dialog; and `_say` declines
the event stream, leaving the lines in the list and on the status bar.
The assistant's own words still speak - they are the conversation - and
the call's own announcements (the greeting that says how to hang up, the
farewell) travel the frame's `_announce_setting` path, not `_say`, so
they are untouched. When the call ends, everything speaks as before.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import wx

import blindpilot_app as app
import brynify_gui
import museai_call
import question_dialog
from doubles import panel_stub
from questions import Question, QuestionOption

QUESTIONS = (
    Question(
        question="Tabs or spaces?",
        options=(
            QuestionOption("Tabs", "Tab characters."),
            QuestionOption("Spaces", ""),
        ),
    ),
)


@pytest.fixture(autouse=True)
def _capture(monkeypatch):
    said: list[str] = []
    monkeypatch.setattr(app, "announce", said.append)
    return said


@pytest.fixture
def call_active(monkeypatch):
    monkeypatch.setattr(museai_call, "engine_running", lambda: True)


@pytest.fixture
def no_call(monkeypatch):
    monkeypatch.setattr(museai_call, "engine_running", lambda: False)


def _panel(monkeypatch):
    """A panel stub speaking through the real `_say`, as the narration tests build."""
    monkeypatch.setattr(app.SETTINGS, "narration", app.NARRATION_EVERYTHING)
    monkeypatch.setattr(app.SETTINGS, "live_rows", True)
    monkeypatch.setattr(app.SETTINGS, "speak_live", True)
    monkeypatch.setattr(app.SETTINGS, "show_thinking", True)
    panel = panel_stub(_response_count=1, _stream_response=1, GetParent=lambda: None)
    panel._say = lambda text, kind="assistant": app.SessionPanel._say(panel, text, kind)
    return panel


# ----- the event stream during a call -----


@pytest.mark.parametrize("kind", ["notice", "tool", "result", "thinking", "subagent"])
def test_events_are_not_spoken_during_a_call(monkeypatch, call_active, _capture, kind):
    panel = _panel(monkeypatch)

    assert panel._say("Something happened", kind) is False
    assert _capture == []
    # The line is not lost: the status bar still mirrors it.
    assert panel.status == ["Something happened"]


def test_the_assistants_words_still_speak_during_a_call(monkeypatch, call_active, _capture):
    panel = _panel(monkeypatch)

    assert panel._say("Here is the answer", "assistant") is True
    assert _capture == ["Here is the answer"]


def test_events_speak_again_once_the_call_ends(monkeypatch, _capture):
    panel = _panel(monkeypatch)

    monkeypatch.setattr(museai_call, "engine_running", lambda: True)
    assert panel._say("During the call", "notice") is False
    monkeypatch.setattr(museai_call, "engine_running", lambda: False)
    assert panel._say("After the call", "notice") is True
    assert _capture == ["After the call"]


def test_the_calls_own_announcements_still_speak_during_a_call(call_active, _capture):
    # The greeting that explains how to hang up, and the farewell when it
    # ends, are the frame speaking about the call itself, through a path
    # the event gate never touches.
    frame = SimpleNamespace(_set_status_text=lambda _text: None)

    app.MainFrame._announce_setting(frame, "Connected to Muse. Ctrl+Shift+G hangs up.")
    app.MainFrame._announce_setting(frame, "Call ended.")

    assert _capture == ["Connected to Muse. Ctrl+Shift+G hangs up.", "Call ended."]


# ----- a question during a call -----


def _question_panel(monkeypatch):
    monkeypatch.setattr(app, "_notify_if_away", lambda *_args: None)
    panel = panel_stub(decisions=[], _response_count=2, _stream_response=None, _worker=None)

    def during_call(questions, backend):
        return app.SessionPanel._question_during_call(panel, questions, backend)

    panel._question_during_call = during_call
    return panel


class _FakeDialog:
    """Stands in for the question dialog, recording that it was built."""

    built: list = []

    def __init__(self, *args, **kwargs):
        type(self).built.append((args, kwargs))

    def ShowModal(self):
        return wx.ID_CANCEL

    def Destroy(self):
        pass

    def answers(self):
        return []


@pytest.fixture
def fake_dialog(monkeypatch):
    # The stale-patch guard's own rule: a name held by value in several
    # modules is patched in every one of them, or the patch reaches only
    # some of the code holding it. The dialog class is defined in
    # question_dialog and held by blindpilot_app and brynify_gui too.
    _FakeDialog.built = []
    monkeypatch.setattr(app, "QuestionDialog", _FakeDialog)
    monkeypatch.setattr(question_dialog, "QuestionDialog", _FakeDialog)
    # brynify_gui imports the class inside the function that uses it, so
    # it holds no module-level name until then; the patch creates it for
    # the test rather than replacing one.
    monkeypatch.setattr(brynify_gui, "QuestionDialog", _FakeDialog, raising=False)
    return _FakeDialog


def test_a_question_during_a_call_opens_no_dialog(monkeypatch, call_active, fake_dialog):
    panel = _question_panel(monkeypatch)

    result = app.SessionPanel._show_question_dialog(panel, QUESTIONS)

    assert result is None
    assert fake_dialog.built == []
    # The question is in the list as a notice row, options spelled out, so
    # it can be read and answered in words once the call is over.
    assert [row.kind for row in panel._rows] == ["notice"]
    row = panel._rows[0]
    assert "Tabs or spaces?" in row.label
    assert "Option: Tabs: Tab characters." in row.payload
    assert "Option: Spaces" in row.payload
    # It is announced, in words that say where it went and why.
    assert any("asking a question" in text for text in panel.announced)
    assert any("no dialog during your call" in text for text in panel.announced)
    # And it is recorded with the decisions, as one that went unanswered.
    label = app.backend_label(app.BACKEND_CLAUDE)
    assert panel.decisions == [
        (f"{label} asked: Tabs or spaces?", "Left unanswered (asked during your call)")
    ]


def test_a_question_with_no_call_opens_the_dialog_as_before(monkeypatch, no_call, fake_dialog):
    panel = _question_panel(monkeypatch)

    result = app.SessionPanel._show_question_dialog(panel, QUESTIONS)

    assert result is None  # Dismissed, as it is when nobody answers.
    assert len(fake_dialog.built) == 1
    assert panel._rows == []
    label = app.backend_label(app.BACKEND_CLAUDE)
    assert panel.decisions == [(f"{label} asked: Tabs or spaces?", "Left unanswered")]
