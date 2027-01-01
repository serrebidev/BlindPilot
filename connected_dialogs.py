"""Browse connected tools and open sessions, read-only about both.

Connected tools come from the MCP config files BlindPilot already knows
(Claude's project ``.mcp.json``, Copilot's ``mcp-config.json``, Muse's
settings, and Codex's ``config.toml`` files). Enabling, disabling and signing
in stay with the backend that owns the file; this browser only reads and
reports, and says so in words.

Open sessions come from the frame's own session panels. A running or
currently open conversation cannot be hidden from here; hiding lives in
Recent Conversations.
"""

from __future__ import annotations


from localization import tr
import json
import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

PAD = 8
PAD_DIALOG = 12


@dataclass
class ConnectedServer:
    """One MCP server found in one known config file."""

    name: str
    source: str  # the config file naming it, for the dialog
    transport: str
    available: bool
    note: str = ""


def _parse_mcp_servers(path: Path, source: str) -> list[ConnectedServer]:
    """Servers from one ``.mcp.json``-shaped file; junk yields nothing."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [ConnectedServer("", source, "", False, tr("Config is not valid JSON."))]
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        return []
    found = []
    for name, spec in servers.items():
        if not isinstance(spec, dict):
            continue
        command = str(spec.get("command") or "")
        url = str(spec.get("url") or "")
        if command:
            transport = command
        elif url:
            transport = tr("Remote (URL)")
        else:
            transport = tr("No command or URL")
        found.append(ConnectedServer(str(name), source, transport, True))
    return found


def _parse_copilot_mcp(path: Path, source: str) -> list[ConnectedServer]:
    """Copilot's ``mcp-config.json``: a list of server definitions."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [ConnectedServer("", source, "", False, tr("Config is not valid JSON."))]
    if isinstance(data, dict) and isinstance(data.get("mcpServers"), dict):
        return _parse_mcp_servers(path, source)
    if isinstance(data, list):
        found = []
        for index, spec in enumerate(data):
            if not isinstance(spec, dict):
                continue
            name = str(spec.get("name") or tr("server {number}", number=index + 1))
            command = str(spec.get("command") or "")
            url = str(spec.get("url") or "")
            transport = command or (tr("Remote (URL)") if url else tr("No command or URL"))
            found.append(ConnectedServer(name, source, transport, True))
        return found
    return []


def _codex_home() -> Path:
    """Codex's config folder, honouring its own ``CODEX_HOME`` override."""
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def _parse_codex_mcp_servers(path: Path, source: str) -> list[ConnectedServer]:
    """Servers from one Codex ``config.toml``; junk yields nothing.

    Only each server's name, command or URL and enabled flag are read:
    environment values and headers can hold secrets, and are never shown.
    A server with ``enabled = false`` is listed as turned off.
    """
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except (OSError, ValueError):
        return [ConnectedServer("", source, "", False, tr("Config is not valid TOML."))]
    servers = data.get("mcp_servers") if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        return []
    found = []
    for name, spec in servers.items():
        if not isinstance(spec, dict):
            continue
        command = str(spec.get("command") or "")
        url = str(spec.get("url") or "")
        if command:
            transport = command
        elif url:
            transport = tr("Remote (URL)")
        else:
            transport = tr("No command or URL")
        turned_off = spec.get("enabled") is False
        found.append(
            ConnectedServer(
                str(name), source, transport, not turned_off, tr("Turned off") if turned_off else ""
            )
        )
    return found


