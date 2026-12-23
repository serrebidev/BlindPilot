"""Connected-tools and open-sessions browsers read only known locations."""

from __future__ import annotations

import json
from pathlib import Path

from connected_dialogs import (
    _parse_codex_mcp_servers,
    _parse_copilot_mcp,
    _parse_mcp_servers,
    empty_tools_lines,
    list_connected_tools,
    open_session_rows,
    restored_selection,
)


def test_mcp_json_servers_parse(tmp_path):
    path = tmp_path / ".mcp.json"
    path.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "memory": {"command": "npx", "args": ["-y", "server-memory"]},
                    "remote": {"url": "https://example.test/mcp", "type": "http"},
                    "broken": "not-a-server",
                }
            }
        ),
        encoding="utf-8",
    )
    found = _parse_mcp_servers(path, "test")
    by_name = {server.name: server for server in found}
    assert by_name["memory"].transport == "npx"
    assert by_name["remote"].transport == "Remote (URL)"
    assert "broken" not in by_name


def test_mcp_json_malformed_is_unavailable_not_fatal(tmp_path):
    path = tmp_path / ".mcp.json"
    path.write_text("{oops", encoding="utf-8")
    found = _parse_mcp_servers(path, "test")
    assert len(found) == 1
    assert found[0].available is False
    assert "not valid JSON" in found[0].note


def test_copilot_config_list_shape(tmp_path):
    path = tmp_path / "mcp-config.json"
    path.write_text(json.dumps([{"name": "search", "command": "search-server"}]), encoding="utf-8")
    found = _parse_copilot_mcp(path, "test")
    assert found[0].name == "search" and found[0].transport == "search-server"


def test_list_connected_tools_uses_known_locations(tmp_path, monkeypatch):
    monkeypatch.setattr("connected_dialogs.Path.home", lambda: tmp_path)
    project = tmp_path / "proj"
    project.mkdir()
    (project / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"proj": {"command": "p"}}}), encoding="utf-8"
    )
    servers, notes = list_connected_tools(str(project))
    assert any(server.name == "proj" for server in servers)


def test_open_session_rows_flag_running():
    class Page:
        tab_title = "Project"
        _session_id = "abc"

        def _run_in_progress(self):
            return True

    class Notebook:
        def GetPageCount(self):
            return 1

        def GetPage(self, index):
            return Page()

    class Frame:
        notebook = Notebook()

    rows = open_session_rows(Frame())
    assert rows == [("Project", "abc", True)]


def test_codex_toml_servers_parse_without_showing_secrets(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        "[mcp_servers.memory]\n"
        'command = "npx"\n'
        'args = ["-y", "server-memory"]\n'
        "\n"
        "[mcp_servers.memory.env]\n"
        'API_KEY = "secret-env-value"\n'
        "\n"
        "[mcp_servers.remote]\n"
        'url = "https://example.test/mcp"\n'
        "\n"
        "[mcp_servers.remote.http_headers]\n"
        'Authorization = "secret-header-value"\n'
        "\n"
        "[mcp_servers.off]\n"
        'command = "off-server"\n'
        "enabled = false\n",
        encoding="utf-8",
    )
    found = _parse_codex_mcp_servers(path, "test")
    by_name = {server.name: server for server in found}
    assert by_name["memory"].transport == "npx"
    assert by_name["memory"].available is True
    assert by_name["remote"].transport == "Remote (URL)"
    assert by_name["off"].available is False
    assert by_name["off"].note == "Turned off"
    shown = " ".join(
        f"{server.name} {server.source} {server.transport} {server.note}" for server in found
    )
    assert "secret-env-value" not in shown
    assert "secret-header-value" not in shown


