"""Signing in through a terminal the person can read."""

from __future__ import annotations

import types

import blindpilot_app as app
import pytest


def _launch(monkeypatch, system, installed, args):
    ran = []
    monkeypatch.setattr(app.platform, "system", lambda: system)
    monkeypatch.setattr(app.shutil, "which", lambda name: name if name in installed else None)
    monkeypatch.setattr(app.subprocess, "Popen", lambda argv, **_kwargs: ran.append(argv))
    monkeypatch.setattr(app.wx, "CallAfter", lambda *_args: None)
    wizard = types.SimpleNamespace(_on_login_terminal_opened=None)
    app.SetupWizard._launch_login_terminal(wizard, args)
    return ran[0]


@pytest.mark.parametrize(
    ("installed", "expected"),
    [
        ({"xterm", "mate-terminal"}, ["mate-terminal", "-e", "bash -c 'a b'"]),
        ({"xterm", "gnome-terminal"}, ["gnome-terminal", "--", "bash", "-c", "a b"]),
        ({"xterm"}, ["xterm", "-e", "bash", "-c", "a b"]),
    ],
)
def test_linux_prefers_a_terminal_a_screen_reader_can_read(monkeypatch, installed, expected):
    assert _launch(monkeypatch, "Linux", installed, ["bash", "-c", "a b"]) == expected


def test_mac_can_run_a_program_with_a_space_in_its_path(monkeypatch):
    ran = _launch(monkeypatch, "Darwin", set(), ["/Users/me/Application Support/x", 'a"b'])

    assert ran[-1] == (
        'tell application "Terminal" to do script "\'/Users/me/Application Support/x\' \'a\\"b\'"'
    )
