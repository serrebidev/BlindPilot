"""What Preferences says a new session starts with, and Codex's sign-in question."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import blindpilot_app as app
import codex_browsers


def _panel(backend):
    return SimpleNamespace(
        selected_backend=lambda: backend,
        mode="auto",
        model="",
        effort="",
        mode_picker=SimpleNamespace(SetSelection=lambda _index: None),
        set_model=lambda model, _effort: setattr(chosen, "model", model),
    )


chosen = SimpleNamespace(model="")


@pytest.mark.parametrize("on", [True, False])
def test_the_last_model_and_plan_mode_only_when_asked_for(monkeypatch, on):
    monkeypatch.setattr(app.SETTINGS, "remember_model", on)
    monkeypatch.setattr(app.SETTINGS, "codex_read_only", on)
    monkeypatch.setattr(
        app, "_load_config", lambda: {"last_models": {app.BACKEND_CODEX: ["gpt-6", "high"]}}
    )
    codex, claude = _panel(app.BACKEND_CODEX), _panel(app.BACKEND_CLAUDE)
    for panel in (codex, claude):
        app.MainFrame._set_up_new_session(SimpleNamespace(), panel, "")
    assert (codex.model, codex.effort, codex.mode) == (
        ("gpt-6", "high", "plan") if on else ("", "", "auto")
    )
    assert (claude.model, claude.mode) == ("", "auto")


def test_a_model_picked_in_about_models_wins(monkeypatch):
    monkeypatch.setattr(app.SETTINGS, "remember_model", True)
    panel = _panel(app.BACKEND_CODEX)
    app.MainFrame._set_up_new_session(SimpleNamespace(), panel, "gpt-5")
    assert chosen.model == "gpt-5" and panel.model == ""


def test_declining_the_sign_in_page_opens_nothing(monkeypatch):
    opened, shown = [], []
    monkeypatch.setattr(codex_browsers.webbrowser, "open", opened.append)
    monkeypatch.setattr(
        codex_browsers, "_may_open", lambda name, url: shown.append((name, url)) or False
    )
    row = codex_browsers.Row("notion", "", {"name": "notion"})
    page = "https://example.com/sign-in"
    said = codex_browsers._mcp_sign_in(lambda *_a, **_k: {"authorizationUrl": page}, row)
    assert shown == [("notion", page)] and not opened and said == "Sign-in page not opened"
