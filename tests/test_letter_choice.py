"""Typing a letter in a combo box goes to the item it begins, on Linux too."""

from __future__ import annotations

import pytest

wx = pytest.importorskip("wx")

import letter_choice  # noqa: E402

MODELS = ["claude-haiku", "claude-opus", "GPT-5", "GPT-6", "Luna"]


def _type(text, start=0):
    typed, at = letter_choice.Typed(), start
    for character in text:
        found = typed.find(character, MODELS, at)
        at = at if found is None else found
    return MODELS[at]


@pytest.mark.parametrize(
    ("text", "lands_on"),
    [
        ("l", "Luna"),
        ("G", "GPT-5"),
        ("gg", "GPT-6"),
        ("ggg", "GPT-5"),
        ("ggl", "Luna"),
        ("c", "claude-opus"),
        ("claude-o", "claude-opus"),
        ("gpt-6", "GPT-6"),
        ("z", "claude-haiku"),
    ],
)
def test_where_typing_lands(text, lands_on):
    assert _type(text) == lands_on


def test_a_pause_starts_again(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(letter_choice, "time", type("Clock", (), {"monotonic": lambda: now[0]}))
    typed = letter_choice.Typed()
    assert typed.find("g", MODELS, 0) == 2
    now[0] += 2
    assert not typed.going_on()
    assert typed.find("l", MODELS, 2) == 4


def test_an_empty_list_takes_letters_quietly():
    assert letter_choice.Typed().find("a", [], wx.NOT_FOUND) is None


@pytest.mark.skipif("__WXGTK__" not in wx.PlatformInfo, reason="only GTK needs it")
def test_the_window_hears_of_the_new_choice(wx_app):
    frame = wx.Frame(None)
    try:
        choice, heard = letter_choice.LetterChoice(frame, choices=MODELS), []
        choice.SetSelection(0)
        choice.Bind(wx.EVT_CHOICE, lambda event: heard.append(event.GetString()))

        def press(key, control=False):
            event = wx.KeyEvent(wx.wxEVT_CHAR)
            event.SetUnicodeKey(ord(key))
            event.SetControlDown(control)
            event.SetEventObject(choice)
            return choice.GetEventHandler().ProcessEvent(event)

        assert press("l") and heard == ["Luna"] and choice.GetStringSelection() == "Luna"
        press("g", control=True)
        assert heard == ["Luna"]
    finally:
        frame.Destroy()
