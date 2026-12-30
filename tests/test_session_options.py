"""A tab's own instructions and output style reach the agent, and can be taken back."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import claude_session as cs
import session_options as so


@pytest.fixture(autouse=True)
def own_folder(monkeypatch, tmp_path):
    monkeypatch.setattr("agent_backends.blindpilot_config_dir", lambda: tmp_path)


def _after(command, flag):
    return Path(command[command.index(flag) + 1]).read_text(encoding="utf-8")


def test_claude_is_started_with_both_and_started_again_when_they_change():
    wants = cs.Wants(
        cwd="/w", permission_mode="", instructions='Say "così"\n& stop', output_style="Concise"
    )
    command = cs.build_command("claude", wants, "tool")
    said = _after(command, "--append-system-prompt-file")
    assert said.startswith('Say "così"\n& stop\n\n') and said.endswith(cs.ASK_THROUGH_THE_TOOL)
    assert "--append-system-prompt" not in command
    assert json.loads(_after(command, "--settings")) == {"outputStyle": "Concise"}
    plain = cs.build_command("claude", cs.Wants(cwd="/w", permission_mode=""), "tool")
    assert "--append-system-prompt" in plain and "--settings" not in plain


def test_the_styles_come_with_the_agents(monkeypatch):
    monkeypatch.setattr(
        cs, "_ask_initialize", lambda *_a: {"agents": [], "available_output_styles": ["Concise", 4]}
    )
    monkeypatch.setattr(cs, "output_styles", {})
    assert cs.fetch_agents("claude", "/w") == []
    assert cs.output_styles == {"/w": ["Concise"]}


def test_the_window(wx_app):
    said = []
    dialog = so.SessionOptionsDialog(
        None, so.SessionOptions("Be brief", "Gone"), ["default", "Concise"], said.append
    )
    try:
        # A style no longer offered stays chosen.
        assert dialog.options() == so.SessionOptions("Be brief", "Gone")
        dialog.style.SetSelection(0)
        dialog.instructions.SetValue("x" * (so.MOST_CHARACTERS + 1))
        dialog._save()
        assert "8001" in said[-1]
        dialog.instructions.SetValue("  Use British English \n")
        assert dialog.options() == so.SessionOptions("Use British English", "")
    finally:
        dialog.Destroy()
    codex = so.SessionOptionsDialog(None, so.SessionOptions(), None, said.append)
    try:
        assert codex.style is None and codex.options() == so.SessionOptions()
    finally:
        codex.Destroy()


def test_the_worker_options_carry_them():
    import backend_workers

    claude = backend_workers.worker_options(
        "claude", {"instructions": "Be brief", "output_style": "Concise"}
    )
    assert (claude.instructions, claude.output_style) == ("Be brief", "Concise")
    assert backend_workers.worker_options("codex", {"instructions": "Hi"}).instructions == "Hi"


def test_taking_instructions_back_is_said():
    from types import SimpleNamespace

    from blindpilot_app import SessionPanel

    tab = SimpleNamespace(session_options=so.SessionOptions(), _instructions_changed=False)
    assert SessionPanel._tab_instructions(tab) == ""
    tab._instructions_changed = True
    assert SessionPanel._tab_instructions(tab) == so.WITHDRAWN
    tab.session_options = so.SessionOptions("Be brief")
    assert SessionPanel._tab_instructions(tab) == "Be brief"


def test_a_change_after_claude_began_goes_beside_the_message():
    from types import SimpleNamespace

    from blindpilot_app import SessionPanel

    tab = SimpleNamespace(
        session_options=so.SessionOptions("Be brief"), _instructions_changed=True, _session_id=None
    )
    assert SessionPanel._claude_instructions(tab) == {"instructions": "Be brief"}
    tab._session_id = "s1"
    assert SessionPanel._claude_instructions(tab) == {"instructions": "Be brief", "note": ""}
    tab.session_options = so.SessionOptions("Be long")
    changed = SessionPanel._claude_instructions(tab)
    assert changed["instructions"] == "Be brief" and changed["note"].endswith("Be long")
    tab.session_options = so.SessionOptions()
    assert so.WITHDRAWN in SessionPanel._claude_instructions(tab)["note"]


def test_the_note_is_sent_and_is_not_read_back_as_the_persons_words(monkeypatch):
    from session_history import _content_text

    sent = []
    session = object.__new__(cs.ClaudeSession)
    monkeypatch.setattr(session, "write_json", lambda body: sent.append(body) or True)
    session.send_user("Hello", "Be brief")
    content = sent[0]["message"]["content"]
    assert len(content) == 2 and "Be brief" in content[1]["text"]
    assert _content_text(content, ("text",)) == "Hello"
