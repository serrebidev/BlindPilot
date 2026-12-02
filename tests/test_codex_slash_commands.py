"""Codex's BlindPilot slash commands, and its token-activity lines.

Codex is driven through its app-server, so its terminal slash commands are
never parsed: the ones BlindPilot can do itself are dispatched by
SessionPanel._codex_command, in _commandcode_command's style and on the
stand-in panel pattern its tests use. _codex_activity_lines is pure.

Run from the project root:

    python -m pytest tests/test_codex_slash_commands.py -q
"""

from __future__ import annotations

import datetime
from types import MethodType

import pytest

import agent_backends
import blindpilot_app as app
from agent_backends import _codex_activity_lines
from doubles import Prompt, panel_stub
from markdown_rows import Row


def panel(prompt_text: str = "", **overrides):
    """A Codex session panel stand-in carrying what _codex_command touches."""
    fields = {
        "prompt": Prompt(prompt_text),
        "cwd": "/work",
        "mode": "default",
        "tab_title": "Old name",
        "_session_id": None,
        "_session_backend": app.BACKEND_CODEX,
        "selected_backend": lambda: app.BACKEND_CODEX,
    }
    fields.update(overrides)
    tab = panel_stub(**fields)
    tab._codex_command = MethodType(app.SessionPanel._codex_command, tab)
    return tab


def test_the_picker_lists_the_codex_commands_as_blindpilot_handled():
    commands = dict(app._static_slash_commands_for_backend(app.BACKEND_CODEX))
    for name in (
        "/diff",
        "/copy",
        "/export",
        "/mcp",
        "/permissions",
        "/plan [task]",
        "/rename [name]",
        "/init",
        "/recap",
        "/fork",
    ):
        assert name in commands, name
        assert commands[name].endswith("[BlindPilot]"), name
    # Another backend's list does not gain them.
    other = dict(app._static_slash_commands_for_backend(app.BACKEND_CLAUDE))
    assert "/fork" not in other and "/recap" not in other


@pytest.mark.parametrize(
    "command,method",
    [("/diff", "open_changed_files"), ("/export", "export_conversation")],
)
def test_commands_open_what_blindpilot_already_has(command, method):
    opened = []
    tab = panel(command, **{method: lambda: opened.append(method)})
    assert tab._codex_command(command) is True
    assert opened == [method]
    assert tab.prompt.GetValue() == ""


def test_mcp_opens_codex_servers(monkeypatch):
    opened = []
    monkeypatch.setattr(app.wx, "CallAfter", lambda fn: fn())
    tab = panel("/mcp", open_codex_mcp=lambda: opened.append(True))
    assert tab._codex_command("/mcp") is True
    assert opened == [True]
    assert tab.prompt.GetValue() == ""


@pytest.mark.parametrize("backend", [app.BACKEND_CODEX, app.BACKEND_CLAUDE])
@pytest.mark.parametrize("command", ["@", "/mention"])
def test_file_picker_opens_without_sending(monkeypatch, backend, command):
    drafts = []
    tab = panel(command, selected_backend=lambda: backend)
    tab.mention_file = lambda: drafts.append(tab.prompt.GetValue())
    monkeypatch.setattr(app.wx, "CallAfter", lambda fn: fn())
    app.SessionPanel._on_send(tab)
    assert drafts == [""]


def test_copy_copies_the_last_response(monkeypatch):
    copied = []
    monkeypatch.setattr(app, "_copy_to_clipboard", lambda text: copied.append(text) or True)
    tab = panel(
        "/copy",
        _turns=[
            app.Turn(prompt="one", response="first answer", response_number=1),
            app.Turn(prompt="two", response="second answer", response_number=2),
        ],
    )
    assert tab._codex_command("/copy") is True
    assert copied == ["second answer"]
    assert tab.announced == ["Last response copied"]


def test_copy_with_nothing_to_copy_is_spoken(monkeypatch):
    monkeypatch.setattr(app, "_copy_to_clipboard", lambda _text: True)
    tab = panel("/copy")
    assert tab._codex_command("/copy") is True
    assert tab.announced and tab.announced[0].startswith("Error:")


def test_permissions_announces_and_sets_the_mode():
    modes = []
    tab = panel("/permissions", _set_mode=modes.append)
    assert tab._codex_command("/permissions") is True
    assert tab.announced == ["Permission mode: Default"]
    assert tab._codex_command("/permissions auto-accept") is True
    assert modes == ["acceptEdits"]
    assert tab._codex_command("/permissions yolo") is True
    assert modes == ["acceptEdits", "bypassPermissions"]
    assert tab._codex_command("/permissions nonsense") is True
    assert tab.announced[-1].startswith("Error: Choose a mode:")
    assert modes == ["acceptEdits", "bypassPermissions"]


def test_plan_switches_to_codex_plan_mode_and_sends_the_task():
    modes = []
    tab = panel("/plan add a search feature", _set_mode=modes.append)
    assert tab._codex_command("/plan add a search feature") is False
    assert modes == ["plan"]
    assert tab.prompt.GetValue() == "add a search feature"
    bare = panel("/plan", _set_mode=modes.append)
    assert bare._codex_command("/plan") is True
    assert bare.prompt.GetValue() == ""


def test_rename_names_the_conversation_and_bare_rename_announces_it():
    titles = []
    tab = panel(
        "/rename Release notes draft",
        _on_title=lambda _panel, title: titles.append(title),
    )
    assert tab._codex_command("/rename Release notes draft") is True
    assert titles == ["Release notes draft"]
    assert tab._session_title == "Release notes draft"
    assert tab.announced == ["Renamed to Release notes draft"]
    tab.tab_title = "Release notes draft"
    assert tab._codex_command("/rename") is True
    assert tab.announced[-1] == "Conversation name: Release notes draft"


