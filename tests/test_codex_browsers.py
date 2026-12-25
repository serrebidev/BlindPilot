"""The lists behind /mcp, /plugins, /apps, /hooks, /import and Mention a File."""

from __future__ import annotations

import subprocess

import pytest

import agent_backends
import codex_browsers as cb


def test_mcp_servers_show_sign_in_tools_and_what_is_off():
    statuses = [
        {"name": "docs", "authStatus": "oAuth", "tools": {"find": {"description": "Find"}}},
        {"name": "broken", "authStatus": "notLoggedIn", "toolsError": "no reply", "tools": {}},
    ]
    config = {"mcp_servers": {"docs": {}, "spare": {"enabled": False}}}
    rows = cb.mcp_rows(statuses, config)
    assert [row.label for row in rows] == [
        "broken, on, not signed in, 0 tools, not working",
        "docs, on, signed in, 1 tool",
        "spare, off",
    ]
    assert rows[1].details == "find: Find"
    switch_off = cb.MCP_ACTIONS[-1]
    assert switch_off.refuse(rows[0]) and not switch_off.refuse(rows[1])


def test_installed_plugins_come_first_and_state_is_spoken():
    def plugin(name, installed=False, **more):
        return {"id": f"{name}@m", "name": name, "installed": installed, **more}

    near = [plugin("alpha"), plugin("zed", True, enabled=False)]
    far = [plugin(name, remotePluginId=f"r_{name}") for name in ("beta", "unfeatured")]
    rows = cb.plugin_rows(
        {
            "marketplaces": [
                {"name": "local", "path": "market.json", "plugins": near},
                {"name": "openai", "path": None, "plugins": far},
            ],
            "featuredPluginIds": ["beta@m"],
        }
    )
    assert [row.label for row in rows] == [
        "zed, installed, off",
        "alpha, not installed",
        "beta, not installed",
    ]
    install, remove = cb.PLUGIN_ACTIONS[:2]
    assert install.refuse(rows[0]) and not install.refuse(rows[1])
    asked = []
    for row in rows[1:]:
        install.run(lambda *call: asked.append(call[:2]), row)
        remove.run(lambda *call: asked.append(call[:2]), row)
    assert asked == [
        ("plugin/install", {"marketplacePath": "market.json", "pluginName": "alpha"}),
        ("plugin/uninstall", {"pluginId": "alpha@m"}),
        ("plugin/install", {"remoteMarketplaceName": "openai", "pluginName": "r_beta"}),
        ("plugin/uninstall", {"pluginId": "r_beta"}),
    ]


def test_an_app_shows_the_name_to_type_for_it():
    [row] = cb.app_rows(
        [{"id": "x", "enabled": True, "callable": True, "runtimeName": "Apple Music"}],
        [{"id": "x", "name": "Apple Music", "description": "Find music"}],
    )
    assert row.label == "Apple Music, on: Find music"
    assert "$apple-music" in row.details


def test_a_mentioned_app_travels_as_a_mention(monkeypatch):
    monkeypatch.setitem(agent_backends.codex_mentions, "apple-music", "app://x")
    assert agent_backends.codex_mentioned_skills("play $apple-music", "") == (
        ("apple-music", "app://x"),
    )


def test_hooks_say_what_runs_and_whether_it_is_trusted():
    hook = {
        "key": "k",
        "eventName": "preToolUse",
        "command": "run.exe",
        "enabled": True,
        "trustStatus": "untrusted",
        "currentHash": "sha256:1",
    }
    rows = cb.hook_rows({"data": [{"hooks": [hook], "errors": [{"message": "bad file"}]}]})
    assert rows[0].label == "pre tool use: run.exe, on, not trusted, so it does not run"
    assert "run.exe" in cb.HOOK_ACTIONS[0].confirm(rows[0])
    assert cb.HOOK_ACTIONS[0].refuse(rows[1])


def test_trusting_a_hook_writes_only_its_hash():
    sent = []

    def ask(method, params, timeout=15):
        sent.append((method, params))
        return {}

    row = cb.Row("", "", {"key": "a.b:c", "hash": "sha256:1", "what": "x", "managed": False})
    cb.HOOK_ACTIONS[0].run(ask, row)
    [(method, params)] = sent
    assert method == "config/batchWrite"
    assert params["edits"] == [
        {
            "keyPath": "hooks.state",
            "value": {"a.b:c": {"trusted_hash": "sha256:1"}},
            "mergeStrategy": "upsert",
        }
    ]


def test_import_lists_what_was_found():
    item = {
        "itemType": "SESSIONS",
        "description": "Chats",
        "details": {"sessions": [{"title": "One"}, {"path": "two.jsonl"}]},
    }
    [row] = cb.import_rows({"items": [item]}, "Claude Code")
    assert row.label == "Claude Code: Recent chats, 2"
    assert row.details == "Chats\nOne\ntwo.jsonl"


def test_the_filter_wants_every_word():
    rows = [cb.Row("Alpha one", "", {}), cb.Row("Beta", "one more", {})]
    assert cb.filtered(rows, "ONE beta") == [rows[1]]
    assert cb.filtered(rows, "") == rows


@pytest.mark.parametrize("git", [True, False])
def test_files_to_mention_leave_out_what_is_ignored(tmp_path, git, monkeypatch):
    (tmp_path / "keep me.txt").write_text("x")
    (tmp_path / ".hidden").mkdir()
    (tmp_path / ".hidden" / "x").write_text("x")
    if git:
        subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
        (tmp_path / ".gitignore").write_text(".hidden\n.gitignore\n")
    else:
        monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    assert cb.folder_files(str(tmp_path)) == ["keep me.txt"]


def test_several_requests_reach_one_server_and_a_refusal_is_reported(monkeypatch):
    import backend_pool

    stopped, asked = [], []
    server = type("Server", (), {"stop": lambda _self: stopped.append(True)})()
    monkeypatch.setattr(backend_pool.pool(), "take", lambda _key: None)
    monkeypatch.setattr(agent_backends, "_start_codex_server", lambda **_k: server)
    monkeypatch.setattr(agent_backends, "_codex_usage_handshake", lambda _server: True)

    def answer(_server, _timeout, method, params):
        asked.append((method, params.get("cursor")))
        if method == "bad":
            return None, "refused"
        more = {"nextCursor": "2"} if not params.get("cursor") else {}
        return {"data": [{"id": len(asked)}], **more}, ""

    monkeypatch.setattr(agent_backends, "_codex_server_answer", answer)
    rows = agent_backends.codex_calls(lambda ask: ask.pages("list", {}), None)
    assert rows == ([{"id": 1}, {"id": 2}], "")
    assert asked == [("list", None), ("list", "2")]
    assert agent_backends.codex_calls(lambda ask: ask("bad", {}), None) == (None, "refused")
    assert len(stopped) == 2
