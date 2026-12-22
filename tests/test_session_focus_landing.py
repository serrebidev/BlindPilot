"""Moving into a session's responses lands on its newest message, not the top."""

from __future__ import annotations

import pytest
import wx

import blindpilot_app as app
from test_project_actions import window  # noqa: F401 -- the shared window fixture


def _row(kind: str, text: str, start: bool = False) -> app.Row:
    row = app.Row(kind, text, text, 1)
    row.message_start = start
    return row


def _fill(page) -> None:
    page._rows = [
        _row("you", "first question"),
        _row("header", "Response 1"),
        _row("prose", "first answer", start=True),
        _row("you", "second question"),
        _row("header", "Response 2"),
        _row("prose", "second answer", start=True),
        _row("prose", "its second paragraph"),
    ]
    page._refresh_list()


def _landed(page) -> str:
    return page._displayed[page._selected_row()].label


@pytest.mark.parametrize("text_view", [False, True])
def test_entering_lands_on_the_start_of_the_latest_message(window, monkeypatch, text_view):  # noqa: F811
    monkeypatch.setattr(app.SETTINGS, "text_view", text_view)
    page = window.notebook.GetCurrentPage()
    page.apply_view_mode()
    _fill(page)
    # Chosen before focus arrives, or the reader speaks the old row first.
    at_focus: list[str] = []
    monkeypatch.setattr(page._responses_ctrl(), "SetFocus", lambda: at_focus.append(_landed(page)))

    page.focus_first_control()
    page._select_row(0)
    page.focus_first_control()  # nothing new: the place is kept
    page._rows.append(_row("you", "third question"))
    page._refresh_list(append_only=True)
    assert _landed(page) == "first question"  # arriving rows move nobody
    page.focus_first_control()

    assert at_focus == ["second answer", "first question", "third question"]


def test_shift_tab_from_the_prompt_lands_there_too(window, monkeypatch):  # noqa: F811
    page = window.notebook.GetCurrentPage()
    _fill(page)
    page._select_row(0)
    monkeypatch.setattr(
        type(window),
        "_focus_is_within",
        staticmethod(lambda _focus, control: control is page.prompt),
    )
    window._route_agent_tab(wx.Window.FindFocus(), True)
    assert _landed(page) == "second answer"


def test_a_message_that_arrived_while_reading_does_not_move_the_return(window, monkeypatch):  # noqa: F811
    page = window.notebook.GetCurrentPage()
    _fill(page)
    page.focus_first_control()
    page._select_row(0)
    page._rows.append(_row("you", "third question"))
    page._refresh_list(append_only=True)
    monkeypatch.setattr(
        type(window),
        "_focus_is_within",
        staticmethod(lambda _focus, control: control is page._responses_ctrl()),
    )
    window._route_agent_tab(wx.Window.FindFocus(), False)
    page.focus_first_control()
    assert _landed(page) == "first question"


def test_a_view_without_messages_lands_on_its_last_row(window):  # noqa: F811
    page = window.notebook.GetCurrentPage()
    page._rows = [_row("tool", "Run one"), _row("tool", "Run two")]
    page._refresh_list()
    page.focus_first_control()
    assert _landed(page) == "Run two"
