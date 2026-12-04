"""The second half of BlindPilot's Codex commands: notices, config, threads.

The parsing and wording functions in `agent_backends` and `codex_commands`
are pure, so most of this file needs neither a server nor a window. The
dispatch tests use the shared panel stand-in, with the account ask replaced
in `codex_commands` itself -- the name that module's own code calls.
"""

from __future__ import annotations

import sys
from types import MethodType, SimpleNamespace

import pytest

import agent_backends
import blindpilot_app as app
import codex_commands
from doubles import Prompt, panel_stub


def panel(**overrides):
    fields = {
        "prompt": Prompt(""),
        "cwd": "/work",
        "_session_id": "thread-1",
        "_session_backend": app.BACKEND_CODEX,
    }
    fields.update(overrides)
    return panel_stub(**fields)


def fake_ask(monkeypatch, answers):
    """Replace the account ask: record (method, params), answer at once."""
    calls = []

    def ask(_panel, method, params, done):
        calls.append((method, params))
        done(answers.get(method))

    monkeypatch.setattr(codex_commands, "codex_account_ask", ask)
    return calls


# ----- item 1: notices -----


def test_rerouted_names_both_models():
    assert agent_backends.codex_notice_lines(
        "model/rerouted", {"fromModel": "gpt-a", "toModel": "gpt-b"}
    ) == ["Model rerouted from gpt-a to gpt-b"]


def test_safety_buffering_needs_the_flag_and_is_said_once():
    params = {"showBufferingUi": True, "fasterModel": "gpt-fast"}
    said = agent_backends.codex_notice_lines("model/safetyBuffering/updated", params)
    assert said and "gpt-fast" in said[0]
    assert (
        agent_backends.codex_notice_lines(
            "model/safetyBuffering/updated", params, buffering_said=True
        )
        == []
    )
    assert (
        agent_backends.codex_notice_lines(
            "model/safetyBuffering/updated", {"showBufferingUi": False, "fasterModel": "gpt-fast"}
        )
        == []
    )


def test_verification_guardian_and_deprecation_notices():
    assert agent_backends.codex_notice_lines("model/verification", {"status": "passed"}) == [
        "Model verification: passed"
    ]
    assert agent_backends.codex_notice_lines("guardianWarning", {"message": "Careful"}) == [
        "Guardian warning: Careful"
    ]
    assert agent_backends.codex_notice_lines(
        "deprecationNotice", {"summary": "Old model", "details": "Gone in June"}
    ) == ["Deprecation notice: Old model Gone in June"]


def test_hook_completed_only_when_it_did_not_run_clean():
    base = {
        "run": {"eventName": "PreToolUse", "statusMessage": "no", "entries": [{"text": "denied"}]}
    }
    for status in ("failed", "blocked", "stopped"):
        lines = agent_backends.codex_notice_lines(
            "hook/completed", {"run": {**base["run"], "status": status}}
        )
        assert lines and "PreToolUse" in lines[0] and status in lines[0] and "denied" in lines[0]
    assert (
        agent_backends.codex_notice_lines("hook/completed", {"run": {"status": "completed"}}) == []
    )


def test_mcp_startup_failure_and_reauthentication():
    lines = agent_backends.codex_notice_lines(
        "mcpServer/startupStatus/updated",
        {"name": "docs", "status": "failed", "failureReason": "reauthenticationRequired"},
    )
    assert lines and "docs" in lines[0] and "Sign-in is needed" in lines[0] and "/mcp" in lines[0]
    assert (
        agent_backends.codex_notice_lines(
            "mcpServer/startupStatus/updated", {"name": "docs", "status": "ready"}
        )
        == []
    )


def test_error_notice_only_when_codex_will_retry():
    assert agent_backends.codex_notice_lines(
        "error", {"willRetry": True, "error": {"message": "boom"}}
    ) == ["Codex hit an error and will retry: boom"]
    assert agent_backends.codex_notice_lines("error", {"willRetry": False}) == []
    assert agent_backends.codex_notice_lines("nonsense", {}) == []


