# SPDX-License-Identifier: MIT
"""muse.ai decisions in the conversation list.

A decision arrives from the worker as a "decision" activity carrying the
widget id, its options, and its pick if it has one. The panel turns it into
a lead row and one row per option; Enter on an option sends that option as
the reply. These tests drive the panel methods on a stub that records what
would be spoken, announced, and sent.
"""

from __future__ import annotations

import json
from types import MethodType

import blindpilot_app as app


class _Prompt:
    def __init__(self) -> None:
        self.value = ""

    def GetValue(self):  # noqa: N802 - wx spells it GetValue
        return self.value

    def SetValue(self, value):  # noqa: N802 - wx spells it SetValue
        self.value = value


class _Panel:
    """The slice of SessionPanel the decision path touches."""

    def __init__(self) -> None:
        self._rows: list = []
        self._displayed: list = []
        self._stream_response = None
        self._response_count = 0
        self._pending_decision = ""
        self._session_backend = ""
        self.said: list = []
        self.announced: list = []
        self.sent: list = []
        self.prompt = _Prompt()
        self._begin_stream_response = MethodType(app.SessionPanel._begin_stream_response, self)
        self._on_activity = MethodType(app.SessionPanel._on_activity, self)
        self._on_decision = MethodType(app.SessionPanel._on_decision, self)
        self._replace_decision = MethodType(app.SessionPanel._replace_decision, self)
        self._move_newest_decision_to_bottom = MethodType(
            app.SessionPanel._move_newest_decision_to_bottom, self
        )
        self._pick_option = MethodType(app.SessionPanel._pick_option, self)
        self._open_row = MethodType(app.SessionPanel._open_row, self)
        self._add_your_message = MethodType(app.SessionPanel._add_your_message, self)

    def _say(self, text, kind="assistant"):
        self.said.append((kind, text))
        return True

    def _announce(self, text, urgent=False):
        self.announced.append(text)

    def _refresh_list(self, *, append_only=False):
        pass

    def _run_in_progress(self):
        return False

    def send_now(self):
        self.sent.append(self.prompt.GetValue())


def _decision(widget_id="w1", options=("Red", "Blue"), selected=None):
    return json.dumps({"id": widget_id, "options": list(options), "selected": selected})


def test_a_waiting_decision_becomes_rows_and_is_announced():
    panel = _Panel()
    panel._on_activity("decision", _decision())

    # The decision rows group under the response header, like any other rows.
    assert [row.kind for row in panel._rows] == ["header", "decision", "option", "option"]
    assert panel._rows[1].label.startswith("Muse asks you to choose")
    assert [row.label for row in panel._rows[2:]] == ["Option: Red", "Option: Blue"]
    assert [row.payload for row in panel._rows[2:]] == ["Red", "Blue"]
    assert all(row.decision_id == "w1" for row in panel._rows[1:])
    assert panel._pending_decision == "w1"
    assert any("Decision needed" in text for _kind, text in panel.said)


def test_an_answered_decision_is_shown_answered_and_cannot_be_picked():
    panel = _Panel()
    panel._on_activity("decision", _decision(selected="Blue"))

    assert panel._pending_decision == ""
    assert "Option: Blue (answered)" in [row.label for row in panel._rows]
    panel._displayed = panel._rows
    panel._open_row(3)
    assert panel.sent == []
    assert any("no longer waiting" in text for text in panel.announced)


def test_pressing_enter_on_an_option_sends_it_and_marks_the_answer():
    panel = _Panel()
    panel._on_activity("decision", _decision())
    panel._displayed = panel._rows

    panel._open_row(2)
    assert panel.sent == ["Red"]
    assert panel._pending_decision == ""
    assert panel._rows[2].label == "Option: Red (your answer)"

    # And it cannot be sent twice: the other option is history now.
    panel._open_row(3)
    assert panel.sent == ["Red"]


def test_a_pick_arriving_from_elsewhere_marks_the_decision_answered():
    panel = _Panel()
    panel._on_activity("decision", _decision())
    panel._on_activity("decision", _decision(selected="Blue"))

    assert len(panel._rows) == 4
    assert panel._rows[3].label == "Option: Blue (answered)"
    assert panel._pending_decision == ""


def test_typing_a_reply_replaces_a_waiting_decision():
    panel = _Panel()
    panel._on_activity("decision", _decision())
    panel._add_your_message("I will type my own answer")
    assert panel._pending_decision == ""


