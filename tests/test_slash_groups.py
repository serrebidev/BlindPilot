# SPDX-License-Identifier: MIT
"""The slash picker opens on a short list, and every command is still in it."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import wx

import agent_backends
import blindpilot_app as app
import claude_session
from doubles import Prompt, panel_stub


@pytest.fixture(autouse=True)
def clear_slash_cache():
    app._slash_commands_cache.clear()
    yield
    app._slash_commands_cache.clear()


@pytest.mark.parametrize("backend", agent_backends.BACKEND_IDS)
def test_the_everyday_list_is_short_and_nothing_is_left_out(backend):
    commands = app._static_slash_commands_for_backend(backend)
    groups = app._slash_command_groups(backend, commands)
    assert len(groups) == len(commands)
    assert set(groups) <= set(app._SLASH_GROUPS)
    everyday = [c[0] for c, g in zip(commands, groups, strict=True) if g == app._SLASH_EVERYDAY]
    assert 8 <= len(everyday) <= 21, everyday
    # Two rows for one word would be read as two commands.
    words = [name.split()[0] for name in everyday]
    assert len(words) == len(set(words)), everyday
    assert app._SLASH_SKILLS not in groups


@pytest.mark.parametrize("backend", agent_backends.BACKEND_IDS)
def test_no_command_is_listed_twice(backend):
    names = [name for name, _ in app._static_slash_commands_for_backend(backend)]
    assert len(names) == len(set(names))


def test_claude_lists_its_own_commands_and_skills(monkeypatch):
    body = {
        "commands": [
            {"name": "goal", "description": "Set a goal", "builtin": True},
            {"name": "effort", "description": "Set effort", "builtin": True},
            {"name": "pdf", "description": "Work with PDF files"},
            {"name": "diff", "description": "This project's own diff"},
            {"name": "two words", "description": "Not a command"},
            {"name": "__internal", "description": "Plumbing", "builtin": True},
            {"name": 3},
            "nonsense",
        ]
    }
    live = claude_session.commands_from_init(body)
    monkeypatch.setattr(claude_session, "fetch_commands", lambda _cwd=None: live)

    commands = app._slash_commands_for_backend(app.BACKEND_CLAUDE, "/work")
    groups = dict(
        zip([c[0] for c in commands], app._slash_command_groups("claude", commands), strict=True)
    )

    assert groups["/goal"] == app._SLASH_EVERYDAY
    assert groups["/pdf"] == app._SLASH_SKILLS
    # BlindPilot's effort stays; the project's own /diff is what /diff runs.
    assert "/effort" not in groups and "/effort [level]" in groups
    assert dict(commands)["/diff"] == "This project's own diff"
    assert "/two words" not in groups and "/__internal" not in groups
    assert claude_session.commands_from_init({}) is None


def test_a_claude_that_does_not_answer_is_an_error_not_a_short_list(monkeypatch):
    monkeypatch.setattr(claude_session, "fetch_commands", lambda _cwd=None: None)
    with pytest.raises(OSError):
        app._slash_commands_for_backend(app.BACKEND_CLAUDE, "/work")


@pytest.fixture
def dialog(frame):
    dlg = app.SlashCommandDialog(
        frame,
        "Choose",
        ["/copy. Copy", "/goal pause. Pause", "/pdf. PDF files", "Refresh"],
        [app._SLASH_EVERYDAY, app._SLASH_MORE, app._SLASH_SKILLS],
    )
    try:
        yield dlg
    finally:
        dlg.Destroy()


def _shown(dlg):
    return [row.label for row in dlg.list_box.GetRows()]


def test_the_picker_opens_on_everyday_and_show_reaches_the_rest(dialog):
    assert _shown(dialog) == ["/copy. Copy", "Refresh"]
    dialog.group_picker.SetSelection(2)
    dialog._on_group()
    assert _shown(dialog) == ["/pdf. PDF files", "Refresh"]
    assert dialog.GetSelection() == 2
    dialog.group_picker.SetSelection(3)
    dialog._on_group()
    assert len(_shown(dialog)) == 4


def test_a_search_looks_through_every_part(dialog, monkeypatch):
    said = []
    monkeypatch.setattr(app, "announce", lambda text, **_k: said.append(text))
    dialog.search_box.ChangeValue("pdf files")
    dialog._on_search()
    assert _shown(dialog) == ["/pdf. PDF files"]
    assert dialog.GetSelection() == 2

    dialog.search_box.ChangeValue("zebra")
    dialog._on_search()
    ended = []
    dialog.EndModal = ended.append
    assert dialog.GetSelection() == wx.NOT_FOUND
    dialog._accept()
    assert ended == [] and said, "Enter on no match has to say so and stay"


def test_late_results_keep_the_part_and_the_command(dialog):
    dialog.group_picker.SetSelection(1)
    dialog._on_group()
    dialog.SetLabels(
        ["/new. New", "/goal pause. Pause", "Refresh"], [app._SLASH_MORE, app._SLASH_MORE]
    )
    assert _shown(dialog) == ["/new. New", "/goal pause. Pause", "Refresh"]
    assert dialog.GetSelection() == 1


def _tab(text, backend=app.BACKEND_CLAUDE, **overrides):
    fields = {
        "prompt": Prompt(text),
        "cwd": "/work",
        "mode": "default",
        "model": "opus",
        "tab_title": "Old",
        "_session_id": "abc",
        "_session_backend": backend,
        "selected_backend": lambda: backend,
    }
    fields.update(overrides)
    return panel_stub(**fields)


FRAME_ACTIONS = {
    "/login": "_manage_backends",
    "/memory": "_claude_files_active",
    "/rewind": "_put_files_back_active",
    "/settings": "_settings_files_active",
    "/skills": "_claude_files_active",
    "/tasks": "_stop_background_task_active",
}
PANEL_ACTIONS = {
    "/diff": "open_changed_files",
    "/effort": "open_model_dialog",
    "/export": "export_conversation",
    "/help": "_pick_slash_command",
    "/permissions": "open_chat_permissions",
}


@pytest.mark.parametrize("command", [*FRAME_ACTIONS, *PANEL_ACTIONS])
def test_a_terminal_only_command_opens_blindpilots_own(command, monkeypatch):
    called = []
    monkeypatch.setattr(app.wx, "CallAfter", lambda fn, *a: fn(*a))
    frame = SimpleNamespace(
        **{name: (lambda n=name: called.append(n)) for name in FRAME_ACTIONS.values()}
    )
    monkeypatch.setattr(app.wx, "GetTopLevelParent", lambda _w: frame)
    tab = _tab(
        command, **{name: (lambda n=name: called.append(n)) for name in PANEL_ACTIONS.values()}
    )
    assert app.SessionPanel._shared_command(tab, app.BACKEND_CLAUDE, command) is True
    assert called == [{**FRAME_ACTIONS, **PANEL_ACTIONS}[command]]
    assert tab.prompt.GetValue() == ""


def test_every_shared_command_does_something():
    """A listed command nothing handles would be a dead row, or a KeyError."""
    handled = {*FRAME_ACTIONS, *PANEL_ACTIONS, "/copy", "/fork", "/plan", "/rename", "/mcp"}
    listed = {n.split()[0] for rows in app._SHARED_SLASH_COMMANDS.values() for n, _ in rows}
    assert listed == handled


def test_rename_is_saved_under_the_tabs_own_backend(monkeypatch):
    saved = {}
    monkeypatch.setattr(app, "_load_config", dict)
    monkeypatch.setattr(app, "_save_config", lambda cfg: saved.update(cfg) or True)
    tab = _tab("/rename Trip", _codex_ask=lambda *_a: pytest.fail("asked Codex"))
    assert app.SessionPanel._shared_command(tab, app.BACKEND_CLAUDE, "/rename Trip") is True
    assert saved["conversation_names"] == {"claude:abc": "Trip"}


def test_the_users_own_command_of_the_same_name_reaches_the_agent():
    app.remember_slash_commands(app.BACKEND_CLAUDE, "/work", [("/diff", "Ours")])
    assert app.SessionPanel._shared_command(_tab("/diff"), app.BACKEND_CLAUDE, "/diff") is False


@pytest.mark.parametrize(
    ("backend", "command"),
    [
        (app.BACKEND_CLAUDE, "/compact"),
        (app.BACKEND_CLAUDE, "/goal ship it"),
        (app.BACKEND_HERMES, "/diff"),
        (app.BACKEND_MUSE, "/plan a trip"),
        (app.BACKEND_CLAUDE, "copy this"),
    ],
)
def test_everything_else_is_left_alone(backend, command):
    assert app.SessionPanel._shared_command(_tab(command, backend), backend, command) is False