def test_new_item_labels():
    assert agent_backends._codex_item_label({"type": "contextCompaction"}) == (
        "Compacting the conversation"
    )
    assert "tool-x" in agent_backends._codex_item_label(
        {"type": "dynamicToolCall", "tool": "tool-x"}
    )
    assert agent_backends._codex_item_label({"type": "imageGeneration"}) == "Generating an image"


def test_an_mcp_tool_error_is_reported_as_a_result():
    from backend_workers.codex_worker import CodexWorker

    worker = object.__new__(CodexWorker)
    worker._collab = lambda _item: None
    said = []
    worker._on_activity = lambda kind, text: said.append((kind, text))
    worker._item_completed(
        {
            "type": "mcpToolCall",
            "server": "docs",
            "tool": "search",
            "status": "failed",
            "error": {"message": "denied"},
            "result": {"content": [{"type": "text", "text": "other detail"}]},
        }
    )
    assert said == [("result", "Using docs: search failed: denied")]


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("failed", [("result", "Using node_repl: js failed: Browser connection lost")]),
        ("completed", []),
    ],
)
def test_mcp_error_text_can_be_in_the_tool_result(status, expected):
    from backend_workers.codex_worker import CodexWorker

    worker = object.__new__(CodexWorker)
    worker._collab = lambda _item: None
    said = []
    worker._on_activity = lambda kind, text: said.append((kind, text))
    worker._item_completed(
        {
            "type": "mcpToolCall",
            "server": "node_repl",
            "tool": "js",
            "status": status,
            "error": None,
            "result": {"content": [{"type": "text", "text": "Browser connection lost"}]},
        }
    )
    assert said == expected


def test_panel_keeps_the_last_fifty_codex_notices():
    tab = panel()
    tab._on_activity = MethodType(app.SessionPanel._on_activity, tab)
    for index in range(55):
        tab._on_activity("notice", f"notice {index}")
    assert len(tab._codex_notices) == 50
    assert tab._codex_notices[0] == "notice 5"


# ----- item 3: /debug-config -----


def test_config_layers_hide_secret_values():
    result = {
        "layers": [
            {
                "name": "user",
                "source": "/home/x/config.toml",
                "config": {
                    "model": "gpt",
                    "providers": {"api_key": "shh", "name": "p"},
                    "env": {"HOME": "/home/x"},
                },
            }
        ]
    }
    text = "\n".join(codex_commands.config_layer_lines(result))
    assert "user (/home/x/config.toml)" in text
    assert "\n  model\n" in text
    assert "shh" not in text and "/home/x" not in text.split("env")[1]
    assert "gpt" not in text and "env.HOME" not in text


# ----- items 4-6: experimental, memories, skills -----


def test_experimental_rows_keep_only_beta_and_edits_diff():
    result = {
        "data": [
            {"name": "a", "stage": "beta", "enabled": True},
            {"name": "b", "stage": "beta", "enabled": False},
            {"name": "c", "stage": "stable", "enabled": False},
        ]
    }
    rows = codex_commands.experimental_rows(result)
    assert rows == [("a", True), ("b", False)]
    assert codex_commands.feature_edits(rows, {"b"}) == [
        {"keyPath": "features.a", "value": False, "mergeStrategy": "upsert"},
        {"keyPath": "features.b", "value": True, "mergeStrategy": "upsert"},
    ]


def test_memory_rows_and_edits():
    result = {
        "config": {
            "memories": {"use_memories": True, "generate_memories": False},
            "features": {"memories": True},
        }
    }
    rows = codex_commands.memory_rows(result)
    assert [on for _label, _path, on in rows] == [True, False, True]
    assert codex_commands.memory_edits(rows, {0, 1}) == [
        {"keyPath": "memories.generate_memories", "value": True, "mergeStrategy": "upsert"},
        {"keyPath": "features.memories", "value": False, "mergeStrategy": "upsert"},
    ]


def test_skill_rows_keep_disabled_skills_and_changes_diff():
    result = {
        "data": [
            {
                "skills": [
                    {"name": "a", "path": "/s/a", "enabled": True},
                    {"name": "b", "path": "/s/b", "enabled": False},
                    {"name": "a2", "path": "/s/a", "enabled": False},
                ]
            }
        ]
    }
    rows = codex_commands.skill_rows(result)
    assert rows == [("a", "/s/a", True), ("b", "/s/b", False)]
    assert codex_commands.skill_changes(rows, {1}) == [("/s/a", False), ("/s/b", True)]


