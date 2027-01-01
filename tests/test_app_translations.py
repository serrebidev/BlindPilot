"""Filters, orders, access keys and row labels work in any interface language."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import wx

import blindpilot_app as app
import localization
import terminal_handoff
from markdown_rows import Row


@pytest.fixture(params=["it", "pl"])
def translated(request, monkeypatch):
    monkeypatch.setattr(localization, "_catalog", localization.CATALOGS[request.param])


def test_the_filter_keeps_english_names_and_the_groups_own_names(translated, wx_app):
    frame = wx.Frame(None)
    try:
        dialog = app.SessionFilterDialog(
            frame,
            {"Group": ["(Ungrouped)", "Hidden"], "Visibility": ["Current", "Hidden"]},
            {"Visibility": ["Hidden"]},
            [{"Group": ["Hidden"], "Visibility": ["Current"]}],
        )
        assert dialog.excluded() == {"Visibility": ["Hidden"]}
        assert dialog.boxes["Visibility"].GetString(1) == localization.tr("Hidden") != "Hidden"
        assert dialog.boxes["Group"].GetString(1) == "Hidden"
        dialog.Destroy()
    finally:
        frame.Destroy()


def test_help_names_the_access_key_of_the_translated_button(monkeypatch):
    assert app._access_key("&Reply…") == "Alt+R"
    monkeypatch.setattr(localization, "_catalog", {"&Reply…": "Od&powiedz…"})
    assert app._access_key("&Reply…") == "Alt+P"


def test_commands_are_found_in_translated_rows(monkeypatch):
    monkeypatch.setattr(
        localization,
        "_catalog",
        {"Running: {command}": "Polecenie: {command}", "Failed: {name}": "Błąd: {name}"},
    )
    rows = [
        Row(kind="tool", label=text, payload=text, response_number=1)
        for text in ("Polecenie: ls", "Błąd: Bash")
    ]
    found = app.SessionPanel.command_items(SimpleNamespace(_rows=rows))
    assert [item.label for item in found] == ["ls, failed"]


def test_every_slash_command_has_a_translated_description(translated):
    untranslated = {
        about
        for backend in app.BACKEND_IDS
        for _name, about in app._static_slash_commands_for_backend(backend)
        if app._slash_description(about) == about
    }
    assert not untranslated
    console = app._slash_description(f"List hooks {app._CONSOLE_TAG}")
    assert console == f"List hooks {localization.tr(app._CONSOLE_TAG)}"
    assert terminal_handoff.TAG.startswith("[")
