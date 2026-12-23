"""A voice call owns the ear and the screen while it lasts.

Two things used to interrupt one. A backend's question opened its modal
dialog over the call, stealing the window and the focus and leaving the
person dismissing boxes instead of talking. And the event stream -
notices, tool steps, results, thinking - kept being read out over the
conversation, because the call is carried by muse-cli while BlindPilot's
own narration never knew one was running.

So while a call is up: a question is written into the list as a notice
row, options spelled out, with no dialog; and the panel's speech exits
all go quiet, leaving the lines in the list and on the status bar.

The first pass at this gated only `_say`, and only for the event kinds.
Live use showed the other two exits still talking over a call: `_say`
with the assistant kind read the conversation rows aloud as they landed
in the list - the list itself, narrated - because the gate let that kind
through on the theory that the assistant's words are the conversation.
They are, but the call carries them: muse-cli's own voice says them, and
the panel's reading is a second voice saying the same words. And
`_announce`, which `_say` never touches, spoke "Receiving response" as
each turn started, along with every other panel confirmation. The
independent system-speech voice that reads a finished answer had the
same problem. So now `_say` declines every kind during a call,
`_announce` mirrors to the status bar without speaking, and
`_speak_response_if_enabled` holds its peace too. The call's own
announcements (the greeting that says how to hang up, the farewell)
travel the frame's `_announce_setting` path, not any of these, so they
are untouched. When the call ends, everything speaks as before.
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


@pytest.mark.parametrize("kind", ["notice", "tool", "result", "thinking", "subagent", "assistant"])
def test_events_are_not_spoken_during_a_call(monkeypatch, call_active, _capture, kind):
    panel = _panel(monkeypatch)

    assert panel._say("Something happened", kind) is False
    assert _capture == []
    # The line is not lost: the status bar still mirrors it.
    assert panel.status == ["Something happened"]


def test_the_list_is_not_read_aloud_during_a_call(monkeypatch, call_active, _capture):
    # Rows landing in the responses list were narrated as they arrived -
    # the assistant's streamed words and the person's own, both through
    # `_say` at the assistant kind the first gate let through. The call
    # itself is saying the assistant's words already.
    panel = _panel(monkeypatch)
    panel._begin_stream_response = lambda: 1
    panel._stream_answer_rows = lambda *_args: None
    panel._flush_live_answer = lambda: None

    app.SessionPanel._on_activity(panel, "assistant", "An answer arriving")
    app.SessionPanel._on_activity(panel, "you", "Words just spoken")

    assert _capture == []


def test_the_list_speaks_again_once_the_call_ends(monkeypatch, no_call, _capture):
    panel = _panel(monkeypatch)
    panel._begin_stream_response = lambda: 1
    panel._stream_answer_rows = lambda *_args: None
    panel._flush_live_answer = lambda: None

    app.SessionPanel._on_activity(panel, "assistant", "An answer arriving")

    assert _capture != []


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


# ----- the panel's confirmations during a call -----


def _announcing_panel(monkeypatch):
    """A panel stub speaking through the real `_announce`."""
    said: list[str] = []
    monkeypatch.setattr(app, "announce", lambda text, urgent=False: said.append(text))
    panel = panel_stub()
    panel._announce = lambda text, urgent=False: app.SessionPanel._announce(panel, text, urgent)
    return panel, said


def test_receiving_response_is_not_spoken_during_a_call(monkeypatch, call_active):
    # "Receiving response" is `_announce`d as each turn starts, and
    # `_announce` never went through the `_say` gate at all.
    panel, said = _announcing_panel(monkeypatch)

    panel._announce("Receiving response")

    assert said == []
    # The line is not lost: the status bar still mirrors it.
    assert panel.status == ["Receiving response"]


def test_announcements_speak_again_once_the_call_ends(monkeypatch):
    panel, said = _announcing_panel(monkeypatch)

    monkeypatch.setattr(museai_call, "engine_running", lambda: True)
    panel._announce("During the call")
    monkeypatch.setattr(museai_call, "engine_running", lambda: False)
    panel._announce("After the call")

    assert said == ["After the call"]
    assert panel.status == ["During the call", "After the call"]


# ----- the independent system-speech voice during a call -----


def test_system_speech_holds_its_peace_during_a_call(monkeypatch, call_active):
    # The SAPI voice that reads a finished answer is a speech path of its
    # own; during a call it must not even start towards speaking.
    def _no_config():
        raise AssertionError("system speech read its settings during a call")

    monkeypatch.setattr(app, "_load_config", _no_config)
    panel = panel_stub()

    app.SessionPanel._speak_response_if_enabled(panel, "A finished answer")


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
    # It is put out through `_announce`, in words that say where it went
    # and why; on a real panel during a call that reaches the status bar
    # rather than speech, like everything else the panel would say.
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