def test_experimental_with_no_beta_features_is_spoken(monkeypatch):
    fake_ask(monkeypatch, {"experimentalFeature/list": {"data": []}})
    tab = panel()
    assert codex_commands.dispatch(tab, "/experimental", "") is True
    assert tab.announced == ["No beta experimental features are offered"]


def test_skills_with_none_in_the_folder_is_spoken(monkeypatch):
    fake_ask(monkeypatch, {"skills/list": {"data": [{"skills": []}]}})
    tab = panel()
    assert codex_commands.dispatch(tab, "/skills", "") is True
    assert tab.announced == ["No Codex skills in this folder"]


# ----- item 7: archive, unarchive, delete -----


def test_archive_and_delete_refuse_while_a_turn_runs():
    tab = panel(_run_in_progress=lambda: True)
    for name in ("/archive", "/delete"):
        assert codex_commands.dispatch(tab, name, "") is True
        assert tab.announced[-1].startswith("Error:")


def test_archive_without_a_conversation_is_spoken():
    tab = panel(_session_id=None)
    assert codex_commands.dispatch(tab, "/archive", "") is True
    assert tab.announced[-1].startswith("Error:")


def test_thread_rows_label_archived_conversations():
    result = {"data": [{"id": "t1", "name": "First"}, {"id": "t2", "preview": "second chat"}]}
    assert codex_commands.thread_rows(result) == [("t1", "First"), ("t2", "second chat")]


# ----- item 8: rename also names the thread -----


def test_rename_sends_the_thread_name_in_the_background(monkeypatch):
    monkeypatch.setattr(app, "_load_config", dict)
    monkeypatch.setattr(app, "_save_config", lambda _cfg: True)
    asked = []
    tab = panel(
        _session_id="s1",
        _on_title=lambda *_args: None,
        _codex_ask=lambda method, params, done: asked.append((method, params)),
    )
    tab.prompt.SetValue("/rename New name")
    tab._codex_command = MethodType(app.SessionPanel._codex_command, tab)
    assert tab._codex_command("/rename New name") is True
    assert asked == [("thread/name/set", {"name": "New name"})]
    assert tab.announced == ["Renamed to New name"]


# ----- item 9: small commands -----


def test_pwd_and_cwd_say_the_folder():
    tab = panel()
    assert codex_commands.dispatch(tab, "/pwd", "") is True
    assert codex_commands.dispatch(tab, "/cwd", "") is True
    assert tab.announced == ["Current folder: /work", "Current folder: /work"]


def test_app_without_a_conversation_is_spoken():
    tab = panel(_session_id=None)
    assert codex_commands.dispatch(tab, "/app", "") is True
    assert tab.announced[-1].startswith("Error:")


def test_warnings_with_none_kept_is_spoken():
    tab = panel()
    assert codex_commands.dispatch(tab, "/warnings", "") is True
    assert tab.announced == ["No Codex warnings or notices in this tab yet"]


@pytest.mark.skipif(sys.platform == "win32", reason="the refusal is for other platforms")
def test_sandbox_setup_is_windows_only():
    tab = panel()
    assert codex_commands.dispatch(tab, "/setup-default-sandbox", "") is True
    assert tab.announced[-1].startswith("Error:")


def test_a_bare_only_command_with_an_argument_is_a_usage_error():
    tab = panel()
    assert codex_commands.dispatch(tab, "/pwd", "please") is True
    assert tab.announced == ["Usage: /pwd takes no arguments"]


def test_unknown_commands_are_not_handled():
    tab = panel()
    assert codex_commands.dispatch(tab, "/goals", "are good") is False


# ----- item 10: feedback -----


def test_feedback_thread_id_reads_the_answer():
    assert codex_commands.feedback_thread_id({"threadId": "t9"}, "t1") == "t9"
    assert codex_commands.feedback_thread_id({}, "t1") == "t1"
    assert codex_commands.feedback_thread_id(None) == ""