def list_connected_tools(cwd: str | None) -> tuple[list[ConnectedServer], list[str]]:
    """(servers, unreadable-config notes) from known MCP config locations."""
    servers: list[ConnectedServer] = []
    notes: list[str] = []
    candidates: list[tuple[Path, str, str]] = []
    if cwd:
        candidates.append((Path(cwd) / ".mcp.json", tr("Claude Code, this folder"), "this folder"))
    candidates.append(
        (Path.home() / ".copilot" / "mcp-config.json", "Copilot CLI", "Applies to every project")
    )
    codex_config = _codex_home() / "config.toml"
    candidates.append((codex_config, "Codex", "Applies to every project"))
    if cwd:
        project_codex = Path(cwd) / ".codex" / "config.toml"
        if project_codex.resolve() != codex_config.resolve():
            candidates.append((project_codex, tr("Codex, this folder"), "this folder"))
    for path, backend, _scope in candidates:
        if not os.path.isfile(path):
            continue
        source = f"{backend}: {path}"
        if path.name == "mcp-config.json":
            found = _parse_copilot_mcp(path, source)
        elif path.name == "config.toml":
            found = _parse_codex_mcp_servers(path, source)
        else:
            found = _parse_mcp_servers(path, source)
        for server in found:
            if server.available or server.name:
                # A named server is listed even when it is unavailable, so a
                # turned-off Codex server is seen rather than silently dropped.
                servers.append(server)
            elif server.note:
                notes.append(f"{source}: {server.note}")
    return servers, notes


def config_folder(source: str) -> Path:
    """The folder of the config file named in a row's "Backend: path"."""
    return Path(source.split(": ", 1)[1]).parent


def empty_tools_lines() -> list[str]:
    """What an empty Connected Tools list says: why, and how to add one.

    Each backend BlindPilot reads keeps its servers in its own file, so the
    empty list names every file it looked in and the command that adds to it.
    """
    return [
        tr("No connected tools are set up yet."),
        tr(
            "Claude Code tools come from .mcp.json in the project folder. Add one with Claude Code's /mcp command, or by editing that file."
        ),
        tr(
            "Codex tools come from the [mcp_servers] section of Codex's config.toml. Add one there, or with Codex's own settings."
        ),
        tr("Copilot tools come from mcp-config.json in the .copilot folder in your home folder."),
        tr(
            "After adding a server to a file, choose Refresh and it appears here without reopening."
        ),
    ]


def restored_selection(keys: list[str], chosen: str, index: int) -> int:
    """Where focus lands after a refresh: the same row's key, else its place."""
    if chosen and chosen in keys:
        return keys.index(chosen)
    if not keys:
        return -1
    return min(max(index, 0), len(keys) - 1)


