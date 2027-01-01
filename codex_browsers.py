"""Browse what Codex has: MCP servers, plugins, apps, hooks, imports and files.

One dialog, a filterable list with details and buttons, shows them all. Every
request to Codex runs on a worker; the rows are built by plain functions.
"""

from __future__ import annotations


from localization import tr
import os
import re
import subprocess
import threading
import time
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional, Sequence
from urllib.parse import urlsplit

import agent_backends as ab
import process_utils

PAD = 8
# A list longer than this is a list nobody can arrow through; the filter finds the rest.
SHOWN_LIMIT = 300
SIGN_IN_SECONDS = 300
IMPORT_SECONDS = 180

Work = Callable[[ab.CodexAsk], object]


@dataclass(frozen=True)
class Row:
    label: str
    details: str
    data: dict


@dataclass(frozen=True)
class Action:
    """One button: what it does to the chosen row, and what it says after."""

    label: str
    run: Callable[[ab.CodexAsk, Row], str]
    # The question to ask first, or "" to go straight ahead.
    confirm: Callable[[Row], str] = lambda _row: ""
    # Why this row cannot take the action, or "".
    refuse: Callable[[Row], str] = lambda _row: ""
    # Said while it runs.
    working: str = "Working"
    # A question whose typed answer is added to the row's data as "typed".
    asks: str = ""
    needs_row: bool = True


