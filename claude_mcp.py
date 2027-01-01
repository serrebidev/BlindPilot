"""Manage MCP servers through the Claude Code process attached to a tab."""

from __future__ import annotations

import claude_session
import codex_browsers
from codex_browsers import Action, Row
from localization import tr


def _servers(report: dict) -> list[Row]:
    servers = report.get("mcpServers")
    if not isinstance(servers, list):
        raise ValueError(tr("Claude Code did not return a server list."))
    rows = []
    for server in servers:
        if not isinstance(server, dict):
            continue
        name = server.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        config = server.get("config")
        builtin = (
            server.get("transport") == "sdk"
            or server.get("source") == "sdk"
            or (isinstance(config, dict) and config.get("type") == "sdk")
        )
        state = str(server.get("status") or "unknown")
        status = {
            "connected": tr("connected"),
            "pending": tr("connecting"),
            "needs-auth": tr("sign-in required"),
            "failed": tr("failed"),
            "disabled": tr("disabled"),
            "unknown": tr("unknown"),
        }.get(state, state)
        label = f"{name}, {status}"
        details = []
        if builtin:
            details.append(tr("BlindPilot manages this server."))
        elif server.get("scope"):
            details.append(tr("Scope: {scope}", scope=server["scope"]))
        if state == "needs-auth":
            details.append(tr("Sign in through Claude Code or claude.ai, then reconnect."))
        if server.get("error"):
            details.append(tr("Error: {error}", error=server["error"]))
        tools = server.get("tools")
        if isinstance(tools, list):
            for tool in tools:
                if isinstance(tool, dict) and tool.get("name"):
                    about = " ".join(str(tool.get("description") or "").split())
                    details.append(f"{tool['name']}: {about}" if about else str(tool["name"]))
        # The browser uses data as the selection key. Keep it stable across status changes.
        rows.append(Row(label, "\n".join(details) or label, {"name": name, "builtin": builtin}))
    return sorted(rows, key=lambda row: row.label.casefold())


def _request(session, subtype: str, **fields) -> dict:
    reply = session.send_control(subtype, timeout=30, **fields)
    if not reply:
        raise RuntimeError(tr("Claude Code did not respond. Check the session and refresh."))
    if reply.get("subtype") != "success":
        raise RuntimeError(reply.get("error") or tr("Claude Code declined the request."))
    result = reply.get("response")
    return result if isinstance(result, dict) else {}


def _refuse(row: Row) -> str:
    return tr("BlindPilot manages this server.") if row.data["builtin"] else ""


def _switch(enabled: bool) -> Action:
    def change(session, row: Row) -> str:
        name = row.data["name"]
        _request(session, "mcp_toggle", serverName=name, enabled=enabled)
        return (
            tr("{name} turned on.", name=name) if enabled else tr("{name} turned off.", name=name)
        )

    def confirm(row: Row) -> str:
        name = row.data["name"]
        if enabled:
            return tr("Turn {name} on for this project?", name=name)
        return tr("Turn {name} off for this project?", name=name)

    return Action(
        "Turn O&n" if enabled else "Turn O&ff",
        change,
        confirm=confirm,
        refuse=_refuse,
    )


def _reconnect(session, row: Row) -> str:
    name = row.data["name"]
    _request(session, "mcp_reconnect", serverName=name)
    return tr("Asked Claude Code to reconnect {name}.", name=name)


def show(frame) -> None:
    import blindpilot_app

    page = frame._claude_page(tr("Claude MCP Servers"))
    if page is None:
        return
    session = None

    def run(work):
        nonlocal session
        try:
            # Looking up a held process can reap a dead one. Do it on the worker too.
            if session is None:
                session = claude_session.held_session(page)
            if session is None:
                return None, tr("Send a message to start Claude Code, then reopen this list.")
            return work(session), ""
        except (RuntimeError, ValueError, OSError) as exc:
            return None, str(exc)

    codex_browsers.show_browser(
        page,
        "Claude MCP Servers",
        "&Servers:",
        lambda: run(lambda active: _servers(_request(active, "mcp_status"))),
        blindpilot_app.announce,
        blindpilot_app._call_after_alive,
        (
            _switch(True),
            _switch(False),
            Action("&Reconnect", _reconnect, refuse=_refuse),
            Action("Refres&h", lambda *_: "", needs_row=False),
        ),
        run,
        empty="Claude Code has no MCP servers.",
    )