def show_connected_tools_dialog(parent, cwd: str | None, speak: Callable[[str], None]) -> None:
    import wx

    class ToolsDialog(wx.Dialog):
        def __init__(self):
            super().__init__(
                parent,
                title=tr("Connected Tools"),
                style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
            )
            self.SetSize(self.FromDIP(wx.Size(680, 440)))
            outer = wx.BoxSizer(wx.VERTICAL)
            pad = self.FromDIP(PAD)
            outer.Add(
                wx.StaticText(self, label=tr("&Connected tools (MCP servers):")), 0, wx.ALL, pad
            )
            self.list = wx.ListBox(self)
            self.list.SetName(tr("Connected tools"))
            self.list.SetHelpText(
                tr(
                    "Servers from the config files BlindPilot knows. Refresh reads them again after you add one."
                )
            )
            outer.Add(self.list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
            self._keys: list[str] = []
            self._fill(restore=False)
            outer.Add(
                wx.StaticText(
                    self,
                    label=tr(
                        "Enabling, disabling and signing in stay with the backend that owns "
                        "the file (for Claude Code, its /mcp command). Add a server to its config "
                        "file, then Refresh. This list only reads."
                    ),
                ),
                0,
                wx.ALL,
                pad,
            )
            self.status = wx.StaticText(self, label="")
            outer.Add(self.status, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, pad)
            row = wx.BoxSizer(wx.HORIZONTAL)
            refresh = wx.Button(self, label=tr("&Refresh"))
            reveal = wx.Button(self, label=tr("&Open config folder"))
            close = wx.Button(self, wx.ID_CANCEL, tr("Close"))
            row.Add(refresh, 0, wx.RIGHT, pad)
            row.Add(reveal, 0, wx.RIGHT, pad)
            row.Add(close, 0, wx.RIGHT, pad)
            outer.Add(row, 0, wx.ALL, pad)
            self.SetSizer(outer)
            refresh.Bind(wx.EVT_BUTTON, self._refresh)
            reveal.Bind(wx.EVT_BUTTON, self._reveal)
            close.Bind(wx.EVT_BUTTON, self._close)
            self.Bind(wx.EVT_CLOSE, self._close)
            self.list.SetFocus()
            self.CentreOnParent()

        def _fill(self, restore: bool) -> None:
            """Rebuild the rows from the config files, keeping the place."""
            chosen = ""
            index = self.list.GetSelection()
            if restore and 0 <= index < len(self._keys):
                chosen = self._keys[index]
            servers, notes = list_connected_tools(cwd)
            lines: list[str] = []
            keys: list[str] = []
            folders: list[Path] = []
            if not servers:
                empty = empty_tools_lines()
                lines += empty
                keys += [f"empty:{number}" for number in range(len(empty))]
                folders += [Path(cwd) if cwd else Path.home()] * len(empty)
            for server in servers:
                line = tr(
                    "{name} ({transport}), in {source}",
                    name=server.name,
                    transport=server.transport,
                    source=server.source,
                )
                if server.note:
                    line += f", {server.note}"
                lines.append(line)
                keys.append(f"{server.name}\0{server.source}")
                folders.append(config_folder(server.source))
            for note in notes:
                lines.append(note)
                keys.append(f"note:{note}")
                folders.append(config_folder(note.rsplit(": ", 1)[0]))
            self._keys = keys
            self._folders = folders
            self.list.Clear()
            for line in lines:
                self.list.Append(line)
            if lines:
                self.list.SetSelection(restored_selection(keys, chosen, index))

        def _refresh(self, _event) -> None:
            self._fill(restore=True)
            count = self.list.GetCount()
            self.list.SetFocus()
            speak(tr("Connected tools refreshed. {count} rows.", count=count))

        def _reveal(self, _event) -> None:
            import blindpilot_app

            folder = self._folders[max(self.list.GetSelection(), 0)]
            if not blindpilot_app._open_path(folder):
                speak(tr("Could not open {folder}.", folder=folder))

        def _close(self, _event) -> None:
            self.EndModal(wx.ID_CLOSE)

    with ToolsDialog() as dialog:
        dialog.ShowModal()


def open_session_rows(frame) -> list[tuple[str, str, bool]]:
    """(label, session id, running) for every open session panel."""
    rows = []
    book = frame.notebook  # a wx.Simplebook, which has no GetPages
    for page in (book.GetPage(i) for i in range(book.GetPageCount())):
        title = getattr(page, "tab_title", None) or getattr(page, "cwd", "") or tr("Session")
        session_id = str(getattr(page, "_session_id", "") or "")
        running = bool(getattr(page, "_run_in_progress", None) and page._run_in_progress())
        rows.append((str(title), session_id, running))
    return rows


def show_open_sessions_dialog(parent, frame, speak: Callable[[str], None]) -> None:
    import wx

    class SessionsDialog(wx.Dialog):
        def __init__(self):
            super().__init__(
                parent, title=tr("Open Sessions"), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER
            )
            self.SetSize(self.FromDIP(wx.Size(640, 380)))
            outer = wx.BoxSizer(wx.VERTICAL)
            pad = self.FromDIP(PAD)
            outer.Add(wx.StaticText(self, label=tr("&Open sessions:")), 0, wx.ALL, pad)
            self.list = wx.ListBox(self, style=wx.LB_EXTENDED)
            self.list.SetName(tr("Open sessions"))
            outer.Add(self.list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
            rows = open_session_rows(frame)
            if not rows:
                self.list.Append(tr("No sessions are open."))
            for label, session_id, running in rows:
                row = [label, session_id or tr("no session yet")]
                if running:
                    row.append(tr("running"))
                self.list.Append(", ".join(row))
            self.list.SetSelection(0)
            outer.Add(
                wx.StaticText(
                    self,
                    label=tr(
                        "A running or currently open conversation cannot be hidden here. "
                        "Hiding lives in Recent Conversations."
                    ),
                ),
                0,
                wx.ALL,
                pad,
            )
            outer.Add(wx.Button(self, wx.ID_CANCEL, tr("Close")), 0, wx.ALL | wx.ALIGN_RIGHT, pad)
            self.SetSizer(outer)
            self.list.SetFocus()
            self.CentreOnParent()

    dialog = SessionsDialog()
    try:
        dialog.ShowModal()
    finally:
        dialog.Destroy()