def _dict(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _rows(value: object) -> list[dict]:
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def filtered(rows: Sequence[Row], text: str) -> list[Row]:
    """The rows holding every word typed, in their label or details."""
    words = text.lower().split()
    return [
        row for row in rows if all(word in f"{row.label}\n{row.details}".lower() for word in words)
    ]


def _codex_cli(*arguments: str, timeout: int = 180, cwd: Optional[str] = None) -> str:
    """Run one of Codex's own management commands; raise with what it said."""
    binary = ab.find_backend_cli(ab.BACKEND_CODEX)
    if not binary:
        raise ab.CodexRefused(tr("Codex is not installed"))
    try:
        done = subprocess.run(
            [ab._codex_app_server_binary(binary), *arguments],
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=ab.subprocess_env(binary),
            **process_utils.no_window_kwargs(),
        )
    except subprocess.TimeoutExpired:
        raise ab.CodexRefused(tr("Codex took too long")) from None
    if done.returncode:
        said = (done.stderr.strip() or done.stdout.strip()).splitlines()
        raise ab.CodexRefused(said[-1] if said else tr("Codex refused"))
    return done.stdout


def _upsert(ask: ab.CodexAsk, key: str, value: dict) -> None:
    """Add to one table of Codex's config, leaving the rest of it alone."""
    ask(
        "config/batchWrite",
        {
            "edits": [{"keyPath": key, "value": value, "mergeStrategy": "upsert"}],
            "reloadUserConfig": True,
        },
    )


# ----- MCP servers -----

_MCP_SIGN_IN = {
    # Keys of the catalog: mcp_rows translates them.
    "notLoggedIn": "not signed in",
    "oAuth": "signed in",
    "bearerToken": "uses a token",
}


def mcp_rows(statuses: Sequence[dict], config: dict) -> list[Row]:
    """Every MCP server with its sign-in, tools and whether it is on."""
    set_up = _dict(config.get("mcp_servers"))
    by_name = {str(row.get("name") or ""): row for row in statuses}
    rows = []
    for name in sorted({*by_name, *map(str, set_up)} - {""}, key=str.lower):
        status, spec = by_name.get(name, {}), _dict(set_up.get(name))
        enabled = spec.get("enabled") is not False and (name in by_name or bool(spec))
        tools = _dict(status.get("tools"))
        sign_in = tr(_MCP_SIGN_IN.get(str(status.get("authStatus") or ""), ""))
        error = str(status.get("toolsError") or "")
        parts = [name, tr("on") if enabled else tr("off")]
        if sign_in:
            parts.append(sign_in)
        if enabled:
            count = len(tools)
            parts.append(tr("1 tool") if count == 1 else tr("{count} tools", count=count))
        if error:
            parts.append(tr("not working"))
        if status.get("pluginId"):
            parts.append(tr("from plugin {plugin}", plugin=status["pluginId"]))
        details = [tr("Error: {error}", error=error)] if error else []
        for tool, about in sorted(tools.items()):
            said = " ".join(str(_dict(about).get("description") or "").split())
            details.append(f"{tool}: {said}" if said else str(tool))
        rows.append(
            Row(
                ", ".join(parts),
                "\n".join(details) or tr("No tools listed."),
                {
                    "name": name,
                    "configured": name in set_up,
                    "plugin": status.get("pluginId"),
                    "sign_in": status.get("authStatus"),
                },
            )
        )
    return rows


def load_mcp(cwd: str) -> Work:
    def work(ask: ab.CodexAsk) -> list[Row]:
        statuses = ask.pages("mcpServerStatus/list", {"detail": "toolsAndAuthOnly"}, 90)
        config = _dict(ask("config/read", {"cwd": cwd or None}).get("config"))
        return mcp_rows(statuses, config)

    return work


def _may_open(name: str, url: str) -> bool:
    """Say where a sign-in page is, and ask before the browser opens it."""
    import wx

    answers: list[bool] = []
    answered = threading.Event()

    def show() -> None:
        try:
            answers.append(
                wx.MessageBox(
                    tr(
                        "{name} signs in at {host}. Open this page in your browser?\n\n{url}",
                        name=name,
                        host=urlsplit(url).hostname or url,
                        url=url,
                    ),
                    tr("Sign In to {name}", name=name),
                    wx.YES_NO | wx.ICON_QUESTION,
                    wx.GetActiveWindow(),
                )
                == wx.YES
            )
        finally:
            answered.set()

    wx.CallAfter(show)
    answered.wait(SIGN_IN_SECONDS)
    return bool(answers and answers[0])


def _mcp_sign_in(ask: ab.CodexAsk, row: Row) -> str:
    """Open the server's sign-in page and wait for it, on the process listening for it."""
    name = row.data["name"]
    reply = ask("mcpServer/oauth/login", {"name": name, "timeoutSecs": SIGN_IN_SECONDS}, timeout=60)
    url = str(reply.get("authorizationUrl") or "")
    if not url.lower().startswith(("https://", "http://")):
        raise ab.CodexRefused(tr("Codex gave no sign-in address"))
    if not _may_open(name, url):
        return tr("Sign-in page not opened")
    webbrowser.open(url)
    deadline = time.monotonic() + SIGN_IN_SECONDS
    while time.monotonic() < deadline:
        time.sleep(3)
        asked = {"detail": "toolsAndAuthOnly", "serverName": name}
        for status in _rows(ask("mcpServerStatus/list", asked, 60).get("data")):
            if status.get("name") == name and status.get("authStatus") == "oAuth":
                ask("config/mcpServer/reload", {})
                return tr("Signed in to {name}", name=name)
    raise ab.CodexRefused(tr("The sign-in was not finished in time"))


def _mcp_sign_out(ask: ab.CodexAsk, row: Row) -> str:
    _codex_cli("mcp", "logout", row.data["name"])
    ask("config/mcpServer/reload", {})
    return tr("Signed out of {name}", name=row.data["name"])


def _mcp_switch(on: bool) -> Callable[[ab.CodexAsk, Row], str]:
    def run(ask: ab.CodexAsk, row: Row) -> str:
        name = row.data["name"]
        _upsert(ask, "mcp_servers", {name: {"enabled": on}})
        ask("config/mcpServer/reload", {})
        return tr("{name} turned on", name=name) if on else tr("{name} turned off", name=name)

    return run


def _not_in_config(row: Row) -> str:
    if row.data["configured"]:
        return ""
    if row.data.get("plugin"):
        return tr("This server belongs to a plugin. Turn the plugin on or off in Codex Plugins")
    return tr("Codex runs this server itself; it has no setting to change")


MCP_ACTIONS = (
    Action(
        "Sign &In",
        _mcp_sign_in,
        working="Opening the sign-in page in your browser. BlindPilot waits up to five minutes",
        refuse=lambda row: (
            tr("This server has no sign-in") if row.data["sign_in"] == "unsupported" else ""
        ),
    ),
    Action(
        "Sign &Out",
        _mcp_sign_out,
        confirm=lambda row: tr("Sign out of {name}?", name=row.data["name"]),
        refuse=lambda row: "" if row.data["sign_in"] == "oAuth" else tr("Not signed in here"),
    ),
    Action("Turn O&n", _mcp_switch(True), refuse=_not_in_config),
    Action("Turn O&ff", _mcp_switch(False), refuse=_not_in_config),
)


# ----- plugins -----


def plugin_rows(result: dict) -> list[Row]:
    """Installed plugins first, then what can be installed.

    OpenAI's own catalog holds thousands, too many for a list, so of those only
    the ones it features are offered.
    """
    featured = result.get("featuredPluginIds") or []
    rows: dict[str, Row] = {}
    for marketplace in _rows(result.get("marketplaces")):
        market, path = str(marketplace.get("name") or ""), marketplace.get("path")
        for plugin in _rows(marketplace.get("plugins")):
            plugin_id = str(plugin.get("id") or "")
            installed = bool(plugin.get("installed"))
            if not plugin_id or not (installed or path or plugin_id in featured):
                continue
            shown = _dict(plugin.get("interface"))
            name = str(shown.get("displayName") or plugin.get("name") or plugin_id)
            state = tr("not installed")
            if installed:
                state = tr("installed, on") if plugin.get("enabled") else tr("installed, off")
            details = [tr("From: {source}", source=market)]
            version = plugin.get("localVersion") or plugin.get("version")
            if version:
                details.append(tr("Version: {version}", version=version))
            if shown.get("shortDescription"):
                details.append(str(shown["shortDescription"]))
            remote = str(plugin.get("remotePluginId") or "")
            source = (
                {"marketplacePath": path, "pluginName": plugin.get("name")}
                if path
                else {"remoteMarketplaceName": market, "pluginName": remote}
            )
            rows[plugin_id] = Row(
                f"{name}, {state}",
                "\n".join(details),
                {
                    "id": plugin_id,
                    "name": name,
                    "marketplace": market,
                    "installed": installed,
                    "install": source,
                    "uninstall": plugin_id if path else remote or plugin_id,
                },
            )
    return sorted(rows.values(), key=lambda row: (not row.data["installed"], row.label.lower()))


def load_plugins(cwd: str) -> Work:
    # Not `codex plugin list`: with OpenAI's whole catalog it never finishes.
    return lambda ask: plugin_rows(ask("plugin/list", {"cwds": [cwd] if cwd else None}, 60))


def _plugin_install(ask: ab.CodexAsk, row: Row) -> str:
    ask("plugin/install", row.data["install"], 180)
    return tr(
        "{name} installed. Start a new conversation to use it. "
        "If it needs an account, sign in under Codex MCP Servers",
        name=row.data["name"],
    )


def _plugin_remove(ask: ab.CodexAsk, row: Row) -> str:
    ask("plugin/uninstall", {"pluginId": row.data["uninstall"]}, 60)
    return tr("{name} removed", name=row.data["name"])


def _plugin_switch(on: bool) -> Callable[[ab.CodexAsk, Row], str]:
    def run(ask: ab.CodexAsk, row: Row) -> str:
        _upsert(ask, "plugins", {row.data["id"]: {"enabled": on}})
        name = row.data["name"]
        if on:
            return tr("{name} turned on, for new conversations", name=name)
        return tr("{name} turned off, for new conversations", name=name)

    return run


def _marketplace_add(ask: ab.CodexAsk, row: Row) -> str:
    reply = ask("marketplace/add", {"source": row.data["typed"]}, timeout=180)
    name = reply.get("marketplaceName") or tr("The marketplace")
    return (
        tr("{name} was already there", name=name)
        if reply.get("alreadyAdded")
        else tr("{name} added", name=name)
    )


def _marketplace_update(ask: ab.CodexAsk, _row: Row) -> str:
    reply = ask("marketplace/upgrade", {}, timeout=300)
    errors = _rows(reply.get("errors"))
    if errors:
        raise ab.CodexRefused(
            "; ".join(str(row.get("message") or row.get("marketplaceName")) for row in errors)
        )
    return tr("Marketplaces updated")


def _marketplace_remove(ask: ab.CodexAsk, row: Row) -> str:
    ask("marketplace/remove", {"marketplaceName": row.data["marketplace"]}, timeout=60)
    return tr("Marketplace {marketplace} removed", marketplace=row.data["marketplace"])


def _needs_installed(row: Row) -> str:
    return "" if row.data["installed"] else tr("This plugin is not installed")


PLUGIN_ACTIONS = (
    Action(
        "&Install",
        _plugin_install,
        confirm=lambda row: tr(
            "Install {name} from {marketplace}?\n\n"
            "A plugin can add skills, tools and hooks, which are commands that run by themselves. "
            "Install only plugins you trust.",
            name=row.data["name"],
            marketplace=row.data["marketplace"],
        ),
        refuse=lambda row: tr("Already installed") if row.data["installed"] else "",
        working="Installing",
    ),
    Action(
        "&Remove",
        _plugin_remove,
        confirm=lambda row: tr("Remove {name}?", name=row.data["name"]),
        refuse=_needs_installed,
    ),
    Action("Turn O&n", _plugin_switch(True), refuse=_needs_installed),
    Action("Turn O&ff", _plugin_switch(False), refuse=_needs_installed),
    Action(
        "&Add Marketplace…",
        _marketplace_add,
        asks="Git address, owner/repository on GitHub, or folder of the marketplace:",
        needs_row=False,
        working="Adding the marketplace",
    ),
    Action(
        "&Update Marketplaces",
        _marketplace_update,
        needs_row=False,
        working="Updating the marketplaces",
    ),
    Action(
        "Remove &Marketplace",
        _marketplace_remove,
        confirm=lambda row: tr(
            "Remove the marketplace {marketplace}, with every plugin it offers?",
            marketplace=row.data["marketplace"],
        ),
    ),
)


# ----- apps -----


def app_slug(name: str) -> str:
    """The name Codex takes after a dollar sign for an app."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def app_rows(installed: Sequence[dict], metadata: Sequence[dict]) -> list[Row]:
    about = {str(row.get("id") or ""): row for row in metadata}
    rows = []
    for app in installed:
        app_id = str(app.get("id") or "")
        told = about.get(app_id, {})
        name = str(told.get("name") or app.get("runtimeName") or app_id)
        state = tr("on") if app.get("enabled") else tr("off")
        if app.get("enabled") and not app.get("callable"):
            state = tr("on, but not usable here")
        said = " ".join(str(told.get("description") or "").split())
        rows.append(
            Row(
                f"{name}, {state}" + (f": {said[:120]}" if said else ""),
                (said or tr("No description."))
                + "\n"
                + tr("Type {mention} in a message to use it.", mention=f"${app_slug(name)}"),
                {"id": app_id, "name": name},
            )
        )
    return sorted(rows, key=lambda row: row.label.lower())


def load_apps(_cwd: str) -> Work:
    def work(ask: ab.CodexAsk) -> list[Row]:
        installed = _rows(ask("app/installed", {}, 90).get("apps"))
        ids = [str(row.get("id")) for row in installed if row.get("id")]
        metadata: list[dict] = []
        for start in range(0, len(ids), 100):
            reply = ask("app/read", {"appIds": ids[start : start + 100]}, 90)
            metadata.extend(_rows(reply.get("apps")))
        return app_rows(installed, metadata)

    return work


def _app_switch(on: bool) -> Callable[[ab.CodexAsk, Row], str]:
    def run(ask: ab.CodexAsk, row: Row) -> str:
        _upsert(ask, "apps", {row.data["id"]: {"enabled": on}})
        name = row.data["name"]
        return tr("{name} turned on", name=name) if on else tr("{name} turned off", name=name)

    return run


APP_ACTIONS = (
    Action("Turn O&n", _app_switch(True)),
    Action("Turn O&ff", _app_switch(False)),
)


# ----- hooks -----

_HOOK_TRUST = {
    "managed": "managed by your organization",
    "untrusted": "not trusted, so it does not run",
    "modified": "changed since it was trusted, so it does not run",
    "trusted": "trusted",
}


def hook_rows(result: dict) -> list[Row]:
    rows = []
    for entry in _rows(result.get("data")):
        for hook in _rows(entry.get("hooks")):
            event = re.sub(r"(?<!^)(?=[A-Z])", " ", str(hook.get("eventName") or "")).lower()
            what = str(hook.get("command") or hook.get("prompt") or hook.get("handlerType") or "")
            trust = tr(_HOOK_TRUST.get(str(hook.get("trustStatus") or ""), ""))
            state = tr("on") if hook.get("enabled") else tr("off")
            rows.append(
                Row(
                    f"{event}: {' '.join(what.split())[:120]}, {state}, {trust}",
                    "\n".join(
                        [
                            tr("Runs: {command}", command=what),
                            tr("When: {event}", event=event),
                            tr("For: {what}", what=hook["matcher"])
                            if hook.get("matcher")
                            else tr("For: everything"),
                            tr("From: {source}", source=hook.get("pluginId") or hook.get("source")),
                            tr("File: {name}", name=hook.get("sourcePath")),
                            tr("Time limit: {seconds} seconds", seconds=hook.get("timeoutSec")),
                        ]
                    ),
                    {
                        "key": str(hook.get("key") or ""),
                        "hash": str(hook.get("currentHash") or ""),
                        "what": what,
                        "managed": bool(hook.get("isManaged")),
                    },
                )
            )
        for problem in _rows(entry.get("errors")):
            rows.append(
                Row(
                    tr("Error: {error}", error=problem.get("message")),
                    str(problem.get("path") or ""),
                    {},
                )
            )
    return rows


def load_hooks(cwd: str) -> Work:
    def work(ask: ab.CodexAsk) -> list[Row]:
        return hook_rows(ask("hooks/list", {"cwds": [cwd] if cwd else []}, 30))

    return work


def _hook_write(value: Callable[[Row], dict], said: str) -> Callable[[ab.CodexAsk, Row], str]:
    def run(ask: ab.CodexAsk, row: Row) -> str:
        _upsert(ask, "hooks.state", {row.data["key"]: value(row)})
        return tr(said)

    return run


def _hook_fixed(row: Row) -> str:
    if not row.data.get("key"):
        return tr("This line is an error, not a hook")
    return tr("Your organization manages this hook") if row.data["managed"] else ""


HOOK_ACTIONS = (
    Action(
        "T&rust",
        _hook_write(
            lambda row: {"trusted_hash": row.data["hash"]}, "Trusted, for new conversations"
        ),
        confirm=lambda row: tr(
            "Trust this hook? Codex will run it by itself, outside its sandbox:\n\n{what}",
            what=row.data["what"],
        ),
        refuse=_hook_fixed,
    ),
    Action(
        "Turn O&n",
        _hook_write(lambda _row: {"enabled": True}, "On, for new conversations"),
        refuse=_hook_fixed,
    ),
    Action(
        "Turn O&ff",
        _hook_write(lambda _row: {"enabled": False}, "Off, for new conversations"),
        refuse=_hook_fixed,
    ),
)


# ----- import -----

_IMPORT_NAMES = {
    "AGENTS_MD": "Instructions",
    "CONFIG": "Settings",
    "SKILLS": "Skills",
    "PLUGINS": "Plugins",
    "MCP_SERVER_CONFIG": "MCP servers",
    "SUBAGENTS": "Subagents",
    "HOOKS": "Hooks",
    "COMMANDS": "Slash commands",
    "MEMORY": "Memories",
    "SESSIONS": "Recent chats",
}


def import_rows(result: dict, source: str) -> list[Row]:
    rows = []
    for item in _rows(result.get("items")):
        kind = str(item.get("itemType") or "")
        details = _dict(item.get("details"))
        named = []
        for part in details.values():
            for entry in part if isinstance(part, list) else []:
                text = entry if isinstance(entry, str) else None
                row = _dict(entry)
                text = text or row.get("name") or row.get("title") or row.get("path")
                if not text and row.get("pluginNames"):
                    text = ", ".join(map(str, row["pluginNames"]))
                if text:
                    named.append(str(text))
        count = f", {len(named)}" if named else ""
        where = tr(" in {folder}", folder=item["cwd"]) if item.get("cwd") else ""
        rows.append(
            Row(
                f"{source}: {tr(_IMPORT_NAMES.get(kind, kind))}{count}{where}",
                "\n".join([str(item.get("description") or ""), *named]).strip(),
                {"item": item, "source": source},
            )
        )
    return rows


def load_import(cwd: str) -> Work:
    def work(ask: ab.CodexAsk) -> list[Row]:
        rows = []
        for source, label in (("claude-code", "Claude Code"), ("cursor", "Cursor")):
            params = {"includeHome": True, "cwds": [cwd] if cwd else [], "migrationSource": source}
            rows += import_rows(ask("externalAgentConfig/detect", params, 60), label)
        return rows

    return work


def _import_items(ask: ab.CodexAsk, items: list[dict], label: str) -> str:
    """Import, then wait for Codex to say what came of it.

    Chats and plugins finish in the background on the process that began them,
    which is stopped once this returns where no tab is holding one.
    """
    source = {"Claude Code": "claude-code", "Cursor": "cursor"}[label]
    reply = ask(
        "externalAgentConfig/import",
        {"migrationItems": items, "migrationSource": source},
        timeout=IMPORT_SECONDS,
    )
    import_id = reply.get("importId")
    deadline = time.monotonic() + IMPORT_SECONDS
    while time.monotonic() < deadline:
        told = ask("externalAgentConfig/import/readHistories", {}, 30)
        for past in _rows(told.get("data")):
            if past.get("importId") == import_id:
                worked, failed = _rows(past.get("successes")), _rows(past.get("failures"))
                count = len(worked)
                said = (
                    tr("Imported 1 item")
                    if count == 1
                    else tr("Imported {count} items", count=count)
                )
                if failed:
                    why = "; ".join(
                        str(row.get("message") or tr("no reason given")) for row in failed
                    )
                    said += tr(". {count} failed: {why}", count=len(failed), why=why)
                return said
        time.sleep(2)
    return tr("The import is still running in Codex")


def _import_one(ask: ab.CodexAsk, row: Row) -> str:
    return _import_items(ask, [row.data["item"]], row.data["source"])


IMPORT_ACTIONS = (
    Action(
        "&Import",
        _import_one,
        confirm=lambda row: tr(
            "Import this into Codex? The original is left as it is.\n\n{label}\n{details}",
            label=row.label,
            details=row.details,
        ),
        working="Importing",
    ),
)


# ----- files -----


def folder_files(cwd: str, limit: int = 20_000) -> list[str]:
    """Files in a project, without what Git ignores, as paths inside it."""
    try:
        done = subprocess.run(
            ["git", "-C", cwd, "ls-files", "-co", "--exclude-standard", "-z"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=20,
            **process_utils.no_window_kwargs(),
        )
        if done.returncode == 0:
            names = done.stdout.decode("utf-8", "replace").split("\0")
            return sorted(set(filter(None, names)), key=str.lower)[:limit]
    except (OSError, subprocess.TimeoutExpired):
        pass
    found: list[str] = []
    for root, folders, names in os.walk(cwd):
        folders[:] = [name for name in folders if not name.startswith(".")]
        for name in names:
            found.append(Path(root, name).relative_to(cwd).as_posix())
            if len(found) >= limit:
                return found
    return sorted(found, key=str.lower)


# ----- the dialog -----


def show_browser(
    panel: Any,
    title: str,
    list_label: str,
    load: Callable[[], tuple[object, str]],
    speak: Callable[[str], None],
    post: Callable[..., None],
    actions: Sequence[Action] = (),
    run: Optional[Callable[[Work], tuple[object, str]]] = None,
    use: tuple[str, Callable[[Row], None]] | None = None,
    empty: str = "Nothing to list.",
) -> None:
    """Open the browser. GUI thread; ``load`` and ``run`` are called on a worker.

    ``post`` hands a worker's result back to the GUI thread. ``use`` is the
    default button and Enter on a row: it closes the dialog.
    """
    import wx

    title, list_label, empty = tr(title), tr(list_label), tr(empty)

    class Browser(wx.Dialog):
        def __init__(self) -> None:
            super().__init__(panel, title=title, style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
            self.SetSize(self.FromDIP(wx.Size(760, 560)))
            self.rows: list[Row] = []
            self.shown: list[Row] = []
            self.chosen: Optional[Row] = None
            self.busy = False
            self.closed = False
            pad = self.FromDIP(PAD)
            outer = wx.BoxSizer(wx.VERTICAL)
            outer.Add(
                wx.StaticText(self, label=tr("Fil&ter:")), 0, wx.LEFT | wx.RIGHT | wx.TOP, pad
            )
            self.filter = wx.TextCtrl(self, name=tr("Filter"))
            outer.Add(self.filter, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
            outer.Add(wx.StaticText(self, label=list_label), 0, wx.LEFT | wx.RIGHT | wx.TOP, pad)
            self.list = wx.ListBox(self, name=list_label.replace("&", "").rstrip(":"))
            outer.Add(self.list, 2, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
            outer.Add(
                wx.StaticText(self, label=tr("Detai&ls:")), 0, wx.LEFT | wx.RIGHT | wx.TOP, pad
            )
            self.details = wx.TextCtrl(
                self, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2, name=tr("Details")
            )
            outer.Add(self.details, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
            self.status = wx.StaticText(self, label=tr("Loading…"))
            outer.Add(self.status, 0, wx.ALL, pad)
            buttons = wx.WrapSizer(wx.HORIZONTAL)
            if use is not None:
                chosen = wx.Button(self, label=tr(use[0]))
                chosen.Bind(wx.EVT_BUTTON, lambda _e: self._use())
                chosen.SetDefault()
                buttons.Add(chosen, 0, wx.RIGHT | wx.BOTTOM, pad)
            self.action_buttons = []
            for action in actions:
                button = wx.Button(self, label=tr(action.label))

                def on_button(_event: wx.CommandEvent, picked: Action = action) -> None:
                    self._act(picked)

                button.Bind(wx.EVT_BUTTON, on_button)
                self.action_buttons.append(button)
                buttons.Add(button, 0, wx.RIGHT | wx.BOTTOM, pad)
            buttons.Add(wx.Button(self, wx.ID_CANCEL, tr("Close")), 0, wx.BOTTOM, pad)
            outer.Add(buttons, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, pad)
            self.SetSizer(outer)
            self.filter.Bind(wx.EVT_TEXT, lambda _e: self._refresh())
            self.list.Bind(wx.EVT_LISTBOX, lambda _e: self._show_details())
            self.list.Bind(wx.EVT_LISTBOX_DCLICK, lambda _e: self._use())
            self.Bind(wx.EVT_CHAR_HOOK, self._on_key)
            self.CentreOnParent()
            self.list.SetFocus()
            self._load("")

        def _say(self, text: str) -> None:
            self.status.SetLabel(text)
            speak(text)

        def _load(self, after: str) -> None:
            self.busy = True
            if not after:
                self._say(tr("Loading"))

            def work() -> None:
                post(self._loaded, *load(), after)

            threading.Thread(target=work, daemon=True).start()

        def _loaded(self, rows: object, error: str, after: str) -> None:
            if self.closed or not self:
                return
            self.busy = False
            if error:
                said = tr("Error: {error}", error=error)
                self._say(f"{after}. {said}" if after else said)
                return
            self.rows = rows if isinstance(rows, list) else []
            count = len(self.rows)
            self._refresh()
            said = tr("1 item") if count == 1 else tr("{count} items", count=count)
            self._say(after or (said if count else empty))

        def _refresh(self) -> None:
            kept = self._row()
            found = filtered(self.rows, self.filter.GetValue())
            self.shown = found[:SHOWN_LIMIT]
            self.list.Set([row.label for row in self.shown])
            if self.shown:
                labels = [row.data for row in self.shown]
                index = labels.index(kept.data) if kept and kept.data in labels else 0
                self.list.SetSelection(index)
            more = len(found) - len(self.shown)
            self.status.SetLabel(
                tr(
                    "First {limit} of {count}. Type in Filter to narrow the list.",
                    limit=SHOWN_LIMIT,
                    count=len(found),
                )
                if more
                else tr("{count} listed", count=len(found))
            )
            self._show_details()

        def _row(self) -> Optional[Row]:
            index = self.list.GetSelection()
            return self.shown[index] if 0 <= index < len(self.shown) else None

        def _show_details(self) -> None:
            row = self._row()
            self.details.ChangeValue(row.details if row else "")

        def _on_key(self, event: wx.KeyEvent) -> None:
            enter = event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER)
            if enter and self.FindFocus() in (self.list, self.filter):
                self._use()
                return
            if event.GetKeyCode() == wx.WXK_DOWN and self.FindFocus() is self.filter:
                self.list.SetFocus()
                return
            event.Skip()

        def _use(self) -> None:
            row = self._row()
            if use is None or row is None or self.busy:
                return
            self.chosen = row
            self.EndModal(wx.ID_OK)

        def _act(self, action: Action) -> None:
            if self.busy or run is None:
                speak(tr("Wait for the last step to finish"))
                return
            row = self._row()
            if row is None and action.needs_row:
                speak(tr("Choose one in the list first"))
                return
            target = row if row is not None else Row("", "", {})
            why = action.refuse(target) if action.needs_row else ""
            if why:
                self._say(why)
                return
            if action.asks:
                with wx.TextEntryDialog(self, tr(action.asks), title) as dialog:
                    typed = dialog.GetValue().strip() if dialog.ShowModal() == wx.ID_OK else ""
                if not typed:
                    return
                target = Row(target.label, target.details, {**target.data, "typed": typed})
            question = action.confirm(target)
            if question and (
                wx.MessageBox(question, title, wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self)
                != wx.YES
            ):
                return
            self.busy = True
            self._say(tr(action.working))

            def work() -> None:
                post(self._acted, *run(lambda ask: action.run(ask, target)))

            threading.Thread(target=work, daemon=True).start()

        def _acted(self, said: object, error: str) -> None:
            if self.closed or not self:
                # Closed while it ran, so it is said where it can still be heard.
                speak(tr("Error: {error}", error=error) if error else str(said))
                return
            if error:
                self.busy = False
                self._say(tr("Error: {error}", error=error))
                return
            self._load(str(said))

    dialog = Browser()
    try:
        dialog.ShowModal()
        chosen = dialog.chosen
    finally:
        dialog.closed = True
        dialog.Destroy()
    panel.prompt.SetFocus()
    if chosen is not None and use is not None:
        use[1](chosen)
