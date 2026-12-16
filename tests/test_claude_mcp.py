"""Claude's live MCP reports drive the same accessible browser as Codex."""

from unittest.mock import Mock

import pytest

import claude_mcp as mcp


def test_live_report_exposes_tools_without_copying_server_credentials():
    report = {
        "mcpServers": [
            None,
            {},
            {"name": "Notes", "status": "needs-auth"},
            {
                "name": "Docs",
                "status": "connected",
                "scope": "project",
                "config": {"env": {"TOKEN": "secret"}},
                "tools": [{"name": "lookup", "description": "Look up\n a topic"}],
            },
        ]
    }
    docs, notes = mcp._servers(report)
    assert docs.label == "Docs, connected"
    assert docs.details == "Scope: project\nlookup: Look up a topic"
    assert "secret" not in repr(docs)
    assert "sign-in required" in notes.label
    disabled = mcp._servers({"mcpServers": [{"name": "Docs", "status": "disabled"}]})[0]
    assert disabled.data == docs.data


def test_sdk_servers_are_managed_by_the_app():
    for fields in ({"transport": "sdk"}, {"source": "sdk"}, {"config": {"type": "sdk"}}):
        row = mcp._servers({"mcpServers": [{"name": "blindpilot", **fields}]})[0]
        assert mcp._switch(False).refuse(row)


def test_browser_uses_the_live_session_and_reports_refusals(monkeypatch):
    frame, session = Mock(), Mock()
    session.send_control.return_value = {
        "subtype": "success",
        "response": {"mcpServers": [{"name": "Docs", "status": "connected"}]},
    }
    held = Mock(side_effect=[None, session])
    monkeypatch.setattr(mcp.claude_session, "held_session", held)
    browser = Mock()
    monkeypatch.setattr(mcp.codex_browsers, "show_browser", browser)
    mcp.show(frame)
    held.assert_not_called()
    _, _, _, load, _, _, (on, off, reconnect, refresh), run = browser.call_args.args
    assert "Send a message" in load()[1]
    (docs,), error = load()
    assert not error
    session.send_control.assert_called_once_with("mcp_status", timeout=30)
    for action, enabled in ((off, False), (on, True)):
        assert not action.refuse(docs)
        assert "Docs" in action.confirm(docs)
        assert run(lambda active, action=action: action.run(active, docs))[1] == ""
        session.send_control.assert_called_with(
            "mcp_toggle", timeout=30, serverName="Docs", enabled=enabled
        )
    session.send_control.return_value = {"subtype": "error", "error": "Unavailable"}
    assert run(lambda active: reconnect.run(active, docs)) == (None, "Unavailable")
    session.send_control.assert_called_with("mcp_reconnect", timeout=30, serverName="Docs")
    assert not refresh.needs_row
    session.send_control.return_value = None
    assert "did not respond" in load()[1]


def test_bad_report_does_not_claim_the_list_is_empty():
    with pytest.raises(ValueError, match="server list"):
        mcp._servers({})