def test_feedback_dialog_starts_with_logs_off(frame):
    dialog = codex_commands.FeedbackDialog(frame)
    try:
        assert dialog.logs_check.GetValue() is False
        assert dialog.category_choice.GetSelection() == 0
    finally:
        dialog.Destroy()


# ----- item 12: Prompt History -----


def test_prompt_history_is_newest_first_from_turns_then_rows():
    tab = SimpleNamespace(
        _turns=[SimpleNamespace(prompt="one"), SimpleNamespace(prompt="two")],
        _rows=[],
    )
    assert codex_commands.prompt_history(tab) == ["two", "one"]
    tab = SimpleNamespace(
        _turns=[],
        _rows=[
            SimpleNamespace(kind="you", payload="first"),
            SimpleNamespace(kind="header", payload="x"),
            SimpleNamespace(kind="you", payload="second"),
        ],
    )
    assert codex_commands.prompt_history(tab) == ["second", "first"]


def test_prompt_history_dialog_filters_and_enter_chooses(frame):
    dialog = codex_commands.PromptHistoryDialog(frame, ["fix the bug", "write docs"])
    try:
        dialog.filter.ChangeValue("docs")
        dialog._refresh()
        assert dialog.shown == ["write docs"]
        dialog.list_box.SetSelection(0)
        dialog._use()
        assert dialog.chosen == "write docs"
    finally:
        dialog.Destroy()


# ----- item 13: search and usage -----


def test_search_says_the_current_mode(monkeypatch):
    fake_ask(monkeypatch, {"config/read": {"config": {"web_search": "disabled"}}})
    tab = panel()
    assert codex_commands.dispatch(tab, "/search", "") is True
    assert tab.announced == ["Web search: off"]


def test_search_writes_the_mode(monkeypatch):
    calls = fake_ask(monkeypatch, {})
    tab = panel()
    assert codex_commands.dispatch(tab, "/search", "live") is True
    assert calls == [
        (
            "config/value/write",
            {"keyPath": "web_search", "value": "live", "mergeStrategy": "upsert"},
        )
    ]
    assert tab.announced == ["Web search set to live"]


def test_search_rejects_other_modes():
    tab = panel()
    assert codex_commands.dispatch(tab, "/search", "fast") is True
    assert tab.announced[-1].startswith("Error:")


def _usage_payload():
    import datetime

    def day(offset):
        return (datetime.date.today() - datetime.timedelta(days=offset)).isoformat()

    return {
        "summary": {"lifetimeTokens": 1000, "peakDailyTokens": 400, "currentStreakDays": 2},
        "dailyUsageBuckets": [
            {"startDate": day(0), "tokens": 100},
            {"startDate": day(1), "tokens": 50},
            {"startDate": day(8), "tokens": 400},
        ],
    }


def test_usage_daily_weekly_and_cumulative_lines():
    payload = _usage_payload()
    daily = codex_commands.usage_lines(payload, "daily")
    assert len(daily) == 3 and daily[0].endswith(": 100 tokens")
    weekly = codex_commands.usage_lines(payload, "weekly")
    assert weekly and all(line.startswith("Week of ") for line in weekly)
    cumulative = codex_commands.usage_lines(payload, "cumulative")
    assert cumulative[0] == "Tokens, lifetime: 1,000"
    assert "Tokens in all: 550" in cumulative


def test_show_usage_announces_the_period_lines(monkeypatch):
    fake_ask(monkeypatch, {"account/usage/read": _usage_payload()})
    tab = panel()
    codex_commands.show_usage(tab, "cumulative")
    assert "Tokens, lifetime: 1,000" in tab.announced[0]


# ----- the picker -----


def test_the_picker_lists_the_new_codex_commands():
    commands = dict(app._static_slash_commands_for_backend(app.BACKEND_CODEX))
    for name in (
        "/warnings",
        "/debug-config",
        "/experimental",
        "/memories",
        "/skills",
        "/archive",
        "/unarchive",
        "/delete",
        "/pwd",
        "/mention",
        "/app",
        "/logout",
        "/feedback",
        "/setup-default-sandbox",
        "/search [cached|live|off]",
        "/usage daily",
        "/usage weekly",
        "/usage cumulative",
    ):
        assert name in commands, name