def test_codex_toml_malformed_is_unavailable_not_fatal(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("[mcp_servers\n", encoding="utf-8")
    found = _parse_codex_mcp_servers(path, "test")
    assert len(found) == 1
    assert found[0].available is False
    assert "not valid TOML" in found[0].note


def test_empty_tools_lines_say_where_tools_come_from():
    lines = empty_tools_lines()
    text = " ".join(lines)
    assert "No connected tools are set up yet" in text
    assert ".mcp.json" in text and "/mcp" in text
    assert "config.toml" in text and "[mcp_servers]" in text
    assert "mcp-config.json" in text
    assert "Refresh" in text


def test_restored_selection_follows_the_same_server():
    keys = ["a\0one", "b\0two", "c\0three"]
    # b moved from index 1 to index 2 after a refresh added a server above it.
    moved = ["z\0new", "a\0one", "b\0two", "c\0three"]
    assert restored_selection(moved, "b\0two", 1) == 2
    # A vanished row keeps the place; an empty list selects nothing.
    assert restored_selection(moved, "gone\0x", 9) == 3
    assert restored_selection([], "b\0two", 1) == -1
    assert restored_selection(keys, "", -1) == 0


def test_list_connected_tools_reads_codex_global_and_project_configs(tmp_path, monkeypatch):
    monkeypatch.setattr("connected_dialogs.Path.home", lambda: tmp_path)
    codex_home = tmp_path / "codex-home"
    codex_home.mkdir()
    (codex_home / "config.toml").write_text(
        '[mcp_servers.global]\ncommand = "global-server"\n', encoding="utf-8"
    )
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    project = tmp_path / "proj"
    (project / ".codex").mkdir(parents=True)
    (project / ".codex" / "config.toml").write_text(
        '[mcp_servers.local]\ncommand = "local-server"\nenabled = false\n', encoding="utf-8"
    )
    servers, _notes = list_connected_tools(str(project))
    by_name = {server.name: server for server in servers}
    assert by_name["global"].transport == "global-server"
    assert "Codex:" in by_name["global"].source
    # A turned-off server is still listed, saying so, not silently dropped.
    assert by_name["local"].available is False
    assert by_name["local"].note == "Turned off"
    assert "Codex, this folder" in by_name["local"].source


def test_open_sessions_dialog_opens_lists_and_closes(wx_app, monkeypatch):
    """It built its sizer from wx.TYPE and failed before it ever showed."""
    import wx

    from connected_dialogs import show_open_sessions_dialog

    window = wx.Frame(None)

    class Frame:
        # The real kind of book: a fake once offered a GetPages it does not have.
        notebook = wx.Simplebook(window)

    seen: list[list[str]] = []

    def show(dialog) -> int:
        seen.append([dialog.list.GetString(i) for i in range(dialog.list.GetCount())])
        assert dialog.FindWindow(wx.ID_CANCEL) is not None
        return wx.ID_CANCEL

    monkeypatch.setattr(wx.Dialog, "ShowModal", show)
    try:
        show_open_sessions_dialog(None, Frame(), lambda _text: None)
    finally:
        window.Destroy()
    assert seen == [["No sessions are open."]]


def test_open_config_folder_opens_the_chosen_servers_folder(wx_app, tmp_path, monkeypatch):
    import blindpilot_app
    import connected_dialogs

    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    project = tmp_path / "project"
    for path, text in (
        (project / ".mcp.json", '{"mcpServers": {"one": {"command": "x"}}}'),
        (tmp_path / "codex" / "config.toml", "broken = ["),
    ):
        path.parent.mkdir(parents=True)
        path.write_text(text, encoding="utf-8")
    opened = []
    monkeypatch.setattr(blindpilot_app, "_open_path", lambda path: not opened.append(path))

    def show(dialog):
        for row in range(dialog.list.GetCount()):
            dialog.list.SetSelection(row)
            dialog._reveal(None)
        return 0

    monkeypatch.setattr("wx.Dialog.ShowModal", show)
    connected_dialogs.show_connected_tools_dialog(None, str(project), lambda _text: None)
    assert opened == [project, tmp_path / "codex"]