def test_rename_is_the_name_recent_conversations_lists(monkeypatch):
    config = {"conversation_names": {"codex:other": "Kept"}}
    saved = []
    monkeypatch.setattr(app, "_load_config", lambda: config)
    monkeypatch.setattr(app, "_save_config", lambda cfg: saved.append(cfg) or True)
    tab = panel("/rename New", _session_id="s1", _on_title=lambda *_args: None)
    assert tab._codex_command("/rename New") is True
    assert saved[0]["conversation_names"] == {"codex:other": "Kept", "codex:s1": "New"}


def test_usage_reports_token_activity_with_the_limits(monkeypatch):
    monkeypatch.setattr(agent_backends, "_codex_usage_result", lambda *_args: {"rateLimits": {}})
    monkeypatch.setattr(
        agent_backends, "_codex_activity_result", lambda *_args: {"summary": {"lifetimeTokens": 5}}
    )
    assert "Tokens, lifetime: 5" in agent_backends._codex_usage_lines("codex", 5)


def test_init_reuses_the_command_code_wording():
    tab = panel("/init")
    assert tab._codex_command("/init") is False
    assert tab.prompt.GetValue() == app._AGENTS_INIT_PROMPT
    assert "create or update AGENTS.md" in tab.prompt.GetValue()


def test_recap_asks_for_a_summary_without_tools_or_file_changes():
    tab = panel("/recap")
    assert tab._codex_command("/recap") is False
    text = tab.prompt.GetValue()
    assert "Summarise this conversation so far" in text
    assert "Do not use any tools" in text
    assert "do not change any files" in text


def test_fork_branches_from_the_newest_message(monkeypatch):
    branched = []
    frame = type(
        "Frame",
        (),
        {"_recover_agent_response": lambda _self, panel, row, retry: branched.append((row, retry))},
    )()
    monkeypatch.setattr(app.wx, "GetTopLevelParent", lambda _tab: frame)
    monkeypatch.setattr(app.wx, "CallAfter", lambda fn, *args: fn(*args))
    newest = Row(kind="header", label="Response 2", payload="second", response_number=2)
    tab = panel(
        "/fork",
        _turns=[
            app.Turn(prompt="one", response="first", response_number=1),
            app.Turn(prompt="two", response="second", response_number=2),
        ],
        _rows=[
            Row(kind="header", label="Response 1", payload="first", response_number=1),
            newest,
        ],
    )
    assert tab._codex_command("/fork") is True
    assert branched == [(newest, False)]
    assert tab.prompt.GetValue() == ""


def test_fork_with_no_conversation_is_spoken():
    tab = panel("/fork")
    assert tab._codex_command("/fork") is True
    assert tab.announced == ["Error: Nothing to fork yet"]


@pytest.mark.parametrize(
    "command",
    ["/status", "/clear", "/model gpt-5", "/usage", "/connect", "/btw hello", "/unknown", "hello"],
)
def test_other_input_is_left_for_on_send_or_the_model(command):
    tab = panel(command)
    assert tab._codex_command(command) is False
    assert tab.prompt.GetValue() == command


def test_a_bare_only_command_with_an_argument_is_spoken_not_sent():
    tab = panel("/diff please")
    assert tab._codex_command("/diff please") is True
    assert tab.announced == ["Usage: /diff takes no arguments"]


def test_on_send_dispatches_codex_commands_without_launching_a_turn():
    """The full send path: /diff is handled before anything is launched."""
    from test_send_race import _panel

    tab = _panel("/diff")
    tab._session_backend = app.BACKEND_CODEX
    tab.selected_backend = lambda: app.BACKEND_CODEX
    tab._codex_command = MethodType(app.SessionPanel._codex_command, tab)
    opened = []
    tab.open_changed_files = lambda: opened.append(True)
    app.SessionPanel._on_send(tab)
    assert opened == [True]
    assert tab.prompt.GetValue() == ""


def _day(offset: int) -> str:
    return (datetime.date.today() - datetime.timedelta(days=offset)).isoformat()


def test_activity_lines_report_today_week_lifetime_and_busiest_day():
    payload = {
        "summary": {
            "lifetimeTokens": 5000,
            "peakDailyTokens": 999,
            "longestRunningTurnSec": 42,
            "currentStreakDays": 3,
            "longestStreakDays": 9,
        },
        "dailyUsageBuckets": [
            {"startDate": _day(0), "tokens": 100},
            {"startDate": _day(3), "tokens": 50},
            {"startDate": _day(10), "tokens": 999},
        ],
    }
    assert _codex_activity_lines(payload) == [
        "Tokens today: 100",
        "Tokens, last 7 days: 150",
        "Tokens, lifetime: 5,000",
        f"Busiest day: {_day(10)}, 999 tokens",
    ]


def test_activity_lines_skip_nulls_and_bad_rows():
    payload = {
        "summary": {"lifetimeTokens": None, "peakDailyTokens": None},
        "dailyUsageBuckets": [
            {"startDate": _day(1), "tokens": None},
            {"startDate": "not-a-date", "tokens": 10},
            "junk",
        ],
    }
    assert _codex_activity_lines(payload) == []
    assert _codex_activity_lines(None) == []
    assert _codex_activity_lines({}) == []
    assert _codex_activity_lines({"summary": None, "dailyUsageBuckets": None}) == []


def test_activity_lines_fall_back_to_the_summary_peak_without_buckets():
    payload = {
        "summary": {"lifetimeTokens": 1200, "peakDailyTokens": 777},
        "dailyUsageBuckets": None,
    }
    assert _codex_activity_lines(payload) == ["Tokens, lifetime: 1,200", "Busiest day: 777 tokens"]