def test_decisions_show_in_the_conversation_and_responses_views():
    views = dict(app._ROW_VIEWS)
    assert {"decision", "option"} <= views["Conversation"]
    assert {"decision", "option"} <= views["Responses"]


def _later_message(panel, text="A later message"):
    panel._rows.append(app.Row(kind="prose", label=text, payload=text, response_number=9))


def test_a_notice_is_spoken_and_never_a_row():
    panel = _Panel()
    panel._on_activity("notice", "Connecting to muse.ai.")
    assert panel._rows == []
    assert ("notice", "Connecting to muse.ai.") in panel.said


def test_a_decision_followed_by_later_messages_moves_to_the_bottom():
    panel = _Panel()
    panel._on_activity("decision", _decision())
    _later_message(panel)
    panel._move_newest_decision_to_bottom()

    assert [row.kind for row in panel._rows] == ["header", "prose", "decision", "option", "option"]
    assert [row.label for row in panel._rows[-2:]] == ["Option: Red", "Option: Blue"]


def test_an_unanswered_decision_at_the_bottom_still_sends_on_enter():
    panel = _Panel()
    panel._on_activity("decision", _decision())
    _later_message(panel)
    panel._move_newest_decision_to_bottom()
    panel._displayed = panel._rows

    panel._open_row(len(panel._rows) - 1)
    assert panel.sent == ["Blue"]


def test_a_decision_answered_elsewhere_is_marked_where_it_stands():
    panel = _Panel()
    panel._on_activity("decision", _decision())
    _later_message(panel)
    panel._on_activity("decision", _decision(selected="Blue"))

    assert [row.kind for row in panel._rows] == ["header", "decision", "option", "option", "prose"]
    assert panel._rows[-2].label == "Option: Blue (answered)"
    panel._displayed = panel._rows
    panel._open_row(len(panel._rows) - 2)
    assert panel.sent == []


def test_a_decision_already_at_the_bottom_is_unchanged():
    panel = _Panel()
    panel._on_activity("decision", _decision())
    before = list(panel._rows)
    panel._move_newest_decision_to_bottom()
    assert panel._rows == before


def test_only_the_newest_of_two_decisions_moves():
    panel = _Panel()
    panel._on_activity("decision", _decision("w1"))
    _later_message(panel, "Between the two")
    panel._on_activity("decision", _decision("w2", ("Up", "Down")))
    _later_message(panel, "After the second")
    panel._move_newest_decision_to_bottom()

    tail = [(row.decision_id, row.kind) for row in panel._rows[-3:]]
    assert tail == [("w2", "decision"), ("w2", "option"), ("w2", "option")]
    first = next(i for i, row in enumerate(panel._rows) if row.decision_id == "w1")
    between = next(i for i, row in enumerate(panel._rows) if row.label == "Between the two")
    assert first < between


def test_a_settled_decision_is_not_announced_again_by_later_turns():
    panel = _Panel()
    panel._on_activity("decision", _decision("w1", ["Red", "Blue"], selected="Red"))
    panel.said.clear()
    again = {"id": "w1", "options": ["Red", "Blue"], "selected": "Red", "earlier": True}
    panel._on_activity("decision", json.dumps(again))
    panel._on_activity("decision", json.dumps({**again, "id": "never-shown"}))
    assert panel.said == [] and len(panel._rows) == 4


def test_a_question_answered_by_typing_stays_behind_and_stops_asking():
    """muse.ai marks a question answered only when an option was picked."""
    panel = _Panel()
    panel._on_activity("decision", _decision(options=["Submit it for me"]))
    panel._add_your_message("No, I'll submit it later")
    _later_message(panel, "Understood")
    panel._move_newest_decision_to_bottom()
    assert [row.kind for row in panel._rows] == ["header", "decision", "option", "you", "prose"]
    assert "own words" in panel._rows[1].label


def test_a_question_answered_by_typing_on_the_phone_stops_asking():
    panel = _Panel()
    panel._on_activity("decision", _decision())
    _later_message(panel)
    old = {**json.loads(_decision()), "replaced": True, "earlier": True}
    panel._on_activity("decision", json.dumps(old))
    panel._move_newest_decision_to_bottom()
    assert panel._pending_decision == "" and panel._rows[-1].kind == "prose"
    assert "own words" in panel._rows[1].label
