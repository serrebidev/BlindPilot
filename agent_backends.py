"""Backend adapters for BlindPilot.

BlindPilot began as Claude Code Reader. Claude's adapter remains in
``blindpilot_app.py``; this module contains the
provider-neutral discovery helpers and the shared turn lifecycle. Codex and
opencode and FreeBuff workers live in ``backend_workers``.
Hermes lives in ``hermes_backend.py`` and ``hermes_worker.py``, imported
on demand so a machine without Hermes pays nothing for it.

Codex's app-server used to be started fresh for every turn and killed at the
end of it. It is now owned by ``backend_pool``: one process shared by every
tab, held across turns instead of torn down between them, so a conversation
does not pay the app-server's start-up -- and, where MCP servers are
configured, all of their child processes' start-up too -- on every message.
``backend_pool.py`` decides how long that process lives; what is here says
only how to start, check, and stop it.

Copyright (c) 2026 doubletaponair and BlindPilot contributors.
Based on the original Claude Code Reader application by doubletaponair:
https://github.com/doubletaponair/claude-code-reader
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import atexit
import collections
import contextlib
import datetime
import difflib
import hashlib
import json
import logging
import os
import platform
import queue
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Callable, Iterator, NamedTuple, Optional, Protocol, Sequence, cast

import backend_pool
import certificates
import diagnostics
from accessible_ai import plan_token
from accessible_ai.providers import plan_relay
from accessible_ai.storage import preferences
from owned_process import _WindowsJob, owned_popen
import opencode2
import questions
import process_utils
import store_copy

from markdown_rows import complete_sentences as _complete_sentences  # noqa: F401 - compatibility alias
from localization import tr


BACKEND_CLAUDE = "claude"
BACKEND_CODEX = "codex"
BACKEND_FREEBUFF = "freebuff"
BACKEND_OPENCODE = "opencode"
BACKEND_HERMES = "hermes"
BACKEND_MUSE = "muse"
# muse.ai, Meta's personal agent on its own cloud machine -- not Muse Code.
BACKEND_MUSEAI = "museai"
BACKEND_COMMANDCODE = "commandcode"
BACKEND_GEMINI = "gemini"
BACKEND_ANTIGRAVITY = "antigravity"
BACKEND_COPILOT = "copilot"
# FreeBuff has no model-list or model-selection CLI flags. Its installed
# package and downloaded executable do contain the live picker catalog, so the
# adapter discovers that catalog at runtime and writes the same setting the
# picker uses. GLM 5.3 is the preferred default while FreeBuff still offers it;
# FreeBuff drops and renames models between releases, so this is a preference
# rather than a requirement, and a release without it falls back to FreeBuff's
# own choice rather than failing.
FREEBUFF_PREFERRED_MODEL = "z-ai/glm-5.3-flash"
_FREEBUFF_SETTINGS_LOCK = threading.Lock()
_freebuff_catalog_cache: tuple[tuple[str, float, int], list[str]] | None = None


# ----- Subagents -----
# Every backend can hand work to agents of its own -- Claude Code's Agent tool,
# Codex's spawnAgent, Hermes' delegate_task, Muse's native subagents, opencode's
# task tool, Command Code's agent tool, FreeBuff's spawn_agents -- and each one
# reports them differently. The window lists the ones running and shows what
# each is doing, so every worker translates its provider's reports into one
# call: (agent id, name, status, line). An empty name or status leaves that part
# as it was, and an empty line adds nothing to the agent's log.
SubagentReport = Callable[[str, str, str, str], None]

SUBAGENT_RUNNING = "running"
SUBAGENT_COMPLETED = "completed"
SUBAGENT_FAILED = "failed"
SUBAGENT_STOPPED = "stopped"

_SUBAGENT_STATUS_WORDS = {
    SUBAGENT_RUNNING: (
        "running",
        "inprogress",
        "in_progress",
        "pendinginit",
        "pending",
        "starting",
        "started",
        "accepted",
        "active",
        "queued",
        "recoverypending",
    ),
    SUBAGENT_COMPLETED: (
        "completed",
        "complete",
        "succeeded",
        "success",
        "done",
        "finished",
        "resultready",
        "ok",
    ),
    SUBAGENT_FAILED: (
        "failed",
        "errored",
        "error",
        "notfound",
        "timeout",
        "timed_out",
        "timedout",
        "rejected",
    ),
    SUBAGENT_STOPPED: (
        "stopped",
        "cancelled",
        "canceled",
        "interrupted",
        "shutdown",
        "killed",
        "closed",
        "aborted",
        "closing",
    ),
}


def subagent_status(raw: object) -> str:
    """A provider's word for an agent's state, in the window's four.

    Empty for a word none of them uses, which the window reads as "unchanged":
    a newer provider's new state should not make a running agent look ended.
    """
    word = str(raw or "").strip().casefold().replace("-", "").replace(" ", "")
    for status, words in _SUBAGENT_STATUS_WORDS.items():
        if word in words:
            return status
    return ""


def subagent_line(text: object, limit: int = 300) -> str:
    """One readable line for an agent's log, from whatever the provider sent."""
    words = " ".join(str(text or "").split())
    return words if len(words) <= limit else words[: limit - 1].rstrip() + "…"


def ignore_subagents(_agent_id: str, _name: str, _status: str, _line: str) -> None:
    """The report for a worker created without one, as the tests create them."""


# ----- Mid-run questions -----
#
# Every backend BlindPilot drives can stop mid-turn to ask the person a
# multiple-choice question, and each one describes that question differently:
# Claude Code sends the AskUserQuestion tool's input through a `can_use_tool`
# control request, Codex sends an `item/tool/requestUserInput` JSON-RPC
# request, opencode publishes a `question.asked` event, and FreeBuff draws its
# `ask_user` tool straight onto its terminal. The window should not have to
# know any of that, so each adapter translates its provider's shape into the
# two types below, and translates the answers back on the way out.


@dataclass(frozen=True)
class BackendInfo:
    id: str
    label: str
    executable: str
    install_command: str
    login_args: tuple[str, ...]
    supports_model: bool
    supports_effort: bool
    supports_permissions: bool
    # Whether the provider can summarise a long conversation in place to free
    # up its context window.
    supports_compaction: bool = False
    # Whether the CLI opens the sign-in page itself. Claude Code does, even
    # when BlindPilot starts it with no console, so that one is left to the CLI
    # and BlindPilot only opens the pages nobody else will. Codex is the
    # counter-example: its own browser launch does not reliably arrive from a
    # hidden process with its output on a pipe, and it has no flag to suppress
    # it, so BlindPilot opens Codex's page itself -- a duplicate tab is the
    # lesser cost of a sign-in page that never opens.
    login_opens_browser: bool = False
    # What the CLI's "paste the code from the browser" prompt looks like. It is
    # written without a newline after it, so it is matched against the output
    # as it arrives rather than line by line. Empty when the CLI never asks.
    login_code_prompt: str = ""
    # Whether signing in has to happen in a terminal the user can type into.
    # Claude and Codex authenticate through a browser and report the result on
    # exit, so BlindPilot can run them hidden and watch. Hermes' equivalent is
    # an interactive picker: run hidden with no stdin it simply fails, so the
    # wizard opens a real console instead of pretending to have signed in.
    login_needs_terminal: bool = False
    # Whether that terminal is kept off screen rather than shown to the user.
    # Hermes' setup asks questions the user has to answer, so its window is
    # theirs to read. Command Code needs a terminal only because its Ink UI
    # refuses to start without one -- the sign-in itself happens in the browser
    # the CLI opens -- so its terminal runs hidden like FreeBuff's and the
    # wizard waits for the command to finish instead of for the user.
    login_terminal_hidden: bool = False
    # A command to run before signing in. Command Code's `login` answers
    # "Already logged in" and exits whenever a credential file exists, so a key
    # the server has revoked can never be replaced from the wizard. Its own
    # troubleshooting says `logout` then `login`; this is that first half.
    login_reset_args: tuple[str, ...] = ()
    # Whether the backend takes an attachment's BYTES rather than its path.
    # The CLI backends run on this machine, so naming the file is enough for
    # them. Hermes may be running somewhere else entirely -- in WSL, or on
    # another machine over the network -- where a path from here means nothing
    # or, worse, means a different file that happens to share the name. Those
    # backends are handed the file itself.
    uploads_attachments: bool = False
    # Whether the sign-in terminal stays open after the sign-in lands. Gemini
    # CLI and Antigravity CLI sign in from inside their own interactive UI,
    # which keeps running afterwards, so the wizard watches for the CLI to
    # report itself signed in rather than for the terminal to close.
    login_watch_until_signed_in: bool = False
    # The npm package BlindPilot installs and updates this backend from. Empty
    # for a backend that ships its own installer, which is what says npm is not
    # the tool to send the user after. One field, so the installer, the update
    # check and the wizard cannot disagree about the package name.
    npm_package: str = ""


BACKENDS = {
    BACKEND_CLAUDE: BackendInfo(
        BACKEND_CLAUDE,
        "Claude Code",
        "claude",
        "See https://claude.com/claude-code",
        # "claude /login" is a slash command typed inside the interactive
        # session, not a command line. Run that way it opens a terminal UI that
        # BlindPilot has no console for, so it sat there until it timed out and
        # no browser ever opened. "claude auth login" is the command line.
        ("auth", "login"),
        True,
        True,
        True,
        supports_compaction=True,
        login_opens_browser=True,
        login_code_prompt=r"[Pp]aste code here[^>]*>",
    ),
    BACKEND_CODEX: BackendInfo(
        BACKEND_CODEX,
        "Codex",
        "codex",
        "npm install -g @openai/codex",
        ("login",),
        True,
        True,
        True,
        supports_compaction=True,
        # Codex opens the auth URL itself when it can, but not reliably from
        # the hidden process BlindPilot starts; its page is opened here instead
        # (see the login_opens_browser comment above).
        login_opens_browser=False,
        npm_package="@openai/codex",
    ),
    BACKEND_FREEBUFF: BackendInfo(
        BACKEND_FREEBUFF,
        "FreeBuff",
        "freebuff",
        "npm install -g freebuff",
        ("login",),
        True,
        False,
        False,
        supports_compaction=True,
        npm_package="freebuff",
    ),
    BACKEND_OPENCODE: BackendInfo(
        BACKEND_OPENCODE,
        "opencode",
        "opencode",
        "npm install -g @opencode/cli",
        ("auth", "login"),
        True,
        True,
        True,
        supports_compaction=True,
        # Pictures and text files travel as file parts the model reads, so
        # the worker takes the files themselves rather than their paths.
        uploads_attachments=True,
        npm_package="@opencode/cli",
    ),
    BACKEND_HERMES: BackendInfo(
        BACKEND_HERMES,
        "Hermes",
        "hermes",
        "See https://hermes-agent.nousresearch.com/docs",
        ("model",),
        True,
        # Hermes takes a reasoning level as a per-session override on
        # session.create. This said False at first, with a comment claiming the
        # protocol had no such control; it has one, and the effect is
        # measurable -- a session created with "low" reads back "low" while one
        # created without it reads the profile's own level. Saying False here
        # hid the control in the picker AND told the setup wizard to announce
        # that Hermes "does not expose a reasoning effort level".
        True,
        True,
        supports_compaction=True,
        login_needs_terminal=True,
        # Hermes' gateway takes an upload of the file, so an attachment works
        # the same whether Hermes is here, in WSL, or on another machine.
        uploads_attachments=True,
    ),
    BACKEND_MUSE: BackendInfo(
        BACKEND_MUSE,
        "Muse Code",
        "muse",
        "See https://developer.meta.com/ai/products/muse-code/ -- one-line install: "
        "irm https://dev.meta.ai/install.ps1 | iex on Windows, "
        "curl -fsSL https://dev.meta.ai/install.sh | bash elsewhere",
        # `muse login` is the device flow: it prints the sign-in address and
        # waits for the browser approval. It needs no code typed back, so the
        # login runner watches for the URL like Claude's and Codex's.
        ("login",),
        True,
        True,
        True,
        supports_compaction=True,
        # Images travel as base64 parts the model sees, and the rest are
        # named in the prompt by paths translated for the host -- on Windows
        # it runs inside WSL, where a path from here names nothing. Either
        # way the worker takes the files themselves, like Hermes' does.
        uploads_attachments=True,
    ),
    BACKEND_COMMANDCODE: BackendInfo(
        BACKEND_COMMANDCODE,
        "Command Code",
        # The npm package installs four launchers (cmd, cmdc, command-code,
        # commandcode). This one, never `cmd`: on Windows `shutil.which("cmd")`
        # finds the command interpreter in System32, not the agent.
        "command-code",
        "npm install -g command-code",
        # `cmd login` is the OAuth flow, which opens the browser itself.
        ("login",),
        True,
        True,
        True,
        supports_compaction=True,
        # "cmd login" is not a plain sign-in: it mounts an Ink terminal UI for
        # its authentication spinner, and Ink refuses to start when stdin is
        # not a TTY ("Raw mode is not supported on the current process.stdin,
        # which Ink uses as input stream by default"). Run hidden behind the
        # wizard's pipes it died on that mount before it reached the browser,
        # and its crash output -- Ink's own documentation URL included -- was
        # read out as the sign-in address, pointing a listener at
        # github.com/vadimdemedes/ink. It needs a real terminal, but there is
        # nothing in that terminal for anyone to read or answer -- the sign-in
        # is the browser page the CLI opens -- so it gets a hidden one rather
        # than a console window to tab past.
        login_needs_terminal=True,
        login_terminal_hidden=True,
        login_reset_args=("logout",),
        npm_package="command-code",
    ),
    BACKEND_GEMINI: BackendInfo(
        BACKEND_GEMINI,
        "Gemini CLI",
        "gemini",
        "npm install -g @google/gemini-cli",
        # Gemini CLI has no sign-in command line: its first run asks how to
        # sign in, and "Sign in with Google" opens the browser. Started in its
        # screen-reader mode, so that question reads as plain text.
        ("--screen-reader",),
        True,
        # No reasoning-level flag: the model choice is the only lever.
        False,
        True,
        # Its /compress is interactive-only; headless turns cannot ask for it.
        supports_compaction=False,
        login_needs_terminal=True,
        login_watch_until_signed_in=True,
        npm_package="@google/gemini-cli",
    ),
    BACKEND_ANTIGRAVITY: BackendInfo(
        BACKEND_ANTIGRAVITY,
        "Antigravity CLI",
        "agy",
        "See https://antigravity.google/docs/cli/install/ -- macOS and Linux: "
        "curl -fsSL https://antigravity.google/cli/install.sh | bash -- Windows "
        "PowerShell: irm https://antigravity.google/cli/install.ps1 | iex",
        # Running `agy` with no arguments is its Google sign-in: on this
        # machine it opens the browser itself (Antigravity CLI docs).
        (),
        True,
        True,
        True,
        supports_compaction=True,
        login_needs_terminal=True,
        login_watch_until_signed_in=True,
    ),
    # Added last on purpose: a backend's send earcon is pitched by its place
    # in this dict, so new backends go at the end and existing pitches stay.
    BACKEND_MUSEAI: BackendInfo(
        BACKEND_MUSEAI,
        "muse.ai",
        "muse-cli",
        "uv tool install muse-cli",
        # muse-cli signs in by copying the muse.ai cookies out of a Chrome
        # that is signed in with remote debugging on; it prints what to do
        # when that is missing, so the user needs to see its terminal.
        ("auth", "export"),
        # The agent picks its own model and runs its own tools on its own
        # machine; none of these are BlindPilot's to set.
        False,
        False,
        False,
        supports_compaction=False,
        login_needs_terminal=True,
        uploads_attachments=True,
    ),
    BACKEND_COPILOT: BackendInfo(
        BACKEND_COPILOT,
        "GitHub Copilot CLI",
        "copilot",
        "npm install -g @github/copilot",
        # GitHub's device flow: Copilot prints a one-time code and the page to
        # type it into, so the person needs to read its terminal.
        ("login",),
        True,
        True,
        True,
        # Its /compact is interactive-only; a headless turn cannot ask for it.
        supports_compaction=False,
        login_needs_terminal=True,
        npm_package="@github/copilot",
    ),
}

# Alphabetical by label, so every menu and list of backends reads in the same
# predictable order. `BACKENDS` itself stays in the order it was written.
BACKEND_IDS = tuple(sorted(BACKENDS, key=lambda id_: BACKENDS[id_].label.casefold()))
BACKEND_LABELS = {id_: BACKENDS[id_].label for id_ in BACKEND_IDS}
# The order backends were added in, which never changes: what the send
# earcon's pitch is keyed on, so a listener's ear for each backend survives
# the menus being re-sorted.
BACKEND_PITCH_ORDER = tuple(BACKENDS)

# What a "compact this conversation" turn looks like per provider: the text to
# send, and any extra keyword arguments its worker needs.
#
# Claude Code takes ``/compact`` as an ordinary message even in headless
# streaming mode, and acts on it. Codex and opencode have no such message —
# for both it is a request of its own — so their workers are told to compact
# instead, and ignore the text. The text is still shown to the user either
# way, so the row in the list says what was asked for.
_COMPACTION_REQUESTS: dict[str, tuple[str, dict]] = {
    BACKEND_CLAUDE: ("/compact", {}),
    BACKEND_FREEBUFF: ("/compact", {}),
    BACKEND_ANTIGRAVITY: ("/compact", {}),
    BACKEND_CODEX: ("/compact", {"compact": True}),
    BACKEND_OPENCODE: ("/compact", {"compact": True}),
    # Hermes compacts through a request of its own, like Codex. Its own name
    # for the command is /compress; the text shown to the user says what was
    # asked for in BlindPilot's words, and the worker acts on the flag.
    BACKEND_HERMES: ("/compact", {"compact": True}),
    # Muse compacts the same way, over session/compact; the worker turns the
    # flag into that request.
    BACKEND_MUSE: ("/compact", {"compact": True}),
    BACKEND_COMMANDCODE: ("Summarize this conversation for continuation.", {"compact": True}),
}


def compaction_request(backend: object) -> Optional[tuple[str, dict]]:
    """(message text, extra worker arguments) to compact, or None if it can't."""
    return _COMPACTION_REQUESTS.get(normalize_backend(backend))


def normalize_backend(value: object) -> str:
    """Return a supported backend id, defaulting to Claude Code."""
    if not isinstance(value, str):
        return BACKEND_CLAUDE
    compact = re.sub(r"[\s_-]+", "", value).casefold()
    aliases = {
        "claude": BACKEND_CLAUDE,
        "claudecode": BACKEND_CLAUDE,
        "codex": BACKEND_CODEX,
        "freebuff": BACKEND_FREEBUFF,
        "opencode": BACKEND_OPENCODE,
        "opencodeai": BACKEND_OPENCODE,
        "hermes": BACKEND_HERMES,
        "hermesagent": BACKEND_HERMES,
        "nous": BACKEND_HERMES,
        "muse": BACKEND_MUSE,
        "musecode": BACKEND_MUSE,
        "meta": BACKEND_MUSE,
        "museai": BACKEND_MUSEAI,
        "muse.ai": BACKEND_MUSEAI,
        "musecli": BACKEND_MUSEAI,
        # "cmd" is one of Command Code's launcher names, and a stored settings
        # value using it should resolve here rather than fall back to Claude.
        "commandcode": BACKEND_COMMANDCODE,
        "cmd": BACKEND_COMMANDCODE,
        "gemini": BACKEND_GEMINI,
        "geminicli": BACKEND_GEMINI,
        "googlegemini": BACKEND_GEMINI,
        "antigravity": BACKEND_ANTIGRAVITY,
        "antigravitycli": BACKEND_ANTIGRAVITY,
        "googleantigravity": BACKEND_ANTIGRAVITY,
        "agy": BACKEND_ANTIGRAVITY,
        "copilot": BACKEND_COPILOT,
        "copilotcli": BACKEND_COPILOT,
        "githubcopilot": BACKEND_COPILOT,
        "githubcopilotcli": BACKEND_COPILOT,
    }
    return aliases.get(compact, BACKEND_CLAUDE)


def backend_label(backend: str) -> str:
    return BACKEND_LABELS[normalize_backend(backend)]


def _fallback_cli_paths(name: str) -> tuple[Path, ...]:
    home = Path.home()
    managed = blindpilot_data_dir() / "npm"
    managed_bin = managed if platform.system() == "Windows" else managed / "bin"
    if platform.system() == "Windows":
        appdata = Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
        candidates: list[Path] = []
        # No .ps1: Popen cannot run one (WinError 193), so offering it would
        # fail every turn where finding nothing lets the wizard offer to install.
        # No bare name either: npm's extensionless sh shim is not runnable.
        for suffix in (".exe", ".cmd"):
            filename = name + suffix
            candidates.extend(
                [
                    managed_bin / filename,
                    appdata / "npm" / filename,
                    home / ".local" / "bin" / filename,
                    home / ".volta" / "bin" / filename,
                    local / "Microsoft" / "WinGet" / "Links" / filename,
                    local / "Programs" / name / filename,
                    # Antigravity's installer puts agy.exe here.
                    local / name / "bin" / filename,
                ]
            )
        return tuple(candidates)
    return (
        managed_bin / name,
        home / ".local" / "bin" / name,
        Path("/opt/homebrew/bin") / name,
        Path("/usr/local/bin") / name,
        home / ".npm-global" / "bin" / name,
        home / ".volta" / "bin" / name,
    )


def find_backend_cli(backend: str) -> Optional[str]:
    """Find a provider CLI even in the restricted PATH inherited by a GUI."""
    info = BACKENDS[normalize_backend(backend)]
    if info.id == BACKEND_HERMES:
        # Hermes installs itself under its own home directory rather than into
        # a shared bin, so it has a search of its own that also knows about the
        # virtual environment the gateway is launched from. It is not an npm
        # package, so it returns before the managed-prefix search below.
        from hermes_backend import find_hermes_cli

        return find_hermes_cli()
    if info.id == BACKEND_MUSE:
        # Muse answers from its own adapter, before any path-based search:
        # it knows the native Windows install dir. The
        # ordinary search could find a bash launcher a user copied into
        # ~/.local/bin on the Windows side -- a file Popen cannot run -- and
        # then every turn would die on WinError 193.
        from muse_backend import muse_cli_path

        return muse_cli_path()
    # A backend BlindPilot installed itself is complete, writable by this user,
    # and updated through the same prefix. Prefer it over an older system/npm
    # copy that happens to occur earlier on PATH.
    managed = blindpilot_data_dir() / "npm"
    managed_bin = managed if platform.system() == "Windows" else managed / "bin"
    suffixes = (".exe", ".cmd") if platform.system() == "Windows" else ("",)
    # opencode also answers to opencode2 where an installer used that name;
    # the plain name keeps priority wherever both are present.
    names = (info.executable, "opencode2") if info.id == BACKEND_OPENCODE else (info.executable,)
    # os.path.isfile never raises; Path.is_file on Python 3.12 does (WinError 448).
    for name in names:
        for suffix in suffixes:
            candidate = managed_bin / f"{name}{suffix}"
            if os.path.isfile(candidate):
                return str(candidate)
    for name in names:
        found = process_utils.which_without_cwd(name)
        if found:
            return found
    for name in names:
        for candidate in _fallback_cli_paths(name):
            if os.path.isfile(candidate):
                return str(candidate)
    if platform.system() != "Windows":
        shell = os.environ.get("SHELL")
        if shell and os.path.isfile(shell):
            for name in names:
                try:
                    proc = subprocess.run(
                        [shell, "-l", "-c", f"command -v {name}"],
                        capture_output=True,
                        text=True,
                        timeout=8,
                    )
                    result = proc.stdout.strip().splitlines()
                    if proc.returncode == 0 and result and os.path.isfile(result[0]):
                        return result[0]
                except (OSError, subprocess.TimeoutExpired):
                    pass
    return None


def _muse_version_probe() -> str:
    """Muse's version through its own bridge, patchable like the rest.

    Same indirection as `_muse_signed_in_checked`: the tests that loop over
    every backend patch this rather than starting the real Muse this
    machine happens to have.
    """
    from muse_backend import muse_version

    return muse_version()


def _muse_signed_in_checked() -> bool:
    """The Muse signed-in answer, behind an indirection the suite can patch.

    Hermes gets the same treatment: a name in this module's own namespace is
    what monkeypatch can reach, and the tests that loop over every backend
    must never read the real Muse sign-in on a machine that has one.
    """
    from muse_backend import muse_signed_in

    return muse_signed_in()


def backend_auth_ok(backend: str, timeout: int = 12) -> bool:
    """Best-effort non-interactive authentication check.

    Each backend answers it in the way it can -- a CLI subcommand, a stored
    credential, a gateway handshake -- and its adapter holds that answer in one
    place rather than in a chain of comparisons here.
    """
    try:
        return _adapter(backend).auth_ok(timeout)
    except (OSError, subprocess.TimeoutExpired):
        return False


def _freebuff_account() -> Optional[dict]:
    """The account FreeBuff stored at sign-in, or None if there is none to read."""
    credential = Path.home() / ".config" / "manicode" / "credentials.json"
    try:
        payload = json.loads(credential.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    account = payload.get("default") if isinstance(payload, dict) else None
    if (
        isinstance(account, dict)
        and not account.get("authToken")
        and account.get("tokenStore") == "keychain"
    ):
        account["authToken"] = _freebuff_keychain_token(credential)
    return account if isinstance(account, dict) else None


def _freebuff_keychain_token(credential: Path) -> str:
    """Read Bun.secrets' FreeBuff entry, without migrating it back to JSON."""
    from accessible_ai.storage.credentials import CredentialStore

    try:
        if platform.system() == "Windows":
            return CredentialStore._windows_read(f"freebuff-cli/{credential}", encoding="utf-8")
        if platform.system() == "Darwin":
            return CredentialStore._fallback_read(str(credential), "freebuff-cli")
        import secretstorage

        connection = secretstorage.dbus_init()
        try:
            for item in secretstorage.search_items(
                connection, {"service": "freebuff-cli", "account": str(credential)}
            ):
                if not item.is_locked():
                    return item.get_secret().decode("utf-8")
        finally:
            connection.close()
    except Exception:
        # A locked or unavailable secure store cannot confirm a sign-in.
        return ""
    return ""


def _freebuff_signed_in(account: Optional[dict]) -> bool:
    fields = (
        ("authToken", "email")
        if account and account.get("email")
        else ("authToken", "fingerprintId", "fingerprintHash")
    )
    return account is not None and all(
        isinstance(account.get(field), str) and account[field].strip() for field in fields
    )


def _opencode_providers() -> list[str]:
    """The providers opencode could run a model on, read without starting it.

    Answered from the credentials opencode stored when a provider was
    connected, which is where /connect puts them, plus its own key in the
    environment. This has to answer without starting a server, because it is
    asked while the setup wizard is on screen.

    Deliberately not "is any ``*_API_KEY`` set": opencode does read a provider's
    key straight out of the environment, but so do plenty of programs that have
    nothing to do with it, and a confident yes that turns into a wall at the
    first message is worse than an "unconfirmed" the wizard lets you walk past.
    """
    providers: list[str] = []
    try:
        payload = json.loads((_opencode_data_dir() / "auth.json").read_text(encoding="utf-8"))
        if isinstance(payload, dict):
            providers = sorted(str(name) for name in payload)
    except (OSError, ValueError):
        providers = []
    # opencode 2 keeps sign-ins in its database instead, and copies the ones
    # in auth.json there when it first upgrades it. The credential table is
    # the answer after that; auth.json above stays only as the hint that
    # covers a database opencode 2 has not upgraded yet.
    providers = sorted(set(providers) | _opencode2_credentials())
    if os.environ.get("OPENCODE_API_KEY", "").strip():
        providers.append(tr("OPENCODE_API_KEY in the environment"))
    return providers


def _opencode2_credentials() -> set[str]:
    """The providers opencode 2 holds a stored sign-in for.

    Only the ``integration_id`` column is read, through a read-only
    connection; the ``value`` column next to it is the secret itself and is
    never selected. A database without that table (opencode 1's) has none.
    """
    import sqlite3

    path = _opencode_database_path()
    if not path.is_file():
        return set()
    try:
        connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=5)
    except (sqlite3.Error, ValueError):
        return set()
    try:
        rows = connection.execute(
            "SELECT DISTINCT integration_id FROM credential WHERE integration_id IS NOT NULL"
        )
        return {str(row[0]) for row in rows if str(row[0] or "").strip()}
    except sqlite3.Error:
        return set()
    finally:
        connection.close()


def _probe_backend(
    binary: str, args: list[str], timeout: int, *, cwd: Optional[str] = None
) -> tuple[Optional[int], str]:
    """Run a short provider command. Returns (exit code, what it printed).

    The exit code is ``None`` when the command could not be run at all, which
    is a different answer from "it ran and said no" and is reported as such.
    """
    try:
        proc = subprocess.run(
            [binary, *args],
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env={**subprocess_env(binary), "PYTHONIOENCODING": "utf-8"},
            **process_utils.no_window_kwargs(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None, ""
    # These CLIs draw their own output, so what comes back is wrapped in the
    # escape sequences that would otherwise be spelled out letter by letter.
    stdout = _strip_terminal_noise(proc.stdout)
    stderr = _strip_terminal_noise(proc.stderr)
    # A CLI that painted a banner on stdout and failed on stderr used to hand
    # back only the banner; when both streams have something to say, both are
    # kept, because the error is the half the caller needs.
    return proc.returncode, f"{stdout}\n{stderr}" if stdout and stderr else stdout or stderr


def _claude_auth_payload(text: str) -> dict:
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        try:
            payload = json.loads(text[start : end + 1])
        except ValueError:
            return {}
        if isinstance(payload, dict):
            return payload
    return {}


def claude_auth_status(binary: str, cwd: Optional[str]) -> dict:
    code, text = _probe_backend(binary, ["auth", "status"], 5, cwd=cwd)
    return _claude_auth_payload(text) if code == 0 else {}


def _signed_in_line(signed_in: object) -> str:
    return tr("Signed in: yes") if signed_in else tr("Signed in: no")


def _claude_account_lines(code: Optional[int], text: str) -> list[str]:
    """Read `claude auth status`, which answers in JSON."""
    if code is None:
        return [tr("Signed in: could not ask Claude Code")]
    payload = _claude_auth_payload(text)
    if not payload:
        # A future release that stops answering in JSON still has something to
        # say, and its own words are better than a shrug.
        return [_signed_in_line(code == 0)] + ([text] if text else [])
    lines = [_signed_in_line(payload.get("loggedIn"))]
    for field, caption in (
        ("email", "Account: {value}"),
        ("subscriptionType", "Subscription: {value}"),
        ("authMethod", "Signed in with: {value}"),
        ("orgName", "Organisation: {value}"),
    ):
        value = str(payload.get(field) or "").strip()
        if value:
            lines.append(tr(caption, value=value))
    return lines


def _codex_account_lines(code: Optional[int], text: str) -> list[str]:
    """Read `codex login status`, which answers in one sentence."""
    if code is None:
        return [tr("Signed in: could not ask Codex")]
    lines = [_signed_in_line(code == 0)]
    if text:
        lines.append(tr("Account: {account}", account=" ".join(text.split())))
    return lines


def _freebuff_account_lines() -> list[str]:
    """FreeBuff has no status command; its stored credentials are the answer."""
    account = _freebuff_account()
    if account is None:
        return [tr("Signed in: no")]
    lines = [_signed_in_line(_freebuff_signed_in(account))]
    for field, caption in (("name", "Account: {value}"), ("email", "Email: {value}")):
        value = str(account.get(field) or "").strip()
        if value:
            lines.append(tr(caption, value=value))
    return lines


def _opencode_account_lines() -> list[str]:
    """opencode has no status command either; its stored credentials answer.

    Read off disk rather than asked of its server, because /status should not
    be the thing that starts one — a report on what is already set up has no
    business spending ten seconds bringing a server to life to say so.
    """
    providers = _opencode_providers()
    if not providers:
        return [tr("Signed in: no"), tr("Connected providers: none")]
    return [
        tr("Signed in: yes"),
        tr("Connected providers: {providers}", providers=", ".join(providers)),
    ]


# ----- Plan usage limits -----
#
# Every backend that meters an account of its own is asked how much of it is
# left, and each is asked in the way it can answer:
#
#   Claude Code  fixed windows -- five-hour, weekly, sometimes weekly for one
#                model -- reported as a percentage and a reset time. There is
#                no command line for it: it answers a `get_usage` control
#                request on the same stream-json channel a turn is driven over.
#   Codex        the same shape, from the `account/rateLimits/read` method on
#                its app-server, reusing the pooled one where a tab has it.
#   FreeBuff     a credit balance rather than a window, spent down over a cycle
#                that refills on a date. Its CLI has no command for this
#                either; the balance comes from the same account endpoint its
#                own usage banner reads, with the credentials it signed in
#                with.
#   Hermes       a pool of provider credentials rather than one account, so
#                what it meters is which of them are spent. It writes each
#                credential's last outcome to the pool file, and a spent one
#                carries the time it may be used again where the provider
#                said so.
#   opencode     nothing of its own. It spends whichever provider account is
#                connected, its server offers no route that reports one, and
#                the rate-limit headers it does read are used to decide a
#                retry rather than kept anywhere that could be asked. So it
#                reports nothing, rather than a number that would be a guess.
#   Command Code its credit balance, from the billing endpoint its own
#                interactive /usage reads.
#
# The credit balance is said as a line starting `Credit balance`. A backend
# that cannot report one says that too, and where to look: `backend_status`
# adds that line, so nobody is left guessing whether it was read.
#
# What is metered is the account's business, not BlindPilot's. A plan may have
# a five-hour window and no weekly one, a weekly window for one model and not
# another, or none at all while the session runs on an API key, on Bedrock or
# on Vertex. A limit the backend does not report is left out rather than
# written as unknown, and an account that reports none at all leaves the status
# report with no usage section, which is what says there is nothing to show.


@dataclass(frozen=True)
class UsageWindow:
    """One metered window of a subscription, as the backend reports it.

    `minutes` is how long the window is, which is only ever used to order the
    lines: a listener wants the window that empties soonest first, and the
    backends hand them over in the order that suits their own protocol.

    `percent` is how full the window is where the backend measures it that way,
    and None where it does not. Not every backend does: FreeBuff counts credits
    off a balance and Hermes reports a credential as spent or not, so those say
    what they know in `detail` instead of inventing a fraction to say it in.
    """

    label: str
    percent: Optional[float] = None
    resets_at: Optional[float] = None
    minutes: Optional[float] = None
    scoped: bool = False
    detail: str = ""


def _as_number(value: object) -> Optional[float]:
    """A number the backend really sent, or None. Booleans are not numbers."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _epoch_from_iso(value: object) -> Optional[float]:
    """Claude Code times a window's end as an ISO 8601 string; Codex uses epoch."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        when = datetime.datetime.fromisoformat(text)
    except ValueError:
        return None
    if when.tzinfo is None:
        # A time with no zone on it is the server's, and the server speaks UTC.
        when = when.replace(tzinfo=datetime.timezone.utc)
    try:
        return when.timestamp()
    except (OverflowError, OSError, ValueError):
        return None


def _until_words(seconds: float) -> str:
    """How long until a window empties, in words rather than a bare timestamp.

    A time of day alone makes the listener do the arithmetic, and "resets at
    08:50" is no help at all to somebody who does not already know what time it
    is now.
    """
    if seconds <= 0:
        return tr("now")
    minutes = max(1, int(seconds // 60))
    if minutes < 60:
        return tr("in 1 minute") if minutes == 1 else tr("in {minutes} minutes", minutes=minutes)
    hours, rest = divmod(minutes, 60)
    if hours < 24:
        if hours == 1 and rest == 1:
            return tr("in 1 hour 1 minute")
        if hours == 1 and rest:
            return tr("in 1 hour {minutes} minutes", minutes=rest)
        if rest == 1:
            return tr("in {hours} hours 1 minute", hours=hours)
        if rest:
            return tr("in {hours} hours {minutes} minutes", hours=hours, minutes=rest)
        return tr("in 1 hour") if hours == 1 else tr("in {hours} hours", hours=hours)
    days, hours = divmod(hours, 24)
    if days == 1 and hours == 1:
        return tr("in 1 day 1 hour")
    if days == 1 and hours:
        return tr("in 1 day {hours} hours", hours=hours)
    if hours == 1:
        return tr("in {days} days 1 hour", days=days)
    if hours:
        return tr("in {days} days {hours} hours", days=days, hours=hours)
    return tr("in 1 day") if days == 1 else tr("in {days} days", days=days)


def _reset_words(epoch: Optional[float]) -> str:
    """When the window empties, said in local time and as a wait."""
    if epoch is None:
        return ""
    try:
        when = datetime.datetime.fromtimestamp(epoch).astimezone()
    except (OverflowError, OSError, ValueError):
        return ""
    return tr(
        "resets {when} ({wait})",
        when=when.strftime("%a %d %b %H:%M"),
        wait=_until_words(epoch - time.time()),
    )


def _percent_words(percent: float, *, left: bool = True) -> str:
    """A fraction of a window, used and left, rounded the way it is worth
    saying out loud. The left half is the part the reader came for, unless
    the line's own detail already says it (FreeBuff's "105 of 105 left")."""
    if percent <= 0:
        return tr("0% used, 100% left") if left else tr("0% used")
    if percent >= 100:
        return tr("100% used, 0% left") if left else tr("100% used")
    used, rest = f"{percent:.0f}", f"{100 - percent:.0f}"
    if percent < 1:
        return tr("under 1% used, {rest}% left", rest=rest) if left else tr("under 1% used")
    if not left:
        return tr("{used}% used", used=used)
    if 100 - percent < 1:
        return tr("{used}% used, under 1% left", used=used)
    return tr("{used}% used, {rest}% left", used=used, rest=rest)


def _usage_window_line(window: UsageWindow) -> str:
    parts = [window.detail] if window.detail else []
    if window.percent is not None:
        parts.append(_percent_words(window.percent, left=not window.detail))
    reset = _reset_words(window.resets_at)
    if reset:
        parts.append(reset)
    if not parts:
        # Nothing but a name is not a report, and a line ending in a colon
        # reads as a value that went missing.
        return ""
    return f"{window.label}: {', '.join(parts)}"


def _ordered_windows(windows: Sequence[UsageWindow]) -> list[UsageWindow]:
    """Shortest window first, and the account's own windows before one model's.

    Neither backend hands them over in an order worth reading out: Codex sends
    a map keyed by limit id, and a plan that meters one model separately would
    otherwise put that model's weekly window above the account's own.
    """
    return sorted(windows, key=lambda window: (window.minutes or 0.0, window.scoped))


# Claude Code fetches the utilization figures in the background, so the first
# answer after a process starts often carries `rate_limits: null` -- not "this
# account has no windows", just "not fetched yet". The question is asked again
# a couple of times before that is believed. Measured: the fetch has landed
# within a second or two of start-up.
_CLAUDE_USAGE_ATTEMPTS = 3
_CLAUDE_USAGE_RETRY_SECONDS = 2.0

_CLAUDE_USAGE_WINDOWS = (
    ("five_hour", "Five-hour limit", 300.0),
    ("seven_day", "Weekly limit", 10080.0),
    ("seven_day_opus", "Weekly Opus limit", 10080.0),
    ("seven_day_sonnet", "Weekly Sonnet limit", 10080.0),
    # Claude Code's own names (2.1.331). Only Fable turns report the first:
    # Fable's weekly allowance. The second is the usage credits a plan can
    # spend past its limits, which has no fixed length.
    ("seven_day_overage_included", "Weekly Fable limit", 10080.0),
    ("overage", "Usage credit limit", 0.0),
)


# What has been said already, so a warning that every turn repeats is heard
# once per window: a new window, or the limit being reached, says it again.
_CLAUDE_LIMITS_SAID: set = set()


def claude_limit_warning(info: object) -> str:
    """The line to say for a stream-json `rate_limit_event`, or "".

    Claude Code sends one with every turn. Only `allowed_warning` (past the
    plan's warning threshold) and `rejected` (the limit is reached) are worth
    interrupting for, and each only once per window.
    """
    if not isinstance(info, dict):
        return ""
    status = info.get("status")
    if status not in ("allowed_warning", "rejected"):
        return ""
    kind = info.get("rateLimitType")
    labels = {field: label for field, label, _minutes in _CLAUDE_USAGE_WINDOWS}
    label = labels.get(kind) if isinstance(kind, str) else None
    resets = _as_number(info.get("resetsAt"))
    key = (kind, resets, status)
    if key in _CLAUDE_LIMITS_SAID:
        return ""
    _CLAUDE_LIMITS_SAID.add(key)
    used = _as_number(info.get("utilization"))
    window = UsageWindow(
        tr(label or "Usage limit"),
        100.0 if status == "rejected" else (used * 100 if used is not None else None),
        resets,
    )
    line = _usage_window_line(window) or window.label
    if status == "rejected":
        return tr("Claude Code {line}. The limit is reached.", line=line)
    return tr("Claude Code {line}.", line=line)


def _claude_usage_windows(payload: Optional[dict]) -> list[UsageWindow]:
    """Read the `get_usage` answer. Anything not reported is left out."""
    if not isinstance(payload, dict):
        return []
    if payload.get("rate_limits_available") is False:
        # An API key, Bedrock or Vertex session: the plan windows do not apply
        # to it at all, and `rate_limits` is null for that reason rather than
        # because the figures have not arrived.
        return []
    limits = payload.get("rate_limits")
    if not isinstance(limits, dict):
        return []
    windows: list[UsageWindow] = []
    for field, label, minutes in _CLAUDE_USAGE_WINDOWS:
        entry = limits.get(field)
        if not isinstance(entry, dict):
            continue
        percent = _as_number(entry.get("utilization"))
        if percent is None:
            continue
        windows.append(
            UsageWindow(tr(label), percent, _epoch_from_iso(entry.get("resets_at")), minutes)
        )
    # Weekly windows the server names itself, for the models a plan meters
    # separately. Additive, and only ever present when the server sends them.
    scoped = limits.get("model_scoped")
    if isinstance(scoped, list):
        for entry in scoped:
            if not isinstance(entry, dict):
                continue
            percent = _as_number(entry.get("utilization"))
            name = str(entry.get("display_name") or "").strip()
            if percent is None or not name:
                continue
            windows.append(
                UsageWindow(
                    tr("Weekly {name} limit", name=name),
                    percent,
                    _epoch_from_iso(entry.get("resets_at")),
                    10080.0,
                    scoped=True,
                )
            )
    return windows


def _money_words(minor: float, exponent: float, currency: object) -> str:
    """An amount in a currency's minor units, as "$1.50" or "1.50 CAD"."""
    places = max(0, min(int(exponent), 6))
    amount = f"{minor / 10**places:,.{places}f}"
    code = str(currency or "USD").strip().upper()
    return f"${amount}" if code == "USD" else f"{amount} {code}"


def _claude_balance_lines(payload: Optional[dict]) -> list[str]:
    """The usage credits a Claude plan can spend past its limits."""
    limits = payload.get("rate_limits") if isinstance(payload, dict) else None
    if not isinstance(limits, dict):
        return []
    said: list[str] = []
    spend = limits.get("spend")
    balance = spend.get("balance") if isinstance(spend, dict) else None
    if isinstance(balance, dict):
        amount = _as_number(balance.get("amount_minor"))
        exponent = _as_number(balance.get("exponent"))
        if amount is not None:
            said.append(
                tr(
                    "{amount} left",
                    amount=_money_words(
                        amount, 2 if exponent is None else exponent, balance.get("currency")
                    ),
                )
            )
    extra = limits.get("extra_usage")
    if isinstance(extra, dict):
        if not said and extra.get("disabled_reason") == "out_of_credits":
            said.append(tr("out of usage credits"))
        used = _as_number(extra.get("used_credits"))
        if extra.get("is_enabled") and used is not None:
            places = _as_number(extra.get("decimal_places"))
            places = 2 if places is None else places
            currency = extra.get("currency")
            spent = _money_words(used, places, currency)
            cap = _as_number(extra.get("monthly_limit"))
            said.append(
                tr("{amount} used this month", amount=spent)
                if cap is None
                else tr(
                    "{amount} used this month of a {limit} limit",
                    amount=spent,
                    limit=_money_words(cap, places, currency),
                )
            )
        elif not said and extra.get("is_enabled") is False:
            said.append(tr("usage credits are off for this account"))
    return [tr("Credit balance: {said}", said=", ".join(said))] if said else []


def _claude_usage_lines(binary: str, timeout: int) -> list[str]:
    import claude_fable

    payload = _claude_usage_payload(binary, timeout)
    windows = _claude_usage_windows(payload)
    label = tr("Weekly Fable limit")
    recent = claude_fable.weekly_window()
    if recent is not None and not any(window.label == label for window in windows):
        percent, resets = recent
        windows.append(UsageWindow(label, percent, resets, 10080.0))
    lines = _usage_lines(windows)
    if claude_fable.on_credits():
        lines.append(tr("Fable turns are using Claude usage credits."))
    return [*lines, *_claude_balance_lines(payload)]


def _claude_usage_reply(stdout: "IO[str]", request_id: str) -> Optional[dict]:
    """Read the stream until this control request is answered, or it ends."""
    for raw in stdout:
        try:
            event = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(event, dict) or event.get("type") != "control_response":
            continue
        response = event.get("response")
        if not isinstance(response, dict) or response.get("request_id") != request_id:
            continue
        if response.get("subtype") != "success":
            # A release that does not know this request says so rather than
            # answering it, and there is nothing to report.
            return None
        return response.get("response")
    return None


def _claude_usage_exchange(proc: "subprocess.Popen[str]") -> Optional[dict]:
    """Ask a running process for its usage, retrying while the fetch lands."""
    stdin, stdout = proc.stdin, proc.stdout
    if stdin is None or stdout is None:
        return None
    payload: Optional[dict] = None
    for attempt in range(_CLAUDE_USAGE_ATTEMPTS):
        request_id = uuid.uuid4().hex
        try:
            stdin.write(
                json.dumps(
                    {
                        "type": "control_request",
                        "request_id": request_id,
                        "request": {"subtype": "get_usage", "skip_behaviors": True},
                    }
                )
                + "\n"
            )
            stdin.flush()
        except (OSError, ValueError):
            return payload
        answer = _claude_usage_reply(stdout, request_id)
        if answer is None:
            return payload
        payload = answer
        if _claude_usage_windows(payload) or answer.get("rate_limits_available") is False:
            return payload
        if attempt + 1 < _CLAUDE_USAGE_ATTEMPTS:
            time.sleep(_CLAUDE_USAGE_RETRY_SECONDS)
    return payload


def _claude_usage_payload(binary: str, timeout: int) -> Optional[dict]:
    """Ask a short-lived Claude Code process what the plan windows look like.

    A process of its own rather than the tab's: the pooled one belongs to a
    conversation that may be mid-turn, and the report is asked for from the
    window's own thread. `--no-session-persistence` keeps the question out of
    the conversation list, where a session holding nothing but a control
    request would be offered as something to resume.

    `skip_behaviors` skips a scan of every transcript on this machine. That
    scan is what the CLI's own usage dialog draws its attribution from, and
    none of it is wanted here.
    """
    command = [
        binary,
        "-p",
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--verbose",
        "--no-session-persistence",
    ]
    try:
        proc = subprocess.Popen(
            command,
            cwd=str(Path.home()),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
            encoding="utf-8",
            errors="replace",
            env=subprocess_env(binary),
            **process_utils.own_group_kwargs(),
            **process_utils.no_window_kwargs(),
        )
    except (OSError, ValueError):
        return None
    # Reading a pipe has no deadline of its own, so the deadline is the
    # process: ending it is what turns a silent CLI into an end of stream
    # rather than a status dialog that never opens.
    watchdog = threading.Timer(
        max(1.0, float(timeout)), lambda: process_utils.end_process_group(proc)
    )
    watchdog.daemon = True
    watchdog.start()
    try:
        return _claude_usage_exchange(proc)
    finally:
        watchdog.cancel()
        process_utils.end_process_group(proc)
        # Ending the process does not hand its pipes back. /status can be asked
        # as often as somebody presses it, and two file handles a press is a
        # leak in an application that stays open all day.
        for pipe in (proc.stdin, proc.stdout):
            if pipe is not None:
                try:
                    pipe.close()
                except (OSError, ValueError):
                    pass
        try:
            proc.wait(timeout=5)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass


_CODEX_WINDOW_FIELDS = ("primary", "secondary")


def _codex_limit_label(minutes: Optional[float], field: str = "", name: str = "") -> str:
    """What to call a window of this length.

    Codex names its windows only by how long they are, and which of primary
    and secondary is the five-hour one differs by account: on a plan whose
    default limit is weekly, primary *is* the weekly window. So the length is
    what the line is named after, and the position is fallen back on only
    where the length is missing -- two windows of one limit both reported
    without a duration have nothing else left to tell them apart.
    """
    if minutes is None:
        if field == "primary":
            return tr("Primary {name} limit", name=name) if name else tr("Primary limit")
        if field == "secondary":
            return tr("Secondary {name} limit", name=name) if name else tr("Secondary limit")
        return tr("Usage {name} limit", name=name) if name else tr("Usage limit")
    length = int(minutes)
    if length == 300:
        return tr("Five-hour {name} limit", name=name) if name else tr("Five-hour limit")
    if length == 10080:
        return tr("Weekly {name} limit", name=name) if name else tr("Weekly limit")
    if length % 1440 == 0:
        days = length // 1440
        if name:
            return tr("{days}-day {name} limit", days=days, name=name)
        return tr("{days}-day limit", days=days)
    if length % 60 == 0:
        hours = length // 60
        if name:
            return tr("{hours}-hour {name} limit", hours=hours, name=name)
        return tr("{hours}-hour limit", hours=hours)
    if name:
        return tr("{minutes}-minute {name} limit", minutes=length, name=name)
    return tr("{minutes}-minute limit", minutes=length)


def _codex_limit_identity(group: dict) -> tuple:
    """What makes one snapshot the same metered limit as another.

    The figures themselves, rather than what the lines would be called: two
    genuinely different windows can end up under the same name -- a limit with
    no `limitName` and no `windowDurationMins` on either window is named twice
    over by its position alone -- and telling those apart by name would lose
    one of them.
    """
    parts = [str(group.get("limitName") or "").strip()]
    for field in _CODEX_WINDOW_FIELDS:
        entry = group.get(field)
        if not isinstance(entry, dict):
            parts.append("")
            continue
        parts.append(
            "/".join(
                str(_as_number(entry.get(key)))
                for key in ("usedPercent", "windowDurationMins", "resetsAt")
            )
        )
    return tuple(parts)


def _codex_usage_windows(result: object) -> list[UsageWindow]:
    """Read `account/rateLimits/read`. Anything not reported is left out."""
    if not isinstance(result, dict):
        return []
    groups: list[dict] = []
    # The per-limit map first: it is keyed by the metered limit's own id, and
    # it names the windows a plan meters for one model.
    identities: set[tuple] = set()
    by_limit = result.get("rateLimitsByLimitId")
    if isinstance(by_limit, dict):
        for entry in by_limit.values():
            if isinstance(entry, dict):
                groups.append(entry)
                identities.add(_codex_limit_identity(entry))
    # `rateLimits` is the account's default snapshot, which is one of the
    # limits above again under a different key rather than a window of its own.
    # It is added only where the map did not already carry the same figures.
    default = result.get("rateLimits")
    if isinstance(default, dict) and _codex_limit_identity(default) not in identities:
        groups.append(default)
    windows: list[UsageWindow] = []
    for group in groups:
        name = str(group.get("limitName") or "").strip()
        for field in _CODEX_WINDOW_FIELDS:
            entry = group.get(field)
            if not isinstance(entry, dict):
                continue
            percent = _as_number(entry.get("usedPercent"))
            if percent is None:
                continue
            minutes = _as_number(entry.get("windowDurationMins"))
            windows.append(
                UsageWindow(
                    _codex_limit_label(minutes, field, name),
                    percent,
                    _as_number(entry.get("resetsAt")),
                    minutes,
                    scoped=bool(name),
                )
            )
    return windows


def _codex_usage_handshake(server: "CodexServer") -> bool:
    """Introduce BlindPilot to a server started for this question alone."""
    sent = server.send(
        {
            "method": "initialize",
            "id": server.next_id(),
            "params": {
                "clientInfo": {
                    "name": "blindpilot",
                    "title": "BlindPilot",
                    "version": _app_version(),
                },
                "capabilities": {"experimentalApi": True},
            },
        }
    )
    return sent and server.send({"method": "initialized", "params": {}})


def _codex_server_request(server: "CodexServer", timeout: int, method: str, params: dict) -> object:
    """Ask one app-server one question and wait for the reply."""
    return _codex_server_answer(server, timeout, method, params)[0]


def _codex_server_answer(
    server: "CodexServer", timeout: int, method: str, params: dict
) -> tuple[object, str]:
    """One question's result, or None and why there is none."""
    inbox: queue.Queue[object] = queue.Queue()
    request_id = server.next_id()
    server.expect(request_id, inbox)
    try:
        if not server.send({"method": method, "id": request_id, "params": params}):
            return None, tr("Codex has closed")
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None, tr("Codex did not answer")
            try:
                message = inbox.get(timeout=remaining)
            except queue.Empty:
                return None, tr("Codex did not answer")
            if not isinstance(message, dict):
                return None, tr("Codex has closed")
            if message.get("id") != request_id:
                continue
            error = message.get("error")
            if isinstance(error, dict):
                return None, str(error.get("message") or tr("Codex refused"))
            return message.get("result"), ""
    finally:
        server.unexpect([request_id])


def _codex_rate_limits(server: "CodexServer", timeout: int) -> object:
    """Ask one app-server for the account's windows and wait for the reply."""
    return _codex_server_request(server, timeout, "account/rateLimits/read", {})


class CodexRefused(Exception):
    """Codex answered one request with an error, or not at all."""


class CodexAsk:
    """Several questions put to one app-server while it is held for them."""

    def __init__(self, server: "CodexServer"):
        self.server = server

    def __call__(self, method: str, params: dict, timeout: int = 15) -> dict:
        result, error = _codex_server_answer(self.server, timeout, method, params)
        if error:
            raise CodexRefused(error)
        return result if isinstance(result, dict) else {}

    def pages(self, method: str, params: dict, timeout: int = 15) -> list[dict]:
        """Every row of a paged list."""
        rows: list[dict] = []
        cursor: object = None
        # Bounded, so a server that repeats a cursor cannot hold the worker.
        for _page in range(50):
            asked = {**params, "cursor": cursor} if cursor else params
            result = self(method, asked, timeout)
            data = result.get("data")
            rows.extend(
                row for row in (data if isinstance(data, list) else []) if isinstance(row, dict)
            )
            cursor = result.get("nextCursor")
            if not cursor:
                break
        return rows


def codex_calls(
    work: Callable[[CodexAsk], object], account: Optional[PlanAccount], api_key: str = ""
) -> tuple[object, str]:
    """Run ``work`` against the app-server a conversation runs on: (result, why not).

    For requests that must reach one process in turn, such as a sign-in whose
    browser callback it listens for. The held process is used where there is
    one; otherwise one is started and stopped again.
    """
    key = codex_credits_pool_key(api_key) if api_key else codex_pool_key(account)
    shared = backend_pool.pool()
    server: Optional[CodexServer] = None
    with _CODEX_START_LOCK:
        held = shared.take(key)
        if held is not None:
            shared.keep(key, held)
            server = cast(CodexServer, held.handle)
            server.borrow()
    started: Optional[CodexServer] = None
    try:
        if server is None:
            started = _start_codex_server(plan_account=account, api_key=api_key)
            if not _codex_usage_handshake(started):
                return None, tr("Codex did not start")
        return work(CodexAsk(cast(CodexServer, server or started))), ""
    except (CodexRefused, OSError) as exc:
        return None, str(exc)
    finally:
        if server is not None:
            server.give_back()
        if started is not None:
            started.stop()


def codex_conversation_call(
    method: str, params: dict, account: Optional[PlanAccount], api_key: str = "", timeout: int = 15
) -> tuple[object, str]:
    """Ask the app-server one conversation runs on: (result, why not).

    Background terminals and a running goal live in that process, so the one
    already held is the only one worth asking; with none held, one is started,
    which still reads and changes a goal saved with the conversation.
    """
    key = codex_credits_pool_key(api_key) if api_key else codex_pool_key(account)
    shared = backend_pool.pool()
    server: Optional[CodexServer] = None
    with _CODEX_START_LOCK:
        held = shared.take(key)
        if held is not None:
            shared.keep(key, held)
            server = cast(CodexServer, held.handle)
            server.borrow()
    if server is not None:
        try:
            return _codex_server_answer(server, timeout, method, params)
        finally:
            server.give_back()
    if method.startswith("thread/backgroundTerminals/"):
        return {"data": []}, ""
    try:
        started = _start_codex_server(plan_account=account, api_key=api_key)
    except OSError as exc:
        return None, str(exc)
    try:
        if not _codex_usage_handshake(started):
            return None, tr("Codex did not start")
        return _codex_server_answer(started, timeout, method, params)
    finally:
        started.stop()


def codex_speed_tiers(model: str, account: Optional[PlanAccount]) -> dict[str, str]:
    """Each speed this model offers beyond Standard, by name, with its tier id."""
    result, _error = codex_conversation_call("model/list", {}, account)
    return _codex_speed_rows(result, model)


def _codex_speed_rows(result: object, model: str) -> dict[str, str]:
    """The tier ids by name in a `model/list` answer, for this model or the default."""
    rows = result.get("data") if isinstance(result, dict) else None
    rows = [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    chosen = next(
        (row for row in rows if (model in (row.get("id"), row.get("model")) if model else False)),
        None if model else next((row for row in rows if row.get("isDefault")), None),
    )
    tiers = chosen.get("serviceTiers") if chosen else None
    return {
        str(tier.get("name") or "").lower(): str(tier.get("id") or "")
        for tier in (tiers if isinstance(tiers, list) else [])
        if isinstance(tier, dict) and tier.get("name") and tier.get("id")
    }


# Conversations BlindPilot put in Codex's Plan mode, which they stay in until told otherwise.
CODEX_PLANNING: set[str] = set()
# Apps and plugins chosen for a message, as $name to what Codex calls them.
codex_mentions: dict[str, str] = {}
_codex_skill_lists: dict[str, dict[str, tuple[str, str]]] = {}
_CODEX_SKILL_MENTION = re.compile(r"(?<!\S)\$([\w:.-]+)")


def _codex_skill_rows(result: object) -> dict[str, tuple[str, str]]:
    """Enabled skills by name, with their description and path."""
    data = result.get("data") if isinstance(result, dict) else None
    found: dict[str, tuple[str, str]] = {}
    for entry in data if isinstance(data, list) else []:
        skills = entry.get("skills") if isinstance(entry, dict) else None
        for skill in skills if isinstance(skills, list) else []:
            if not isinstance(skill, dict) or skill.get("enabled") is not True:
                continue
            name, path = str(skill.get("name") or ""), str(skill.get("path") or "")
            if not name or not path:
                continue
            face = skill.get("interface")
            short = face.get("shortDescription") if isinstance(face, dict) else ""
            text = short or skill.get("shortDescription") or skill.get("description") or ""
            found.setdefault(name, (" ".join(str(text).split())[:120], path))
    return found


def codex_skills(cwd: Optional[str]) -> list[tuple[str, str]]:
    """(name, description) for each skill Codex offers in this folder."""
    params = {"cwds": [cwd], "forceReload": True} if cwd else {"forceReload": True}
    result, _error = codex_conversation_call("skills/list", params, codex_plan_account())
    found = _codex_skill_rows(result)
    if found:
        _codex_skill_lists[cwd or ""] = found
    return [(name, text) for name, (text, _path) in found.items()]


def codex_mentioned_skills(text: str, cwd: Optional[str]) -> tuple[tuple[str, str], ...]:
    """The skills a message names as $name, from the list last read for this folder.

    Codex resolves a name this has not read yet by itself, only more slowly.
    """
    known = _codex_skill_lists.get(cwd or "", {})
    names = dict.fromkeys(_CODEX_SKILL_MENTION.findall(text))
    return tuple((name, known[name][1]) for name in names if name in known) + tuple(
        (name, codex_mentions[name])
        for name in names
        if name in codex_mentions and name not in known
    )


def _codex_call(binary: str, timeout: int, method: str, params: dict) -> object:
    """Ask the Codex app-server one account question, sharing its process if held.

    The pooled process is used where one is running: it has been through the
    handshake already, several tabs may be mid-turn on it, and this question
    does not touch any of their conversations. It is borrowed for the length
    of the question so the reaper cannot stop it underneath. Where no
    process is held, one is started for the question and stopped again, the
    way every other part of this report is asked.

    Always asked of Codex's own login. Codex answers these from that login
    whatever provider its turns use, so a ChatGPT-plan account's token would be
    renewed for nothing, and a signed-out one would hide the answer.
    """
    key = codex_pool_key(None)
    shared = backend_pool.pool()
    server: Optional[CodexServer] = None
    with _CODEX_START_LOCK:
        held = shared.take(key)
        if held is not None:
            shared.keep(key, held)
            server = cast(CodexServer, held.handle)
            server.borrow()
    if server is not None:
        try:
            return _codex_server_request(server, timeout, method, params)
        finally:
            server.give_back()
    try:
        started = _start_codex_server(binary)
    except OSError:
        return None
    try:
        if not _codex_usage_handshake(started):
            return None
        return _codex_server_request(started, timeout, method, params)
    finally:
        started.stop()


def _codex_usage_result(binary: str, timeout: int) -> object:
    """Ask Codex for the account's windows, sharing the app-server if there is one."""
    return _codex_call(binary, timeout, "account/rateLimits/read", {})


def _codex_banked_credits(result: object) -> list[dict]:
    """The banked rate-limit reset credits in a `rateLimits/read` answer.

    OpenAI grants these one-time resets to selected accounts; they sit
    unused until spent, each with its own expiry. Only the count is
    authoritative -- the detail rows can be capped -- so callers read the
    count beside this list rather than trusting its length.
    """
    if not isinstance(result, dict):
        return []
    banked = result.get("rateLimitResetCredits")
    if not isinstance(banked, dict):
        return []
    rows = banked.get("credits")
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _codex_banked_count(result: object) -> int:
    """How many banked resets are available, or zero where the answer is silent."""
    if not isinstance(result, dict):
        return 0
    banked = result.get("rateLimitResetCredits")
    if not isinstance(banked, dict):
        return 0
    count = _as_number(banked.get("availableCount"))
    return int(count) if count is not None else len(_codex_banked_credits(result))


def _codex_banked_lines(result: object) -> list[str]:
    """The banked resets as /status lines, or nothing where there are none.

    No line is written for an account the backend never granted one to:
    a count of zero is the normal state, not news worth a line on every
    report.
    """
    count = _codex_banked_count(result)
    if count <= 0:
        return []
    lines = [tr("Banked resets: {count} available. Type /usage reset to spend one.", count=count)]
    for row in _codex_banked_credits(result):
        expires = _as_number(row.get("expiresAt"))
        granted = _as_number(row.get("grantedAt"))
        title = str(row.get("title") or "").strip()
        pieces = []
        if granted is not None:
            pieces.append(tr("granted {when}", when=_reset_or_granted(granted)))
        if expires is not None:
            pieces.append(tr("expires {when}", when=_reset_or_granted(expires)))
        if pieces:
            lines.append(f"- {title + ' ' if title else ''}{', '.join(pieces)}")
    return lines


def _reset_or_granted(epoch: float) -> str:
    try:
        when = datetime.datetime.fromtimestamp(epoch).astimezone()
    except (OverflowError, OSError, ValueError):
        return ""
    return when.strftime("%a %d %b %Y %H:%M")


def _codex_balance_lines(result: object) -> list[str]:
    """The credits a ChatGPT plan can spend past its limits.

    The account's own snapshot carries them, and the per-limit map repeats
    them. The balance arrives as a string.
    """
    if not isinstance(result, dict):
        return []
    by_limit = result.get("rateLimitsByLimitId")
    groups = [result.get("rateLimits"), *(by_limit.values() if isinstance(by_limit, dict) else ())]
    for group in groups:
        extra = group.get("credits") if isinstance(group, dict) else None
        if not isinstance(extra, dict):
            continue
        if extra.get("unlimited") is True:
            return [tr("Credit balance: unlimited")]
        try:
            amount = float(str(extra.get("balance")))
        except ValueError:
            if extra.get("hasCredits") is False:
                return [tr("Credit balance: no credits")]
            continue
        if amount == 1:
            return [tr("Credit balance: 1 credit left")]
        return [tr("Credit balance: {credits} credits left", credits=f"{amount:,.10g}")]
    return []


def _codex_usage_lines(binary: str, timeout: int) -> list[str]:
    """Windows, the banked resets, then the balance, from one `rateLimits/read`."""
    result = _codex_usage_result(binary, timeout)
    windows = _usage_lines(_codex_usage_windows(result))
    if windows and codex_plan_account() is not None:
        windows.append(tr("These limits are for the ChatGPT account Codex itself is signed in to."))
    return [
        *windows,
        *_codex_banked_lines(result),
        *_codex_balance_lines(result),
        *(_codex_activity_lines(_codex_activity_result(binary, timeout)) if result else []),
    ]


def _codex_activity_result(binary: str, timeout: int) -> object:
    """Ask Codex how many tokens this account has used, and on which days."""
    return _codex_call(binary, timeout, "account/usage/read", {})


def _codex_activity_lines(payload: object) -> list[str]:
    """Spoken token-activity lines from an `account/usage/read` payload.

    Anything the payload does not report -- a null summary field, a day with
    no bucket -- is left out rather than spoken as zero.
    """
    if not isinstance(payload, dict):
        return []
    summary = payload.get("summary")
    if not isinstance(summary, dict):
        summary = {}
    buckets: list[tuple[datetime.date, float]] = []
    raw_buckets = payload.get("dailyUsageBuckets")
    if isinstance(raw_buckets, list):
        for row in raw_buckets:
            if not isinstance(row, dict):
                continue
            tokens = _as_number(row.get("tokens"))
            start = row.get("startDate")
            if tokens is None or not isinstance(start, str):
                continue
            try:
                day = datetime.date.fromisoformat(start.strip())
            except ValueError:
                continue
            buckets.append((day, tokens))
    today = datetime.date.today()
    lines: list[str] = []
    today_tokens = next((tokens for day, tokens in buckets if day == today), None)
    if today_tokens is not None:
        lines.append(tr("Tokens today: {today_tokens}", today_tokens=f"{int(today_tokens):,}"))
    week = [tokens for day, tokens in buckets if today - datetime.timedelta(days=6) <= day <= today]
    if week:
        lines.append(tr("Tokens, last 7 days: {tokens}", tokens=f"{int(sum(week)):,}"))
    lifetime = _as_number(summary.get("lifetimeTokens"))
    if lifetime is not None:
        lines.append(tr("Tokens, lifetime: {lifetime}", lifetime=f"{int(lifetime):,}"))
    if buckets:
        day, tokens = max(buckets, key=lambda item: item[1])
        lines.append(
            tr(
                "Busiest day: {day}, {tokens} tokens",
                day=day.isoformat(),
                tokens=f"{int(tokens):,}",
            )
        )
    else:
        # No dated buckets: the summary's own peak is all that can be said.
        peak = _as_number(summary.get("peakDailyTokens"))
        if peak is not None:
            lines.append(tr("Busiest day: {peak} tokens", peak=f"{int(peak):,}"))
    return lines


def codex_consume_banked_reset(
    binary: str, timeout: int, credit_id: str = "", idempotency_key: str = ""
) -> str:
    """Spend one banked Codex reset. Returns the app-server's outcome word.

    An empty ``credit_id`` lets the server pick the next available credit.
    The idempotency key must be a fresh UUID per logical redemption:
    reusing it on a retry reports the same redemption instead of spending
    a second reset.
    """
    params: dict = {}
    if credit_id:
        params["creditId"] = credit_id
    params["idempotencyKey"] = idempotency_key or str(uuid.uuid4())
    result = _codex_call(binary, timeout, "account/rateLimitResetCredit/consume", params)
    if not isinstance(result, dict):
        return ""
    return str(result.get("outcome") or "").strip()


def backend_limit_state(backend: str, binary: str, timeout: int = 20) -> dict:
    """The windows and banked credits for wait-and-resume, read off-thread.

    Only Claude Code and Codex meter a subscription of their own. Anything
    else answers with no windows, and a backend that could not be asked
    answers with no windows too, so the caller can tell "no limit to wait
    for" from a limit whose reset time it does not know.
    """
    backend = normalize_backend(backend)
    if backend == BACKEND_CLAUDE:
        payload = _claude_usage_payload(binary, timeout)
        return {
            "windows": _claude_usage_windows(payload),
            "banked_count": 0,
            "credits": [],
        }
    if backend == BACKEND_CODEX:
        result = _codex_usage_result(binary, timeout)
        return {
            "windows": _codex_usage_windows(result),
            "banked_count": _codex_banked_count(result),
            "credits": _codex_banked_credits(result),
            "failed": result is None,
        }
    return {"windows": [], "banked_count": 0, "credits": []}


# The address FreeBuff's CLI compiles in, overridable by the same environment
# variable the CLI reads, for anyone pointed at another deployment.
_FREEBUFF_APP_URL = "https://www.codebuff.com"
# What an account has left. 0.2.39 counts Freebucks and reports them with the
# session; the older /api/v1/usage is gone (404 on 2026-12-25).
_FREEBUFF_SESSION_PATH = "/api/v1/freebuff/session"
_FREEBUFF_MODELS_PATH = "/api/v1/freebuff/models"


def _freebuff_app_url() -> str:
    return (os.environ.get("NEXT_PUBLIC_CODEBUFF_APP_URL", "").strip() or _FREEBUFF_APP_URL).rstrip(
        "/"
    )


def _freebuff_get(path: str, timeout: int) -> Optional[dict]:
    """Read one of FreeBuff's own account addresses, or None.

    Signed out there is nothing to ask with, and asking anyway would be a
    request that can only come back rejected.
    """
    import urllib.error
    import urllib.request

    account = _freebuff_account()
    if account is None or not _freebuff_signed_in(account):
        return None
    request = urllib.request.Request(
        _freebuff_app_url() + path,
        headers={
            "Authorization": f"Bearer {account['authToken']}",
            "User-Agent": f"BlindPilot/{_app_version()}",
        },
    )
    try:
        # The packaged trust store, not OpenSSL's guess: a frozen
        # build's empty store would fail this call like any other.
        from certificates import open_url

        with open_url(request, timeout=max(1, min(timeout, 10))) as response:
            payload = json.loads(response.read().decode("utf-8", "replace"))
    except (OSError, ValueError, urllib.error.HTTPError):
        return None
    return payload if isinstance(payload, dict) else None


def _freebuff_usage_payload(timeout: int) -> Optional[dict]:
    """What this account has left to spend."""
    return _freebuff_get(_FREEBUFF_SESSION_PATH, timeout)


def _freebuff_usage_windows(payload: Optional[dict]) -> list[UsageWindow]:
    """Read the Freebucks: today's allowance first, then the wallet behind it."""
    bucks = payload.get("freebucks") if isinstance(payload, dict) else None
    if not isinstance(bucks, dict):
        return []
    found: list[UsageWindow] = []
    daily = bucks.get("daily")
    if isinstance(daily, dict):
        limit = _as_number(daily.get("limit"))
        left = _as_number(daily.get("remaining"))
        if limit is not None and left is not None:
            found.append(
                UsageWindow(
                    tr("Freebucks today"),
                    (limit - left) / limit * 100.0 if limit > 0 else None,
                    _epoch_from_iso(daily.get("resetAt")),
                    1440.0,
                    detail=tr("{left} of {limit} left", left=f"{left:,.0f}", limit=f"{limit:,.0f}"),
                )
            )
    wallet = bucks.get("wallet")
    saved = _as_number(wallet.get("balance")) if isinstance(wallet, dict) else None
    if saved is not None:
        found.append(
            UsageWindow(
                tr("Freebucks wallet"),
                minutes=43200.0,
                detail=tr("{amount} left", amount=f"{saved:,.0f}"),
            )
        )
    return found


# What Hermes writes against a credential once it has stopped taking work. Any
# other value is a credential that is still spending, and a pool that is all
# still spending has nothing to report.
_HERMES_SPENT_STATUSES = ("exhausted", "rate_limited", "cooldown", "disabled")


def _hermes_limit_words(credential: dict) -> str:
    """Why this credential stopped, in words rather than the provider's code.

    A rate limit and an empty wallet both stop a credential, and they are not
    the same news: one comes back on its own and the other does not.
    """
    reason = str(credential.get("last_error_reason") or "").strip()
    lowered = reason.lower()
    code = _as_number(credential.get("last_error_code"))
    if code == 429 or "rate" in lowered or "usage_limit" in lowered or "quota" in lowered:
        return tr("rate limit reached")
    if "credit" in lowered or "balance" in lowered or "billing" in lowered or "payment" in lowered:
        return tr("out of credits")
    return tr("unavailable ({reason})", reason=reason) if reason else tr("unavailable")


def _hermes_usage_windows(payload: Optional[dict]) -> list[UsageWindow]:
    """Read Hermes' credential pool for the ones it has stopped spending.

    Hermes runs on a pool rather than on one account, and a pool has no single
    figure to be a percentage of. What it does know is which credentials are
    spent and, where the provider said so, when each may be used again -- so
    that is what is reported, and a pool with nothing spent reports nothing.
    """
    if not isinstance(payload, dict):
        return []
    pool = payload.get("credential_pool")
    if not isinstance(pool, dict):
        return []
    windows: list[UsageWindow] = []
    for provider, credentials in sorted(pool.items()):
        if not isinstance(credentials, list):
            continue
        for credential in credentials:
            if not isinstance(credential, dict):
                continue
            status = str(credential.get("last_status") or "").strip().lower()
            if status not in _HERMES_SPENT_STATUSES:
                continue
            label = str(credential.get("label") or "").strip()
            named = f"{provider} ({label})" if label and label != provider else str(provider)
            # "Provider" in front of it, because these sit under the account
            # lines in the report and a bare credential name there reads as a
            # heading rather than as a limit that has been reached.
            name = tr("Provider {named}", named=named)
            windows.append(
                UsageWindow(
                    name,
                    None,
                    _as_number(credential.get("last_error_reset_at")),
                    detail=_hermes_limit_words(credential),
                )
            )
    return windows


def _hermes_pool_payload() -> Optional[dict]:
    """The pool file Hermes keeps its credential outcomes in.

    Read off disk rather than asked of the CLI: `hermes auth list` prints this
    same state, but starting Hermes to print it costs seconds the status report
    should not spend. A Hermes reached over the network keeps its own pool on
    its own machine, and this file is the local one -- the same caveat the
    settings entry for Hermes' config carries.
    """
    try:
        payload = json.loads((_hermes_home() / "auth.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _hermes_usage_payload(binary: str, timeout: int) -> Optional[dict]:
    """`hermes usage --json`: the account behind the provider Hermes is set to use."""
    code, text = _probe_backend(binary, ["usage", "--json"], max(timeout, 30))
    start = text.find("{")
    if code != 0 or start < 0:
        return None
    try:
        payload, _end = json.JSONDecoder().raw_decode(text[start:])
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


def _hermes_balance_lines(payload: Optional[dict]) -> list[str]:
    """The money lines of that report: OpenRouter, Nous and Codex credits."""
    details = payload.get("details") if isinstance(payload, dict) else None
    if not isinstance(details, list):
        return []
    provider = str((payload or {}).get("provider") or "").strip()
    name = (
        tr("Credit balance ({provider})", provider=provider) if provider else tr("Credit balance")
    )
    said = []
    for detail in details:
        text = str(detail).strip()
        lowered = text.casefold()
        if ":" in text and any(word in lowered for word in ("balance", "credits", "usable")):
            said.append(text.removeprefix("Credits balance:").strip())
    return [f"{name}: {', '.join(said)}"] if said else []


def _hermes_usage_lines(binary: str, timeout: int) -> list[str]:
    return [
        *_usage_lines(_hermes_usage_windows(_hermes_pool_payload())),
        *_hermes_balance_lines(_hermes_usage_payload(binary, timeout)),
    ]


# Where a person can look when the backend itself reports no balance.
_BALANCE_PAGES = {
    BACKEND_CLAUDE: "https://claude.ai/settings/usage",
    BACKEND_CODEX: "https://chatgpt.com/settings/usage",
    BACKEND_OPENCODE: "https://opencode.ai/console",
    BACKEND_COMMANDCODE: "https://commandcode.ai/usage",
    BACKEND_COPILOT: "https://github.com/settings/billing",
}


def _with_balance(backend: str, lines: list[str]) -> list[str]:
    """Lines that always say something about the credit balance."""
    if any(line.startswith(tr("Credit balance")) for line in lines):
        return lines
    page = _BALANCE_PAGES.get(backend)
    label = backend_label(backend)
    if page:
        said = tr("Credit balance: not reported by {backend}. See {page}", backend=label, page=page)
    else:
        said = tr("Credit balance: not reported by {backend}", backend=label)
    return [*lines, said]


def backend_usage_lines(backend: str, binary: str, timeout: int = 20) -> list[str]:
    """How much of this account's metered allowance is left, as report lines.

    Empty for opencode, which meters nothing of its own, and empty for an
    account whose backend reports no limits: there is nothing truthful to say
    about a limit the backend has not named, and a line saying so would be one
    more thing to arrow past on every other account.
    """
    return _adapter(backend).usage_lines(binary, timeout)


def _hermes_account_lines() -> list[str]:
    """Hermes signs in to a pool of providers, and the pool file is the answer.

    Its `hermes status` does print this, among four screens of everything else
    it knows, and starting Hermes to read it costs seconds. What signing in
    means here is also not one account: Hermes holds a credential per provider
    and moves between them, so what the report names is the provider it is set
    to use and the ones it could fall back to.
    """
    payload = _hermes_pool_payload()
    pool = payload.get("credential_pool") if isinstance(payload, dict) else None
    providers = sorted(
        str(name)
        for name, credentials in (pool or {}).items()
        if isinstance(credentials, list) and credentials
    )
    if not providers:
        return [tr("Signed in: no"), tr("Connected providers: none")]
    lines = [
        tr("Signed in: yes"),
        tr("Connected providers: {providers}", providers=", ".join(providers)),
    ]
    active = str((payload or {}).get("active_provider") or "").strip()
    if active:
        lines.insert(1, tr("Provider in use: {active}", active=active))
    return lines


def _muse_usage_payload() -> object:
    """The usage one of this app's Muse turns last observed, behind the same
    indirection the other Muse answers use so the suite can patch it."""
    from muse_backend import muse_usage_payload

    return muse_usage_payload()


def _muse_usage_windows(payload: object) -> list[UsageWindow]:
    """Read ``usage/read``: a current window and a rolling weekly block.

    Both carry the provider's verbatim used percent with the reset stamp in
    epoch milliseconds; the weekly block has no duration of its own.
    """
    if not isinstance(payload, dict):
        return []
    windows: list[UsageWindow] = []
    for field, fallback in (("window", tr("Session limit")), ("weekly", tr("Weekly limit"))):
        entry = payload.get(field)
        if not isinstance(entry, dict):
            continue
        percent = _as_number(entry.get("usedPercent"))
        if percent is None:
            continue
        resets_at = _as_number(entry.get("resetsAtMs"))
        minutes = _as_number(entry.get("windowDurationMins"))
        windows.append(
            UsageWindow(
                _codex_limit_label(minutes) if minutes is not None else fallback,
                percent,
                resets_at / 1000 if resets_at is not None else None,
                minutes,
            )
        )
    return windows


def _muse_account_lines() -> list[str]:
    """Muse signs in with one Meta account, and what it stored is the answer.

    Muse has no auth-status subcommand, so the credential file is read the
    way FreeBuff's is. The reading itself lives in muse_backend.
    """
    from muse_backend import muse_account_lines

    return muse_account_lines()


def backend_status(backend: str, timeout: int = 20) -> str:
    """What the chosen backend can say about itself, as lines of plain text.

    This is what ``/status`` reports, and every backend answers it. None of
    them answers it themselves in the headless mode BlindPilot drives them in:
    Claude Code's own ``/status`` is interactive-only and replies "/status
    isn't available in this environment" when it is sent as a message, and
    Codex, FreeBuff and opencode have no status command at all, and Hermes'
    prints four screens of everything it knows. So each one is asked in the way
    it can actually answer — a CLI subcommand where there is one, the
    credentials it stored where there is not — and the answers are written the
    same way, so the report reads the same whichever backend is selected.
    """
    backend = normalize_backend(backend)
    lines = [tr("Backend: {backend}", backend=backend_label(backend))]
    binary = find_backend_cli(backend)
    if not binary:
        lines.append(tr("Command line: not installed"))
        return "\n".join(lines)
    lines.append(tr("Command line: {binary}", binary=binary))
    if backend == BACKEND_MUSE:
        # Asked through muse.cmd on Windows so the launcher's hourly update
        # check keeps running; see muse_backend.muse_version.
        version = _muse_version_probe()
        if version:
            lines.append(tr("Version: {version}", version=version.splitlines()[0].strip()))
    else:
        _code, version = _probe_backend(binary, ["--version"], min(timeout, 20))
        if version:
            lines.append(tr("Version: {version}", version=version.splitlines()[0].strip()))
    account = _adapter(backend).account_lines(binary, timeout)
    lines.extend(account)
    usage = backend_usage_lines(backend, binary, timeout)
    lines.extend(usage if tr("Signed in: no") in account else _with_balance(backend, usage))
    return "\n".join(lines)


# A macOS application launched from Finder or the Dock inherits launchd's PATH
# — /usr/bin:/bin:/usr/sbin:/sbin — and nothing else. Every provider CLI
# installed by npm or Homebrew is a `#!/usr/bin/env node` shim, so a child
# started with that PATH dies on "env: node: No such file or directory" before
# it prints anything a person could act on. Asking the login shell what PATH it
# would have given is the only way to recover the directories the user actually
# installed into. It costs a shell start-up, so it is asked once.
_login_shell_path: Optional[list[str]] = None
_LOGIN_SHELL_PATH_LOCK = threading.Lock()


def login_shell_path_dirs() -> list[str]:
    """The PATH a terminal would have, for handing to children (POSIX only)."""
    global _login_shell_path
    with _LOGIN_SHELL_PATH_LOCK:
        if _login_shell_path is not None:
            return list(_login_shell_path)
        dirs: list[str] = []
        shell = os.environ.get("SHELL")
        if platform.system() != "Windows" and shell and os.path.isfile(shell):
            try:
                proc = subprocess.run(
                    [shell, "-l", "-c", "printf '%s\\n' \"$PATH\""],
                    capture_output=True,
                    text=True,
                    timeout=8,
                )
                if proc.returncode == 0:
                    dirs = [
                        entry for entry in proc.stdout.strip().split(os.pathsep) if entry.strip()
                    ]
            # A login shell runs the user's own startup files and can fail in
            # ways nothing here can predict. This is a best-effort addition to
            # a PATH that already works for most installs, so a shell that
            # misbehaves costs the addition and nothing else.
            except Exception:
                dirs = []
        _login_shell_path = dirs
        return list(dirs)


class SettingsFile(NamedTuple):
    """One file that configures one backend, and how to describe it.

    `scope` and `note` are both spoken. They are not decoration: the two
    project-level Claude Code files differ only in whether the repository
    carries them, and opening the wrong one silently is how somebody's personal
    settings end up committed to a repository that is not theirs.
    """

    backend: str
    scope: str
    path: Path
    note: str

    @property
    def exists(self) -> bool:
        try:
            return self.path.is_file()
        except OSError:
            return False


def _codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))


def _hermes_home() -> Path:
    """Where Hermes keeps its configuration, honouring its own override.

    `HERMES_HOME` is how one machine runs several Hermes profiles side by side,
    so reading it is the difference between naming the file somebody is actually
    using and naming a default they abandoned.
    """
    # One rule for the whole app. hermes_backend strips and expands the
    # override; resolving it a second way here meant auth.json and config.yaml
    # were read from a different directory than the CLI and the history reader
    # used whenever HERMES_HOME held a tilde.
    from hermes_backend import hermes_home

    return hermes_home()


def settings_files(cwd: Optional[str] = None) -> list[SettingsFile]:
    """Every settings file BlindPilot knows how to point somebody at.

    Listing them creates nothing. These belong to the CLIs, which write their
    own on first run, and a file invented at a path BlindPilot guessed would
    be worse than no file: it would do nothing while looking like it did.

    Locations are the ones each CLI documents. opencode also reads
    `.opencode/opencode.json` inside a project, and Claude Code reads an
    enterprise policy file above all of these that is not an individual's to
    edit, so neither is offered here.
    """
    home = Path.home()
    project = Path(cwd).expanduser() if cwd else None
    entries = [
        SettingsFile(
            BACKEND_CLAUDE,
            tr("global"),
            home / ".claude" / "settings.json",
            tr("Applies to every project on this machine."),
        ),
        SettingsFile(
            BACKEND_CODEX,
            tr("global"),
            _codex_home() / "config.toml",
            tr("Applies to every project. TOML rather than JSON."),
        ),
        SettingsFile(
            BACKEND_FREEBUFF,
            tr("global"),
            home / ".config" / "manicode" / "settings.json",
            tr("Applies to every project. BlindPilot keeps your model choice here."),
        ),
        SettingsFile(
            BACKEND_OPENCODE,
            tr("global"),
            home / ".config" / "opencode" / "opencode.json",
            tr("Applies to every project."),
        ),
        SettingsFile(
            BACKEND_HERMES,
            tr("global"),
            _hermes_home() / "config.yaml",
            tr(
                "Applies to every project. YAML rather than JSON, and it belongs to "
                "the Hermes this backend talks to: a Hermes reached over the network "
                "reads the file on that machine, not this one."
            ),
        ),
        SettingsFile(
            BACKEND_MUSE,
            tr("global"),
            home / ".config" / "muse" / "settings.json",
            tr("Muse's global settings: MCP servers and workspace trust."),
        ),
        SettingsFile(
            BACKEND_MUSEAI,
            tr("global"),
            home / ".config" / "muse-cli" / "config.json",
            tr(
                "muse-cli's own settings: which muse.ai machine it talks to. The "
                "sign-in cookies sit beside it in cookies.txt. muse.ai's own "
                "settings live on its machine and are changed in the muse.ai app."
            ),
        ),
        SettingsFile(
            BACKEND_COMMANDCODE,
            tr("global"),
            home / ".commandcode" / "config.json",
            tr("Applies to every project. Holds the chosen model, provider, and reasoning effort."),
        ),
        SettingsFile(
            BACKEND_GEMINI,
            tr("global"),
            home / ".gemini" / "settings.json",
            tr(
                "Applies to every project. Holds Gemini CLI's model, sign-in method, and tool rules."
            ),
        ),
        SettingsFile(
            BACKEND_ANTIGRAVITY,
            tr("global"),
            home / ".gemini" / "antigravity-cli" / "settings.json",
            tr(
                "Applies to every project. permissions.allow lists the commands agy may run "
                "unasked in a turn that is not bypassing permissions."
            ),
        ),
        SettingsFile(
            BACKEND_COPILOT,
            tr("global"),
            home / ".copilot" / "settings.json",
            tr(
                "Applies to every project. Holds Copilot CLI's model and its allowed web addresses."
            ),
        ),
        SettingsFile(
            BACKEND_COPILOT,
            tr("global"),
            home / ".copilot" / "mcp-config.json",
            tr("Applies to every project. The MCP servers Copilot CLI starts."),
        ),
    ]
    if project is not None:
        entries += [
            SettingsFile(
                BACKEND_CLAUDE,
                tr("this folder"),
                project / ".claude" / "settings.json",
                tr("Shared: committed to this repository, so anyone who has it gets these."),
            ),
            SettingsFile(
                BACKEND_CLAUDE,
                tr("this folder, personal"),
                project / ".claude" / "settings.local.json",
                tr("Yours alone: normally ignored by git, so it stays on this machine."),
            ),
            SettingsFile(
                BACKEND_OPENCODE,
                tr("this folder"),
                project / "opencode.json",
                tr("Applies in this folder, and can pin a model or turn providers off."),
            ),
            SettingsFile(
                BACKEND_MUSE,
                tr("this folder"),
                project / "AGENTS.md",
                tr(
                    "Shared: the project rules Muse reads in this folder, written by "
                    "`muse init` and committed to this repository."
                ),
            ),
            SettingsFile(
                BACKEND_COMMANDCODE,
                tr("this folder"),
                project / ".commandcode" / "settings.json",
                tr(
                    "Shared: committed to this repository, so anyone who has it gets "
                    "these permission rules and default mode."
                ),
            ),
            SettingsFile(
                BACKEND_COMMANDCODE,
                tr("this folder, personal"),
                project / ".commandcode" / "settings.local.json",
                tr("Yours alone: normally ignored by git, so it stays on this machine."),
            ),
            SettingsFile(
                BACKEND_GEMINI,
                tr("this folder"),
                project / ".gemini" / "settings.json",
                tr("Shared: committed to this repository, and overrides your own settings here."),
            ),
        ]
    return entries


def subprocess_env(binary: str) -> dict[str, str]:
    """The environment every provider CLI must be started with.

    The CLI's own directory goes first — an npm or Homebrew shim finds its
    sibling `node` that way — and the login shell's PATH is appended behind
    whatever this process already has, so a Node installed somewhere else
    entirely (nvm, Volta, asdf) is still reachable without displacing a
    runtime BlindPilot manages itself.
    """
    env = os.environ.copy()
    if Path(binary).stem.casefold() == "muse-cli":
        root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
        patch = str(root / "museai_cli_patch")
        env["PYTHONPATH"] = os.pathsep.join(filter(None, (patch, env.get("PYTHONPATH", ""))))
    # Even --version/--list-models can start Command Code's detached updater.
    # Keep updates in BlindPilot's logged, hidden npm installer, including
    # when a backend launches Command Code as a child of its own.
    env["COMMANDCODE_SKIP_UPDATES"] = "1"
    entries = [entry for entry in env.get("PATH", "").split(os.pathsep) if entry.strip()]
    known = set(entries)
    directory = os.path.dirname(binary)
    if directory and directory not in known:
        entries.insert(0, directory)
        known.add(directory)
    for entry in login_shell_path_dirs():
        if entry not in known:
            entries.append(entry)
            known.add(entry)
    env["PATH"] = os.pathsep.join(entries)
    if platform.system() == "Windows":
        # Every CLI is started with `cwd` set to the user's project folder, and
        # CLIs shell out constantly - git, node, npm, sh. Windows has
        # historically searched the current directory for those, and the
        # project folder is usually a repository somebody cloned in order to
        # ask an agent about it, not code they wrote. A `git.exe` committed to
        # it should not be what runs when the agent asks for git.
        #
        # This is the documented way off that search path, read by
        # NeedCurrentDirectoryForExePathW, and it is inherited - so it covers
        # the CLI and everything the CLI goes on to start.
        env["NoDefaultCurrentDirectoryInExePath"] = "1"
    return env


def _codex_app_server_binary(binary: str) -> str:
    """Prefer Codex's native executable over an npm wrapper on Windows.

    Terminating an npm ``.cmd`` launcher does not terminate its native child,
    which leaves the app-server writer lock attached to the thread. Launching
    the packaged executable directly makes the process BlindPilot holds the
    app-server itself; its own children are the tree kill's business.
    """
    if platform.system() != "Windows" or Path(binary).suffix.casefold() == ".exe":
        return binary
    # The platform package is an optional dependency of @openai/codex, and
    # npm installs those hoisted: a sibling of the codex package inside the
    # shared @openai folder, not nested under the package itself. A nested
    # copy appears only when npm could not hoist, so look there first (that
    # is also the copy Node's own resolution finds first) and fall back to
    # the hoisted one. Finding neither leaves the .cmd wrapper, which
    # CreateProcess cannot run at all: Popen raises WinError 5.
    package_root = Path(binary).parent / "node_modules" / "@openai" / "codex"
    hoisted_root = Path(binary).parent / "node_modules" / "@openai"
    candidates: list[Path] = []
    for root in (package_root / "node_modules" / "@openai", hoisted_root):
        try:
            candidates = sorted(root.glob("codex-win32-*/vendor/**/bin/codex.exe"))
        except OSError:
            candidates = []
        if candidates:
            break
    return str(candidates[0]) if candidates else binary


def _codex_model_payload(binary: str, cwd: Optional[str], extra: Sequence[str]) -> object:
    """Run one form of `codex debug models` and decode its JSON, or None.

    ``extra`` is what tells the two apart: empty is the refreshing form, and
    ``--bundled`` is the copy compiled into the installed binary. A failure of
    either - offline, a timeout, output that is no longer JSON - is reported as
    None rather than raising, so the caller can try the other.
    """
    try:
        result = subprocess.run(
            [_codex_app_server_binary(binary), "debug", "models", *extra],
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            env=subprocess_env(binary),
            **process_utils.no_window_kwargs(),
        )
        return json.loads(result.stdout) if result.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None


def _codex_catalog(payload: object) -> tuple[list[str], list[str], dict[str, list[str]]]:
    """(models, efforts, per-model efforts) out of a `debug models` payload.

    Only the models Codex's own picker shows are kept. The catalog also carries
    entries marked ``visibility: "hide"`` - models being retired, and internal
    ones like codex-auto-review - and offering one means choosing it, waiting on
    a model the service refuses, and losing the message.
    """
    models: list[str] = []
    efforts: list[str] = []
    per_model: dict[str, list[str]] = {}
    entries = payload if isinstance(payload, list) else None
    if entries is None and isinstance(payload, dict):
        entries = payload.get("models", [])
    if not isinstance(entries, list):
        return models, efforts, per_model
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("visibility", "list") != "list":
            continue
        model = entry.get("slug") or entry.get("id") or entry.get("model")
        if isinstance(model, str) and model and model not in models:
            models.append(model)
        supported = entry.get("supported_reasoning_levels") or []
        own: list[str] = []
        if isinstance(supported, list):
            for level in supported:
                effort = level.get("effort") if isinstance(level, dict) else level
                if isinstance(effort, str) and effort and effort not in efforts:
                    efforts.append(effort)
                if isinstance(effort, str) and effort and effort not in own:
                    own.append(effort)
        if isinstance(model, str) and model and own:
            per_model[model] = own
    return models, efforts, per_model


def codex_model_options(
    cwd: Optional[str] = None,
) -> tuple[list[str], list[str], str, str, str]:
    """Read Codex's live model catalog and configured defaults.

    `debug models` refreshes the catalog from the service before dumping it, so
    a model the service has retired drops out and a new one appears without
    waiting for the next Codex release. `--bundled` skips that refresh and dumps
    only the copy compiled into the installed binary, which is how a removed
    model used to stay on offer until the CLI itself was updated; it is kept as
    the fallback for a machine that cannot reach the service.
    """
    models, efforts, _current, _effort, error, _per_model = codex_model_options_full(cwd)
    return models, efforts, _current, _effort, error


def codex_model_options_full(
    cwd: Optional[str] = None,
) -> tuple[list[str], list[str], str, str, str, dict[str, list[str]]]:
    """`codex_model_options`, plus each model's own effort levels."""
    binary = find_backend_cli(BACKEND_CODEX)
    efforts: list[str] = []
    if not binary:
        return [], efforts, "", "", tr("Codex was not found."), {}

    stale = False
    per_model: dict[str, list[str]] = {}
    models, efforts, per_model = _codex_catalog(_codex_model_payload(binary, cwd, ()))
    if not models:
        models, fallback_efforts, fallback_per_model = _codex_catalog(
            _codex_model_payload(binary, cwd, ("--bundled",))
        )
        if models:
            stale = True
            efforts = fallback_efforts or efforts
            per_model = fallback_per_model or per_model
    if not efforts:
        efforts = ["low", "medium", "high", "xhigh"]

    current_model = ""
    current_effort = ""
    try:
        import tomllib

        with open(_codex_home() / "config.toml", "rb") as handle:
            config = tomllib.load(handle)
        if isinstance(config.get("model"), str):
            current_model = config["model"]
        if isinstance(config.get("model_reasoning_effort"), str):
            current_effort = config["model_reasoning_effort"]
    except (OSError, ValueError):
        pass
    if not models:
        error = tr("Codex returned an empty model catalog.")
    elif stale:
        # Read from the installed release because the service could not be
        # reached, so a model removed upstream may still be listed here.
        error = tr("Could not refresh Codex's model list; showing the installed release's copy.")
    else:
        error = ""
    return models, efforts, current_model, current_effort, error, per_model


def blindpilot_config_dir() -> Path:
    """Where BlindPilot keeps its own settings, separate from any backend's."""
    if platform.system() == "Windows":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "BlindPilot"
    if platform.system() == "Darwin":
        # The one folder a Mac user looks in. The chat database already lives
        # here (see accessible_ai.storage.paths), so settings belong beside it
        # rather than in a Linux-style dot folder.
        return Path.home() / "Library" / "Application Support" / "BlindPilot"
    return Path.home() / ".config" / "blindpilot"


def blindpilot_data_dir() -> Path:
    """Per-user, non-roaming storage for managed runtimes and CLI packages."""
    if platform.system() == "Windows":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "BlindPilot"
    if platform.system() == "Darwin":
        # One subtree of Application Support, so the whole app owns one folder
        # on a Mac -- nothing hidden in ~/.local and ~/.config.
        return Path.home() / "Library" / "Application Support" / "BlindPilot" / "data"
    data = os.environ.get("XDG_DATA_HOME")
    return (Path(data) if data else Path.home() / ".local" / "share") / "blindpilot"


def migrate_macos_legacy_dirs() -> None:
    """Move an older macOS install's folders into the Application Support home.

    Before BlindPilot knew the platform's conventions it kept config in
    ``~/.config/blindpilot`` and managed runtimes in ``~/.local/share/
    blindpilot``, the Linux layout. A Mac update must not strand a user's
    settings or their installed CLIs out there, so the first launch after the
    move relocates both -- never overwriting anything already in the new
    home, and never failing the launch when a move does not go through (the
    old code keeps reading the old folder then).

    Called at import time, before any settings are read, so the config file
    is found in its new home from this launch on. Idempotent and a no-op on
    every other platform.
    """
    if platform.system() != "Darwin":
        return
    home = Path.home()
    legacy_config = home / ".config" / "blindpilot"
    legacy_data = home / ".local" / "share" / "blindpilot"
    for source, destination in (
        (legacy_config, blindpilot_config_dir()),
        (legacy_data, blindpilot_data_dir()),
    ):
        _move_dir_contents(source, destination)


def migrate_linux_chat_dir() -> None:
    """Move Linux chat data from ~/.config/BlindPilot to beside config.json.

    The chat database, kept transcripts and backups went to
    ``$XDG_CONFIG_HOME/BlindPilot`` while settings were in
    ``~/.config/blindpilot``, so copying the documented folder left every chat
    behind. Moved once, never overwriting; a no-op on other platforms.
    """
    if platform.system() != "Linux":
        return
    base = os.environ.get("XDG_CONFIG_HOME")
    legacy = (Path(base) if base else Path.home() / ".config") / "BlindPilot"
    if legacy != blindpilot_config_dir():
        _move_dir_contents(legacy, blindpilot_config_dir())


def _move_dir_contents(source: Path, destination: Path) -> None:
    """Move the entries of *source* into *destination*, never overwriting.

    Each entry is moved on its own so one failure leaves the rest behind;
    entries that would collide with something already in the new home are
    skipped rather than replacing it -- the new copy wins, and the old one
    stays where it is, readable by any rollback.
    """
    try:
        if not source.is_dir():
            return
        destination.mkdir(parents=True, exist_ok=True)
        for entry in list(source.iterdir()):
            target = destination / entry.name
            if target.exists() or target.is_symlink():
                continue
            try:
                shutil.move(str(entry), str(target))
            except OSError:
                continue
        # Only a source left with nothing in it is a source that finished.
        if not any(source.iterdir()):
            try:
                source.rmdir()
            except OSError:
                pass
    except OSError:
        pass


def _freebuff_choice_path() -> Path:
    return blindpilot_config_dir() / "freebuff-model.json"


def _read_freebuff_choice() -> str:
    """Return the FreeBuff model BlindPilot last selected, if any."""
    try:
        payload = json.loads(_freebuff_choice_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    model = payload.get("model") if isinstance(payload, dict) else None
    return model.strip() if isinstance(model, str) else ""


def _write_freebuff_choice(model: str) -> None:
    """Record the selection somewhere only BlindPilot writes.

    FreeBuff resets ``freebuffModel`` in its own settings to whichever model it
    recommends once a turn has run, so that file cannot be read back as the
    user's choice.  This record is what survives.
    """
    path = _freebuff_choice_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps({"model": model}, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def _freebuff_catalog_cache_path() -> Path:
    return blindpilot_config_dir() / "freebuff-catalog.json"


def _read_freebuff_catalog_cache(stamp: tuple[str, float, int]) -> list[str]:
    """The catalog last read out of this exact FreeBuff release, if any.

    Discovering the catalog means scanning a hundred megabytes of compiled
    FreeBuff, which takes seconds.  Doing that once per installed release rather
    than once per run of BlindPilot is the difference between a message that
    sends immediately and one that waits on a file scan first.
    """
    try:
        payload = json.loads(_freebuff_catalog_cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(payload, dict):
        return []
    if payload.get("path") != stamp[0] or payload.get("size") != stamp[2]:
        return []
    mtime = _as_number(payload.get("mtime"))
    if mtime is None or abs(mtime - stamp[1]) > 0.001:
        return []
    models = payload.get("models")
    if not isinstance(models, list):
        return []
    return [model for model in models if isinstance(model, str) and model]


def _write_freebuff_catalog_cache(stamp: tuple[str, float, int], models: list[str]) -> None:
    path = _freebuff_catalog_cache_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Written beside the file and moved into place, the same as the model
        # choice above: a read that lands mid-write must never see a half-copied
        # catalog, which parses as nothing and throws the cache away.
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(
            json.dumps(
                {"path": stamp[0], "mtime": stamp[1], "size": stamp[2], "models": models},
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, path)
    except OSError:
        pass


def _freebuff_package_readme(binary: Optional[str]) -> Optional[Path]:
    if not binary:
        return None
    wrapper = Path(binary)
    candidates = [
        wrapper.parent / "node_modules" / "freebuff" / "README.md",
        wrapper.parent.parent / "lib" / "node_modules" / "freebuff" / "README.md",
    ]
    try:
        resolved = wrapper.resolve()
        candidates.extend([resolved.parent / "README.md", resolved.parent.parent / "README.md"])
    except OSError:
        pass
    return next((path for path in candidates if path.is_file()), None)


def _resolve_minified_string(
    source: str,
    expression: str,
    direct: Optional[dict[str, str]] = None,
    seen: Optional[set[str]] = None,
) -> str:
    expression = expression.strip()
    if seen is None:
        seen = set()
    if expression in seen:
        return ""
    seen.add(expression)
    if len(expression) >= 2 and expression[0] == expression[-1] == '"':
        return expression[1:-1]
    if direct is None:
        direct = dict(re.findall(r'(?<![\w$])([A-Za-z_$][\w$]*)="([^"]+)"', source))
    if expression in direct:
        return direct[expression]
    if "." in expression:
        owner, member = expression.split(".", 1)
        marker = f"{owner}={{"
        owner_start = source.find(marker)
        if owner_start >= 0:
            body_start = owner_start + len(marker)
            body = source[body_start : body_start + 3000].split("}", 1)[0]
            value = re.search(rf'(?:^|,){re.escape(member)}:"([^"]+)"', body)
            if value:
                return value.group(1)
    alias = re.search(
        rf"(?<![\w$]){re.escape(expression)}=([A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)?)",
        source,
    )
    if alias and alias.group(1) != expression:
        return _resolve_minified_string(source, alias.group(1), direct, seen)
    return ""


# FreeBuff stamps a release date onto some display names, and revises it in
# place: "DeepSeek V4 Pro" became "DeepSeek V4 Pro 08/13" without the packaged
# README following. Reading the two as different models drops the dated one.
_MODEL_DATE_SUFFIX_RE = re.compile(r"\s+\d{1,2}/\d{1,2}(?:/\d{2,4})?$")


def _readme_offset(readme_text: str, display_name: str) -> int:
    """Where the README documents this model, or -1 if it does not at all."""
    offset = readme_text.find(display_name)
    if offset >= 0:
        return offset
    undated = _MODEL_DATE_SUFFIX_RE.sub("", display_name)
    return readme_text.find(undated) if undated != display_name else -1


def _freebuff_models_from_install(binary: Optional[str]) -> list[str]:
    """Read the current picker catalog from the installed FreeBuff release."""
    executable = (
        Path.home()
        / ".config"
        / "manicode"
        / ("freebuff.exe" if platform.system() == "Windows" else "freebuff")
    )
    readme = _freebuff_package_readme(binary)
    try:
        stat = executable.stat()
        stamp = (str(executable), stat.st_mtime, stat.st_size)
    except OSError:
        return []

    global _freebuff_catalog_cache
    if _freebuff_catalog_cache and _freebuff_catalog_cache[0] == stamp:
        return list(_freebuff_catalog_cache[1])
    remembered = _read_freebuff_catalog_cache(stamp)
    if remembered:
        _freebuff_catalog_cache = (stamp, list(remembered))
        return list(remembered)

    try:
        source = executable.read_bytes().decode("latin-1", errors="ignore")
        readme_text = readme.read_text(encoding="utf-8") if readme else ""
    except OSError:
        return []

    pattern = re.compile(
        r'([A-Za-z_$][\w$]*)=\{id:([^,}]+),displayName:"([^"]+)"'
        r'[^{}]{0,1000}?availability:"(?:always|off_peak_only)"'
    )
    matches = list(pattern.finditer(source))
    if not matches:
        return []
    start = max(0, min(match.start() for match in matches) - 50_000)
    end = min(len(source), max(match.end() for match in matches) + 10_000)
    catalog_source = source[start:end]
    direct = dict(re.findall(r'(?<![\w$])([A-Za-z_$][\w$]*)="([^"]+)"', catalog_source))
    discovered: list[tuple[int, str]] = []
    for match in matches:
        display_name = match.group(3)
        # The packaged README documents the user-facing regular/earned models.
        # If it is absent, the catalog-shaped object is still better than a
        # stale list compiled into BlindPilot.
        order = _readme_offset(readme_text, display_name) if readme_text else -1
        if readme_text and order < 0:
            continue
        model_id = _resolve_minified_string(source, match.group(2), direct)
        if not model_id or "/" not in model_id:
            continue
        discovered.append((order if order >= 0 else match.start(), model_id))

    models: list[str] = []
    for _order, model_id in sorted(discovered):
        if model_id not in models:
            models.append(model_id)
    if FREEBUFF_PREFERRED_MODEL in models:
        models.remove(FREEBUFF_PREFERRED_MODEL)
        models.insert(0, FREEBUFF_PREFERRED_MODEL)
    _freebuff_catalog_cache = (stamp, list(models))
    _write_freebuff_catalog_cache(stamp, list(models))
    return models


# FreeBuff 0.2.39 takes its models from the account, not from the release, and
# names them by keys of its own. The list is kept this long before it is read
# again, because a message must not wait on the network to be sent.
_FREEBUFF_LIVE_SECONDS = 6 * 60 * 60.0
_freebuff_live_cache: Optional[tuple[float, list[dict]]] = None


def _freebuff_model_digest(model: str) -> str:
    """FreeBuff's own fingerprint of a model id, which its list carries."""
    first, second = 2166136261, 1523705862
    for character in f"freebuff-legacy-model:{model}":
        first = ((first ^ ord(character)) * 16777619) & 0xFFFFFFFF
        second = ((second ^ ord(character)) * 1540483477) & 0xFFFFFFFF
    return f"{first:08x}{second:08x}"


def _freebuff_match_models(catalog: Optional[dict], ids: list[str]) -> list[dict]:
    """The models this account can use, as id, key and name, the default first."""
    rows = catalog.get("rows") if isinstance(catalog, dict) else None
    if not isinstance(catalog, dict) or not isinstance(rows, list):
        return []
    by_digest = {_freebuff_model_digest(model): model for model in reversed(ids)}
    found: list[dict] = []
    for row in rows:
        if not isinstance(row, dict) or row.get("access") == "locked":
            continue
        digests = row.get("legacyDigests")
        model = next(
            (by_digest[d] for d in digests if isinstance(d, str) and d in by_digest)
            if isinstance(digests, list)
            else iter(()),
            "",
        )
        if model and isinstance(row.get("key"), str):
            found.append(
                {"id": model, "key": row["key"], "name": str(row.get("displayName") or model)}
            )
    found.sort(key=lambda entry: entry["key"] != catalog.get("recommendedKey"))
    return found


def _freebuff_live_path() -> Path:
    return blindpilot_config_dir() / "freebuff-live-models.json"


def _freebuff_live_models(fetch: bool = True, refresh: bool = False) -> list[dict]:
    """The account's models. Empty means the list could not be read at all.

    Without ``fetch`` only what is already known is returned, which is what the
    window's own thread may ask for.
    """
    global _freebuff_live_cache
    if _freebuff_live_cache is None:
        try:
            saved = json.loads(_freebuff_live_path().read_text(encoding="utf-8"))
            known = [
                entry
                for entry in saved["models"]
                if all(isinstance(entry[part], str) for part in ("id", "key", "name"))
            ]
            _freebuff_live_cache = (float(saved["time"]), known)
        except (OSError, ValueError, TypeError, KeyError):
            pass
    at, models = _freebuff_live_cache or (0.0, [])
    if not fetch or (not refresh and 0 <= time.time() - at < _FREEBUFF_LIVE_SECONDS):
        return models
    catalog = _freebuff_get(_FREEBUFF_MODELS_PATH, 5)
    if catalog is None:
        # Out of date is better than nothing, but do not ask again every turn.
        _freebuff_live_cache = (time.time() - _FREEBUFF_LIVE_SECONDS + 300, models)
        return models
    session = _freebuff_get(_FREEBUFF_SESSION_PATH, 5) or {}
    prices = (session.get("freebucks") or {}).get("prices")
    ids = _freebuff_models_from_install(find_backend_cli(BACKEND_FREEBUFF))
    ids += [model for model in prices if model not in ids] if isinstance(prices, dict) else []
    models = _freebuff_match_models(catalog, ids)
    _freebuff_live_cache = (time.time(), models)
    try:
        path = _freebuff_live_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(
            json.dumps({"time": time.time(), "models": models}, indent=2), encoding="utf-8"
        )
        os.replace(temporary, path)
    except OSError:
        pass
    return models


def _freebuff_launch_model(model: str, fetch: bool = True) -> str:
    """The model to start FreeBuff on: the one asked for, if it is still offered."""
    wanted = model.strip() or _read_freebuff_choice()
    live = _freebuff_live_models(fetch)
    if live and wanted not in [entry["id"] for entry in live]:
        return live[0]["id"]
    return wanted or FREEBUFF_PREFERRED_MODEL


def _forget_freebuff_sessions(key: str) -> None:
    """Drop the records of closed terminals that ran another model.

    FreeBuff resumes the session of a terminal that was killed, model and all,
    and ignores the chosen one. BlindPilot always ends its terminal that way,
    and one ended a moment ago can still be on its way out.
    """
    give_up = time.monotonic() + 1.0
    for record in (Path.home() / ".config" / "manicode").glob("freebuff-live-*.json"):
        try:
            saved = json.loads(record.read_text(encoding="utf-8"))
            if saved["model"] == key:
                continue
            owner = int(saved["ownerPid"])
            while running := process_utils.process_running(owner):
                if time.monotonic() >= give_up:
                    break
                time.sleep(0.05)
            if not running:
                record.unlink()
        except (OSError, ValueError, TypeError, KeyError):
            continue


def freebuff_model_options() -> tuple[list[str], str, str]:
    """Return the model choices exposed by the installed FreeBuff release."""
    chosen = _read_freebuff_choice()
    offered = [entry["id"] for entry in _freebuff_live_models(refresh=True)]
    if offered:
        return offered, chosen if chosen in offered else offered[0], ""
    binary = find_backend_cli(BACKEND_FREEBUFF)
    models = _freebuff_models_from_install(binary)
    saved = ""
    try:
        settings = Path.home() / ".config" / "manicode" / "settings.json"
        payload = json.loads(settings.read_text(encoding="utf-8"))
        selected = payload.get("freebuffModel") if isinstance(payload, dict) else None
        if isinstance(selected, str) and selected.strip():
            saved = selected.strip()
    except (OSError, ValueError):
        pass
    if not models:
        models = [FREEBUFF_PREFERRED_MODEL]
        error = tr("Could not refresh FreeBuff's model catalog; showing the preferred default.")
    else:
        error = ""
    # A remembered choice is only worth offering while the catalog is unknown.
    # When it was read successfully, a model missing from it is one this
    # release has dropped, and listing it means picking it, waiting on a picker
    # that will never show it, and losing the message.
    if error:
        for candidate in (chosen, saved):
            if candidate and candidate not in models:
                models.append(candidate)
    # BlindPilot's own record wins over FreeBuff's settings file. FreeBuff
    # rewrites that file to its recommended model after a turn, so honouring it
    # would quietly downgrade every following turn to the recommendation.
    current = (
        chosen
        if chosen in models
        else FREEBUFF_PREFERRED_MODEL
        if FREEBUFF_PREFERRED_MODEL in models
        else saved
        if saved in models
        else models[0]
    )
    return models, current, error


def _freebuff_display_key(text: str) -> str:
    """Letters and digits only, with a version letter before a number dropped.

    The picker paints a display name, never the model id, and the two disagree
    in ways too small to be worth a table and too varied to keep up with:
    ``mimo/mimo-v2.5`` is drawn "MiMo 2.5" and ``deepseek/deepseek-v4-flash``
    is drawn "DeepSeek V4 Flash", so the ``v`` is dropped by one side or the
    other depending on the model. Reducing both sides the same way makes the
    id a substring of the row it belongs to whichever of them carries it.
    """
    return re.sub(r"v(?=\d)", "", re.sub(r"[^a-z0-9]+", "", text.casefold()))


def _freebuff_picker_options(visible: str, models: list[str]) -> tuple[list[str], int]:
    """Return the model IDs painted by FreeBuff's picker and its focused index.

    The index matters as much as the list: the caller moves to a model by
    pressing Down the difference between two positions in it, so a row that is
    on screen and not in this list does not cost that model, it costs every
    model below it. Matching therefore has to recognise every row the picker
    can move to, or recognise none of them.

    FreeBuff 0.0.168 stopped drawing the focus marker altogether: the welcome
    screen opens with the highlight on the recommended card and no ``›``
    anywhere, so a reader that insists on the marker finds no focused row and
    the message is lost. When no row is marked, the content row of the first
    painted card is taken as the focused one — the highlight starts on the
    first card on both the welcome screen and the expanded list. A model card
    opens with a ``┌─┐`` top and its name on the row below, which the
    advertising boxes below the cards do not share; the position is only
    claimed when that first row was itself matched, so a catalog that has
    lost the very first model still reports no focus rather than a wrong one.
    Releases that draw the marker never reach this.
    """
    # Longest first, so a model whose id is a prefix of another's cannot claim
    # the longer one's row.
    keyed = sorted(
        ((model, _freebuff_display_key(model.rsplit("/", 1)[-1])) for model in models),
        key=lambda pair: len(pair[1]),
        reverse=True,
    )
    options: list[str] = []
    focused = -1
    for raw in visible.splitlines():
        if "│" not in raw:
            continue
        row = _freebuff_display_key(raw)
        matched = next((model for model, key in keyed if key and key in row), "")
        if not matched or matched in options:
            continue
        options.append(matched)
        if "›" in raw or re.search(r"(?:^|│)\s*>\s*", raw):
            focused = len(options) - 1
    if focused < 0 and options:
        lines = [line.strip() for line in visible.splitlines()]
        first_top = next(
            (index for index, line in enumerate(lines) if re.fullmatch(r"┌─+┐", line)),
            -1,
        )
        if first_top >= 0 and first_top + 1 < len(lines):
            row = _freebuff_display_key(lines[first_top + 1])
            matched = next((model for model, key in keyed if key and key in row), "")
            if matched and matched in options:
                focused = 0
    return options, focused


def invalidate_backend_cache(backend: str) -> None:
    """Drop version-derived provider data before an explicit runtime refresh."""
    global _freebuff_catalog_cache, _freebuff_live_cache, _login_shell_path
    # The wizard may have just put a backend on PATH. The answer cached before
    # that happened is precisely the one that made putting it there necessary.
    _login_shell_path = None
    if normalize_backend(backend) == BACKEND_OPENCODE:
        with _OPENCODE_CATALOG_LOCK:
            _opencode_catalog_cache.clear()
    if normalize_backend(backend) == BACKEND_FREEBUFF:
        _freebuff_catalog_cache = None
        _freebuff_live_cache = None
        for cached in (_freebuff_catalog_cache_path(), _freebuff_live_path()):
            try:
                cached.unlink()
            except OSError:
                pass


def set_freebuff_model(model: str) -> None:
    """Select the model in FreeBuff, and record the choice as BlindPilot's own."""
    selected = model.strip()
    if not selected:
        models, current, _error = freebuff_model_options()
        selected = current or (models[0] if models else FREEBUFF_PREFERRED_MODEL)
    key = next((e["key"] for e in _freebuff_live_models() if e["id"] == selected), None)
    settings = Path.home() / ".config" / "manicode" / "settings.json"
    with _FREEBUFF_SETTINGS_LOCK:
        try:
            payload = json.loads(settings.read_text(encoding="utf-8"))
        except FileNotFoundError:
            payload = {}
        except ValueError as exc:
            raise OSError(tr("Could not read FreeBuff settings: {error}", error=exc)) from exc
        if not isinstance(payload, dict):
            raise OSError(tr("FreeBuff settings must contain a JSON object"))
        if _read_freebuff_choice() != selected:
            _write_freebuff_choice(selected)
        if key:
            _forget_freebuff_sessions(key)
        if payload.get("freebuffModel") == selected and payload.get("freebuffModelKey") == key:
            return
        payload["freebuffModel"] = selected
        # The key is what 0.2.39 goes by; one left from another model would win.
        payload.pop("freebuffModelKey", None)
        if key:
            payload["freebuffModelKey"] = key
        settings.parent.mkdir(parents=True, exist_ok=True)
        temporary = settings.with_suffix(".json.blindpilot.tmp")
        temporary.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, settings)


# Codex ships `request_user_input` — the tool it stops a turn to ask a
# multiple-choice question with — switched off, and available only in plan mode
# even when switched on. Both are settings rather than protocol, so they are
# passed for this app server alone and nothing is written to the user's
# ~/.codex/config.toml.
_CODEX_QUESTION_FEATURE = "default_mode_request_user_input"
_CODEX_QUESTION_ARGS = (
    "-c",
    "tools.experimental_request_user_input={enabled=true}",
    "--enable",
    _CODEX_QUESTION_FEATURE,
)


# Why a question has to be asked with the tool rather than written out, for
# whichever backend's tool is named. Switching the tool on is not the same as
# being asked through it: a model that writes its question into its answer
# makes no tool call, so nothing announces it and no dialog opens, the turn
# ends, and the person is left waiting on an answer nobody told them was
# wanted. A skill that runs an interview -- "grill me" is the one this was
# found through -- asks in prose as a matter of course, which is why the
# reason is spelled out rather than left as a preference: an instruction that
# only says "prefer this tool" loses to a skill that says to interview in
# prose.
def ask_through_the_tool(tool: str) -> str:
    """BlindPilot's instruction to ask with `tool` instead of asking in prose."""
    return (
        "You are running inside BlindPilot, which a blind person is driving with a "
        "screen reader. When you want an answer from them, ask with the "
        f"{tool} tool rather than writing the question into your reply. "
        "BlindPilot speaks a tool question and opens it in a dialog; a question "
        "written into a reply is neither spoken as a question nor shown as one, so "
        "the turn ends and nothing tells them an answer is wanted. This holds for "
        "every question, including an interview that asks them one at a time."
    )


# Models since GPT-6 are offered only the second, whose answer is a new message.
_CODEX_QUESTION_TOOLS = "request_user_input or request_user_input_async"


def _codex_developer_instructions() -> str:
    """BlindPilot's instruction, behind whatever the person wrote themselves.

    ``-c`` replaces a key rather than adding to it, so setting this key blind
    would cost somebody their own ``developer_instructions`` for as long as
    BlindPilot was running. Theirs is read first and kept in front, which is
    both the order they wrote it in and the order that leaves BlindPilot's
    addition reading as the footnote it is.
    """
    theirs = ""
    try:
        import tomllib

        with open(_codex_home() / "config.toml", "rb") as handle:
            theirs = str(tomllib.load(handle).get("developer_instructions") or "")
    except (OSError, ValueError):
        # No config file, or one Codex itself would refuse to load and report
        # on. Either way there is nothing here of theirs to lose.
        theirs = ""
    return f"{theirs.strip()}\n\n{ask_through_the_tool(_CODEX_QUESTION_TOOLS)}".strip()


def codex_question_args() -> tuple[str, ...]:
    """The app-server arguments that make a question reach the dialog.

    Built per launch rather than held as a constant, because the instruction
    half has to read the user's config first. Quoted as a TOML string with
    ``json.dumps``: ``-c`` parses its value as TOML and only falls back to a
    literal when that fails, and a sentence with a quote or a newline in it
    should not be relying on the fallback. ``ensure_ascii`` is off because
    JSON writes a character outside the BMP -- an emoji in somebody's own
    instructions -- as an escaped surrogate pair, which TOML refuses,
    and the refusal would send the whole quoted value through as a literal.
    """
    value = json.dumps(_codex_developer_instructions(), ensure_ascii=False)
    return (*_CODEX_QUESTION_ARGS, "-c", f"developer_instructions={value}")


# ----- Codex on a ChatGPT-plan account -----
#
# Codex is pointed at the plan's Responses endpoint through configuration
# overrides on its own command line, and fetches its own bearer token by
# running this app's token-printing mode on an interval. The token is
# therefore in neither the child's command line nor its environment. The
# endpoint itself is reached through a loopback relay (accessible_ai.providers.
# plan_relay) because the plan token is a subscription-sharing token, and that
# endpoint refuses several item types Codex emits; the relay drops them.

PLAN_PROVIDER_ID = "blindpilot-chatgpt"

# How often Codex runs the token command again. Each run is its own process with
# no token in memory, so each one performs an exchange and rotates the refresh
# token; ten minutes is how often that is worth paying, and a run that fails --
# another process holding the store, a machine that was asleep -- is retried long
# before the token under it expires.
PLAN_TOKEN_REFRESH_MS = 600_000
# Longer than the command's own bounded wait for another process's refresh (two
# 30-second exchanges plus 30), so a refresh that waited is not reported as a
# failing token command.
PLAN_TOKEN_TIMEOUT_MS = 120_000
# How long stopping Codex waits for a renewal to finish. Longer than one exchange
# may take, and never on the window's thread.
PLAN_STOP_WAIT_SECONDS = 35.0


@dataclass(frozen=True)
class PlanAccount:
    """The ChatGPT-plan account a Codex turn runs on.

    The id is what the token command takes; the name is how a failure is
    reported, because an id on its own does not say which account it was.
    """

    account_id: int
    name: str = ""

    @property
    def label(self) -> str:
        return self.name or tr("account {account_id}", account_id=self.account_id)


class PlanTokenError(OSError):
    """The bound Account's token command failed, so no turn can run on it.

    An OSError like every other reason a launch does not happen, so a caller
    that only knows "Codex could not start" still catches it. The distinct type
    is what says the failure names the Account rather than the CLI, which is
    what lets the window stop retrying an Account that has gone.
    """


class _Unbound:
    """No Account taken for this conversation yet: read the saved choice.

    ``None`` is a real answer -- Codex's own login -- so "nothing chosen yet"
    cannot be spelled as ``None`` as well. A tab tells a turn which Account its
    conversation is bound to; one that is not bound yet is told this, and the
    turn reads the saved choice once and keeps it for the rest of the turn.
    """

    def __repr__(self) -> str:
        return "UNBOUND"


UNBOUND = _Unbound()


# ----- Which Account the Codex backend uses -----
#
# Chosen once for the backend, saved beside the window's own preferences, and
# inherited by new conversations: nothing here is per conversation. The value is
# either a specific ChatGPT-plan Account or nothing at all, and nothing at all
# means Codex's own login -- the behaviour every existing setup has, so an
# install that has chosen nothing runs exactly as it did.
#
# A conversation that has begun keeps the Account it began on, so this is read
# once per conversation rather than once per turn: a switch affects the next
# conversation, not the thread somebody is in the middle of. A tab hands its
# bound Account to each of its turns (see `CodexWorker`), and only a turn told
# `UNBOUND` reads this at all.
#
# Read on the thread about to launch a process, never on the window's: it is a
# small file, but it is a file. Kept in this module rather than with the other
# preferences because the Codex launch is what needs it, and the window already
# imports this module rather than the other way round.

# The key the choice is stored under in the settings file. Named for the
# backend, because it is that backend's choice and not a global one.
CODEX_PLAN_ACCOUNT = "codex_plan_account"


def _settings_file() -> Path:
    """The settings file the window keeps its preferences in."""
    return blindpilot_config_dir() / "config.json"


def codex_plan_account() -> Optional[PlanAccount]:
    """The Account the Codex backend is set to use, or None for its own login."""
    saved = preferences.load_config((_settings_file(),)).get(CODEX_PLAN_ACCOUNT)
    if not isinstance(saved, dict):
        return None
    try:
        account_id = int(saved.get("account_id", 0))
    except (TypeError, ValueError):
        # Written by hand, or by a release that meant something else by it.
        # Codex's own login is the answer that always works.
        return None
    if account_id <= 0:
        return None
    return PlanAccount(account_id=account_id, name=str(saved.get("name") or ""))


def save_codex_plan_account(account: Optional[PlanAccount]) -> bool:
    """Remember which Account the Codex backend uses. False if it was not saved.

    Only this key changes: the same file holds the window's preferences, and
    the write is `preferences.update_config`, which reads and writes the file
    under one lock -- the same save path the window uses -- so a choice saved
    here cannot put back a preference saved a moment earlier, and a
    preference saved by the window cannot cost somebody their choice.
    """
    value = (
        None if account is None else {"account_id": int(account.account_id), "name": account.name}
    )
    return preferences.update_config(_settings_file(), {CODEX_PLAN_ACCOUNT: value})


def codex_pool_key(account: Optional[PlanAccount] = None) -> tuple:
    """The pool key for the Codex backend, on this Account if one is chosen.

    One place decides what an Account means to the pool, so the turn that takes
    a process, the drop that gives it up and the usage report that reads it can
    never disagree about which Account's process they are talking about.
    """
    return backend_pool.pool_key(
        BACKEND_CODEX, account=None if account is None else account.account_id
    )


def codex_credits_pool_key(key: str) -> tuple:
    """The pool key for a process on API credits, without keeping the API key in it."""
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
    return backend_pool.pool_key(BACKEND_CODEX, account=f"api-credits-{digest}")


class AccountDrop(NamedTuple):
    """What letting go of an Account's Held process did, in terms the caller says.

    ``waited``: a turn was speaking through the process, so the drop waits for
    that turn to finish and somebody has to be told so. ``choice_cleared``: the
    Codex backend was set to this Account, and is now back on Codex's own login.
    """

    waited: bool = False
    choice_cleared: bool = False


def drop_codex_plan_account(account_id: int) -> bool:
    """Drop what Codex holds for this Account, now or once its turn finishes.

    Signing out of an Account, deleting it, or choosing another one takes its
    Held process away: nothing may be sent on a credential that has just been
    ended, and nothing on a process whose Account is no longer chosen. A turn
    already running through it is never interrupted -- it finishes on the token
    it started with, which is what switching promises -- so the drop waits for
    it and returns True, which is the caller's cue to say the wait out loud.

    The start lock is the turn's own, so a turn between being handed this
    process and being counted in it cannot be dropped underneath. It is never
    waited for here: a turn holds it across a launch, which runs the token
    command and starts a process, and this is called from the window's thread.
    Not getting it means a turn is launching right now, which is reason enough
    to owe the drop and say it is waiting.
    """
    key = codex_pool_key(PlanAccount(account_id=account_id))
    pool = backend_pool.pool()
    if not _CODEX_START_LOCK.acquire(blocking=False):
        pool.wait_to_drop(key)
        return True
    try:
        return pool.drop_when_idle(key)
    finally:
        _CODEX_START_LOCK.release()


def drop_pending_codex_processes() -> None:
    """Carry out the drops owed by finished turns, now that it is safe to.

    Called as a turn hands its process back, which is where a wait owed to that
    turn is paid. The start lock is taken without waiting, because a turn holds
    it from taking a process to being counted in it, and a drop landing in that
    gap would stop the very process the next turn has just been handed. Not
    getting it means a turn is being handed one right now: the keys stay owed,
    and the next turn to finish asks again.

    A choice of Account that was waiting for a turn is applied here too, for
    the same reason and at the same moment: the turn it was waiting for has
    just finished.
    """
    if _CODEX_START_LOCK.acquire(blocking=False):
        try:
            backend_pool.pool().drop_pending()
        finally:
            _CODEX_START_LOCK.release()
    _apply_pending_plan_choice()


# ----- Choosing another Account while a turn is running -----
#
# A turn already running finishes on the Account it started with, so the switch
# cannot take effect while it runs: the choice is made, said, and kept here
# until the turn that blocked it hands its process back (see
# `drop_pending_codex_processes`). Until then the saved choice -- and so the
# Account every new conversation is bound to -- is still the one being left.

_PENDING_CHOICE_LOCK = threading.Lock()
_pending_choice: Optional[PlanAccount] = None
_pending_choice_owed = False


class AccountSwitch(NamedTuple):
    """What choosing another Account for Codex did, in terms the caller says.

    ``saved``: the choice in the settings file is now the one asked for.
    ``waited``: a turn was running on the Account being left, so it is not --
    the switch happens when that turn finishes, and somebody has to be told so.
    """

    saved: bool = False
    waited: bool = False


class PendingSwitch(NamedTuple):
    """A switch waiting for a turn, if there is one, and the Account it names."""

    owed: bool = False
    account: Optional[PlanAccount] = None


def switch_codex_plan_account(account: Optional[PlanAccount]) -> AccountSwitch:
    """Choose the Account the Codex backend uses, now or once its turn finishes.

    Nothing is running: the choice is saved and the Account being left has its
    process dropped, so the next conversation starts on the new Account.

    A turn is running on the Account being left: it finishes on that Account,
    which is what switching promises, so the choice is kept rather than saved
    and takes effect when the turn hands its process back. The caller is told
    it is waiting so it can say so; a switch that silently waits is one nobody
    knows to wait for.

    The start lock is the turn's own, so this answers without queueing behind a
    turn that is launching a process (see `drop_codex_plan_account`).
    """
    global _pending_choice, _pending_choice_owed

    previous = codex_plan_account()
    same = (
        account is not None and previous is not None and account.account_id == previous.account_id
    )
    if previous is None or same:
        # Nothing is being left -- Codex's own login either way, or the same
        # Account under a new name -- so there is no process to wait for.
        return AccountSwitch(save_codex_plan_account(account), waited=False)
    if not drop_codex_plan_account(previous.account_id):
        return AccountSwitch(save_codex_plan_account(account), waited=False)
    with _PENDING_CHOICE_LOCK:
        _pending_choice = account
        _pending_choice_owed = True
    return AccountSwitch(saved=False, waited=True)


def pending_codex_plan_account() -> PendingSwitch:
    """The switch waiting for a turn to finish, if one is waiting."""
    with _PENDING_CHOICE_LOCK:
        return PendingSwitch(_pending_choice_owed, _pending_choice)


def _forget_pending_plan_choice(account_id: int) -> None:
    """Drop a switch that names an Account which is no longer usable."""
    global _pending_choice, _pending_choice_owed

    with _PENDING_CHOICE_LOCK:
        account = _pending_choice
        if account is not None and account.account_id == int(account_id):
            _pending_choice = None
            _pending_choice_owed = False


def _apply_pending_plan_choice() -> None:
    """Save the choice that was waiting for a turn, if that turn has finished.

    Asked where a turn hands its process back. A process another tab is still
    speaking through is left where it is, and the choice stays owed: the wait
    is for all of the turns running on the Account being left, not for
    whichever of them finishes first. A write the file refuses also leaves it
    owed, so the next turn to finish asks again rather than the choice being
    lost in silence.
    """
    global _pending_choice, _pending_choice_owed

    with _PENDING_CHOICE_LOCK:
        if not _pending_choice_owed:
            return
        choice = _pending_choice
    previous = codex_plan_account()
    if previous is not None and backend_pool.pool().busy(codex_pool_key(previous)):
        return
    if not save_codex_plan_account(choice):
        return
    with _PENDING_CHOICE_LOCK:
        _pending_choice = None
        _pending_choice_owed = False


def forget_codex_plan_account(account_id: int) -> AccountDrop:
    """Stop using an Account for Codex, and drop the process it was running on.

    For the three ways an Account stops being usable -- signed out, deleted, or
    switched away from. If it is the Account the backend is set to use, the
    choice goes back to Codex's own login: a signed-out Account cannot pay for
    a turn, and a saved id that nothing can run on is a choice that lies about
    what Codex will use. Everything stays stored but the choice itself, so the
    control that offers it and the file it is saved in agree.

    The drop is the one `drop_codex_plan_account` makes, with the same wait. A
    switch still waiting for a turn to finish is dropped if it names this
    Account, because an Account nobody can run on must not be saved later.
    """
    chosen = codex_plan_account()
    cleared = chosen is not None and chosen.account_id == int(account_id)
    if cleared:
        save_codex_plan_account(None)
    _forget_pending_plan_choice(int(account_id))
    return AccountDrop(drop_codex_plan_account(int(account_id)), cleared)


def plan_token_command(account_id: int) -> tuple[str, ...]:
    """The command that prints one access token for an account and exits.

    Codex runs it itself, from whatever folder it was started in. A frozen
    build's ``sys.executable`` is BlindPilot, whose entry point answers the flag
    before importing the window; from source it is a Python, so it is given the
    entry point by absolute path rather than relying on a working directory.
    """
    tail = (plan_token.FLAG, str(int(account_id)))
    if store_copy.store_app_id():
        return (store_copy.alias_path(), *tail)
    if getattr(sys, "frozen", False):
        return (sys.executable, *tail)
    entry = Path(__file__).resolve().with_name("blind_pilot.py")
    return (sys.executable, str(entry), *tail)


def codex_plan_args(account_id: int) -> tuple[str, ...]:
    """Arguments that put Codex on the plan's Responses endpoint through the relay.

    The token is not among them: Codex runs the token command beside them to
    obtain its own bearer token, and runs it again on an interval. Quoted as
    TOML strings because ``-c`` parses its value as TOML; ``ensure_ascii`` is
    off for the paths, since JSON would write a character outside the BMP as an
    escaped surrogate pair, which TOML refuses.
    """
    provider = f"model_providers.{PLAN_PROVIDER_ID}"
    command = plan_token_command(account_id)
    overrides = (
        ("model_provider", json.dumps(PLAN_PROVIDER_ID)),
        (f"{provider}.name", json.dumps("OpenAI")),
        (
            f"{provider}.base_url",
            json.dumps(plan_relay.plan_base_url(ssl_context=certificates.certificate_context())),
        ),
        (f"{provider}.wire_api", json.dumps("responses")),
        (f"{provider}.supports_websockets", "false"),
        # requires_openai_auth is deliberately absent: Codex's reference says
        # not to combine it with auth, and its default is already false.
        (f"{provider}.auth.command", json.dumps(command[0], ensure_ascii=False)),
        (f"{provider}.auth.args", json.dumps(list(command[1:]), ensure_ascii=False)),
        (f"{provider}.auth.refresh_interval_ms", str(PLAN_TOKEN_REFRESH_MS)),
        (f"{provider}.auth.timeout_ms", str(PLAN_TOKEN_TIMEOUT_MS)),
    )
    args: list[str] = []
    for key, value in overrides:
        args += ["-c", f"{key}={value}"]
    return tuple(args)


def _codex_questions(raw: object) -> tuple[questions.Question, ...]:
    """Read request_user_input's params into BlindPilot's own question shape.

    `isOther` is Codex asking for the "Other" answer its tool description
    tells the model not to write itself.
    """
    return questions._questions(raw, custom_key="isOther", secret_key="isSecret", id_key="id")


# How long a failing Codex turn waits for the last line of stderr, which is
# the one that says why. Long enough for a line already written to arrive,
# short enough that a pipe which never closes cannot hold the turn open.
_CODEX_LAST_WORDS_SECONDS = 1.0

# How long an interrupt is given to be confirmed before the turn's thread is
# treated as wedged. Half of the window's whole teardown budget
# (_CANCEL_JOIN_SECONDS, 3.0), leaving the rest for the join that follows.
_CODEX_INTERRUPT_VERIFY_SECONDS = 1.5

# How long a cancel waits to be told the id of a turn it has already asked for.
# Stop can land in the gap between `turn/start` and the reply that names the
# turn, and a turn with no name cannot be interrupted -- so the last thing a
# stopped turn does is look for that reply. Small: the reply is either already
# on its way or it is not coming, and this is spent before the verify wait, so
# the two together still fit inside the window's teardown budget.
_CODEX_TURN_ID_GRACE_SECONDS = 0.25

# How long a turn waits on its inbox before looking at its own cancelled flag.
# Short enough that Stop is answered promptly, long enough that a quiet turn
# is not a spin.
_CODEX_POLL_SECONDS = 0.1

# How much of the app-server's stderr is kept. The process now outlives
# thousands of turns, and only the tail of it is ever read; an uncapped list
# is a leak on the branch whose whole point is not leaving things behind.
_CODEX_STDERR_LINES = 200

# How many conversations may hold a note about a turn given up on them. A
# thread nobody ever resumes never collects its note, so the notes are capped
# rather than trusted to be read.
_CODEX_ABANDONED_THREADS = 64


class _Closed:
    """What the reader puts in every inbox when the app-server's stdout ends.

    A turn blocked on its queue has to be woken by something; `None` is a
    value the protocol could plausibly carry, so this is a type of its own.
    """


_CODEX_CLOSED = _Closed()


class _Asked:
    """The mark a turn puts in its own inbox when it asks for a turn.

    Everything already queued behind it was said before this turn asked for
    anything, so none of it can be about this turn. Everything after it may
    be. The inbox is first in, first out and both threads write to it in
    order, so the mark separates the two exactly -- which a flag set at send
    time does not, because by then the earlier messages are already queued and
    are read after it.
    """


_CODEX_ASKED = _Asked()


class _TurnWatch:
    """One turn's completion, and how many callers are waiting to hear it."""

    def __init__(self) -> None:
        self.done = threading.Event()
        self.watchers = 0


# Only one Codex app-server is ever wanted, so only one turn at a time may go
# looking for one. Without this, two tabs sending their first Codex message
# together both find the pool empty, both launch a server, and the second one
# handed back displaces -- and stops -- the first, killing a live turn.
_CODEX_START_LOCK = threading.Lock()


def _unhandled_request(request_id: object) -> dict:
    return {
        "id": request_id,
        "error": {"code": -32601, "message": "BlindPilot cannot handle this request yet"},
    }


def _declined_request(message: dict) -> dict:
    """The reply that says no to a server request nobody is going to answer.

    Codex holds an unanswered request id open, so silence is not the same as
    refusal. Declining is: the turn it belongs to was interrupted, and the
    person is not going to be shown a question from it.
    """
    method = str(message.get("method") or "")
    request_id = message.get("id")
    if method == "item/tool/requestUserInput":
        questions = _codex_questions((message.get("params") or {}).get("questions"))
        answers: dict[str, dict] = {
            question.id or question.question: {"answers": []} for question in questions
        }
        return {"id": request_id, "result": {"answers": answers}}
    if method == "item/permissions/requestApproval":
        return {"id": request_id, "result": {"permissions": {}}}
    if method.endswith("requestApproval"):
        return {"id": request_id, "result": {"decision": "decline"}}
    if method == "mcpServer/elicitation/request":
        return {"id": request_id, "result": {"action": "cancel", "content": None}}
    return _unhandled_request(request_id)


class CodexServer:
    """One ``codex app-server`` process, shared by every tab using Codex.

    The app-server multiplexes: several threads live in one process, keyed by
    threadId, which is what lets one server serve every tab instead of one per
    tab. Replies are routed back to whichever turn asked, by request id.
    """

    def __init__(self, proc: object) -> None:
        self.proc = proc
        # Two locks, never held together. `_write_lock` guards only the
        # stdin write+flush pair, so a wedged app-server blocking on flush
        # cannot also block every other tab's `next_id()`. `_state_lock`
        # guards only in-process bookkeeping, the id counter and the routing
        # tables. A turn registers its reply queue before sending, and taking
        # the lock `send` uses for I/O there would self-deadlock.
        self._write_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._next_id = 10
        # request id -> the queue the waiting turn is reading
        self._waiting: dict[int, "queue.Queue[object]"] = {}
        # Of those, the requests whose reply names a thread to subscribe.
        self._thread_replies: set[int] = set()
        # threadId -> the queue that conversation's turn is reading. Only ever
        # holds conversations somebody is reading right now: a message for a
        # thread with no entry belongs to a turn that has ended, and creating
        # an entry for it would both leak and replay it into the next turn.
        self._threads: dict[str, "queue.Queue[object]"] = {}
        # turnId -> the completion the reader reports, and its watchers.
        self._turns: dict[str, _TurnWatch] = {}
        # threadId -> the turns given up on it that may still be generating.
        # Written when a cancel could not be confirmed, read by the next turn
        # to resume that conversation, and cleared as it is read.
        self._abandoned: dict[str, set[str]] = {}
        # Bounded, because this list now belongs to a process that outlives
        # thousands of turns rather than dying with one of them.
        self._stderr: "collections.deque[str]" = collections.deque(maxlen=_CODEX_STDERR_LINES)
        # How many lines have ever been written, which is what lets a turn
        # read only its own: the deque forgets, so a position in it is not a
        # position in the stream.
        self._stderr_written = 0
        self._readers: list[threading.Thread] = []
        self._stderr_reader: Optional[threading.Thread] = None
        self._closed = False
        self._read_error = ""
        # How many turns are speaking through this process right now.
        self._borrowers = 0
        # The ChatGPT-plan account this process renews its token for, or 0.
        self.plan_account_id = 0
        # What is running here, for a failure that depends on it. The version is
        # the process's own: the file may have been updated under it since.
        self.binary = ""
        self.version = ""

    # ----- lifetime -----

    def start_readers(self) -> None:
        """Read this process's stdout and stderr for as long as it lives.

        One thread per pipe per *process*, not per turn: the app-server
        multiplexes, so a turn that read stdout itself would swallow every
        other tab's notifications.
        """
        if getattr(self.proc, "stdout", None) is not None:
            reader = threading.Thread(target=self._read_stdout, name="codex-stdout", daemon=True)
            self._readers.append(reader)
            reader.start()
        else:
            self._close("")
        if getattr(self.proc, "stderr", None) is not None:
            stderr_reader = threading.Thread(
                target=self._read_stderr, name="codex-stderr", daemon=True
            )
            self._stderr_reader = stderr_reader
            self._readers.append(stderr_reader)
            stderr_reader.start()

    def alive(self) -> bool:
        poll = getattr(self.proc, "poll", None)
        return poll is not None and poll() is None

    def next_id(self) -> int:
        with self._state_lock:
            self._next_id += 1
            return self._next_id

    def send(self, message: dict) -> bool:
        stdin = getattr(self.proc, "stdin", None)
        if stdin is None:
            return False
        try:
            data = json.dumps(message, ensure_ascii=False) + "\n"
            with self._write_lock:
                stdin.write(data)
                stdin.flush()
            return True
        except (OSError, ValueError):
            return False

    # ----- routing -----

    def expect(
        self, request_id: int, listener: "queue.Queue[object]", *, binds_thread: bool = False
    ) -> None:
        """Send this request's reply to that queue. Register before sending.

        `binds_thread` also subscribes the conversation the reply names.
        `thread/start` and `thread/resume` both answer with the conversation's
        id (both `required: ["thread", ...]` in the app server's own schema),
        and the reader binds that conversation to this queue *before* it hands
        the reply on. Everything arrives on one stdout read by one thread, so
        any message routed after that reply finds the binding already in place,
        and nothing has to be buffered for a thread nobody is reading yet.

        Messages routed *before* the reply are a different matter: a threadId
        nothing is bound to yet is dropped. In practice the only notification
        Codex sends between creating a thread and answering for it is
        `mcpServer/startupStatus/updated`, which this worker ignores.
        """
        with self._state_lock:
            closed = self._closed
            if not closed:
                self._waiting[request_id] = listener
                if binds_thread:
                    self._thread_replies.add(request_id)
        if closed:
            listener.put_nowait(_CODEX_CLOSED)

    def unexpect(self, request_ids: Sequence[int]) -> None:
        with self._state_lock:
            for request_id in request_ids:
                self._waiting.pop(request_id, None)
                self._thread_replies.discard(request_id)

    def attach(self, thread_id: str, listener: "queue.Queue[object]") -> None:
        """Read this conversation's notifications from that queue.

        Ordinarily `expect(..., binds_thread=True)` has already done this from
        the reply. This is the belt and braces for a turn that had to fall
        back to the session id it was given, and it is idempotent.
        """
        if not thread_id:
            return
        with self._state_lock:
            closed = self._closed
            if not closed:
                self._threads[thread_id] = listener
        if closed:
            listener.put_nowait(_CODEX_CLOSED)

    def detach_listener(self, listener: "queue.Queue[object]") -> None:
        """Stop reading every conversation bound to this queue.

        By identity rather than by id, because the id is exactly what a turn
        may not have. The reader binds the conversation the moment the reply
        names it; a turn cancelled between that routing and its own reading of
        the reply never learns the id, and detaching by an id it does not have
        would leave the binding there for the life of the process.
        """
        with self._state_lock:
            for thread_id in [k for k, v in self._threads.items() if v is listener]:
                del self._threads[thread_id]

    def borrow(self) -> None:
        """One more turn is speaking through this process."""
        with self._state_lock:
            self._borrowers += 1

    def give_back(self) -> None:
        with self._state_lock:
            self._borrowers = max(0, self._borrowers - 1)

    def borrower_count(self) -> int:
        """How many turns hold this process right now.

        Not the same as how many conversations are bound: a turn that has sent
        `thread/start` and is waiting for the reply holds the process without
        being bound to anything, and is exactly the turn that must not have it
        stopped underneath it.
        """
        with self._state_lock:
            return self._borrowers

    def watch_turn(self, turn_id: str) -> threading.Event:
        """The event the reader sets when this turn completes.

        Counted, because two watchers are ordinary: the turn's own thread
        registers when the turn starts, and a `cancel` on the window's thread
        registers again when it interrupts. The event goes when the last of
        them lets go, so a process that outlives thousands of turns does not
        accumulate one of these for each.
        """
        with self._state_lock:
            watch = self._turns.get(turn_id)
            if watch is None:
                watch = _TurnWatch()
                self._turns[turn_id] = watch
            watch.watchers += 1
            if self._closed:
                watch.done.set()
            return watch.done

    def forget_turn(self, turn_id: str) -> None:
        with self._state_lock:
            watch = self._turns.get(turn_id)
            if watch is None:
                return
            watch.watchers -= 1
            if watch.watchers <= 0:
                del self._turns[turn_id]

    def read_error(self) -> str:
        """Why the reader stopped, if it stopped on an error rather than EOF."""
        with self._state_lock:
            return self._read_error

    def stderr_mark(self) -> int:
        """Where a turn's own stderr begins, to be read back with `stderr_since`."""
        with self._state_lock:
            return self._stderr_written

    def stderr_since(self, mark: int) -> list[str]:
        """Only the lines written after that mark.

        A held process explains itself for every turn it ever runs. Reporting
        a death at turn fifty with a warning from turn three is a wrong reason
        spoken aloud to somebody who cannot scroll back and check.
        """
        with self._state_lock:
            fresh = self._stderr_written - mark
            if fresh <= 0:
                return []
            lines = list(self._stderr)
        return lines[-fresh:] if fresh < len(lines) else lines

    def abandon_turn(self, thread_id: str, turn_id: str) -> None:
        """Remember that this turn was given up while it may still be running.

        Kept on the process rather than the worker, because the worker is one
        turn and the thing that has to act on it is the next one. An
        interrupt Codex never confirmed leaves a turn generating, and its
        words arriving mid-way through the next prompt's turn used to be
        appended to that prompt's answer.
        """
        if not thread_id or not turn_id:
            return
        with self._state_lock:
            self._abandoned.setdefault(thread_id, set()).add(turn_id)
            while len(self._abandoned) > _CODEX_ABANDONED_THREADS:
                # A conversation nobody ever resumes would otherwise keep its
                # note for the life of the process. Oldest first: dicts keep
                # insertion order, and the newest note is the one still live.
                self._abandoned.pop(next(iter(self._abandoned)))

    def take_abandoned_turns(self, thread_id: str) -> set[str]:
        """The turns given up on this conversation, cleared as they are read."""
        with self._state_lock:
            return self._abandoned.pop(thread_id, set())

    def await_last_words(self, timeout: float) -> None:
        """Let the final line of stderr land before a turn reports the death."""
        reader = self._stderr_reader
        if reader is not None:
            reader.join(timeout=timeout)

    def _read_stdout(self) -> None:
        stdout = getattr(self.proc, "stdout", None)
        if stdout is None:
            self._close("")
            return
        try:
            for raw in stdout:
                try:
                    message = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(message, dict):
                    continue
                try:
                    self._route(message)
                except Exception as exc:
                    # One message nobody anticipated must not be read as the
                    # stream breaking: this reader serves every tab, and
                    # closing here would end all of their turns at once. It is
                    # written down, though: the turn that message was for now
                    # waits on a reply that will not come, and without a record
                    # the only sign of it is a turn that ends at the reaper a
                    # quarter of an hour later. Method and id only -- what the
                    # message was about is not this log's business.
                    try:
                        logging.getLogger("blindpilot.codex").warning(
                            "dropped an app-server message that could not be routed: "
                            "method=%r id=%r (%s)",
                            message.get("method"),
                            message.get("id"),
                            type(exc).__name__,
                        )
                    except Exception:
                        pass
                    continue
        except Exception as exc:
            # Whatever broke the pipe is the reason every turn on this server
            # is about to end, so it is carried rather than lost to a thread
            # nobody joins.
            self._close(tr("BlindPilot stopped reading Codex: {error}", error=exc))
            return
        self._close("")

    def _read_stderr(self) -> None:
        # Its own reader, not `process_utils.read_stderr_lines`: the cursor a
        # turn uses to read only its own stderr counts every line, so capping
        # the list would make that cursor skip the lines the cap dropped.
        stderr = getattr(self.proc, "stderr", None)
        if stderr is None:
            return
        try:
            for line in stderr:
                if line.strip():
                    with self._state_lock:
                        self._stderr.append(line.strip())
                        self._stderr_written += 1
        except Exception:
            # stderr is only ever read for the reason a turn failed; failing
            # to read it must not become a second failure of its own.
            pass

    def _route(self, message: dict) -> None:
        method = message.get("method")
        if method is None:
            # A reply. Only the turn that asked wants it.
            opened = message.get("result")
            agent = opened.get("userAgent") if isinstance(opened, dict) else None
            if isinstance(agent, str) and not self.version:
                # `initialize` answers "blindpilot/0.180.0 (Fedora ...) ...".
                self.version = agent.partition("/")[2].partition(" ")[0]
            request_id = message.get("id")
            waiting = None
            if isinstance(request_id, int):
                with self._state_lock:
                    waiting = self._waiting.pop(request_id, None)
                    binds = request_id in self._thread_replies
                    self._thread_replies.discard(request_id)
                    if waiting is not None and binds and not self._closed:
                        result = message.get("result")
                        thread = result.get("thread") if isinstance(result, dict) else None
                        # Shape-checked at every step. This runs on the one
                        # reader thread, and anything raised here would be
                        # caught as a broken stream and end every tab's turn,
                        # where the same malformed reply parsed in a worker
                        # only ever ended that worker's own.
                        thread_id = str(thread.get("id") or "") if isinstance(thread, dict) else ""
                        if thread_id:
                            self._threads[thread_id] = waiting
            if waiting is not None:
                waiting.put_nowait(message)
            return
        params = message.get("params")
        if not isinstance(params, dict):
            params = {}
        if method == "turn/completed":
            turn = params.get("turn")
            turn_id = str((turn or {}).get("id") or "") if isinstance(turn, dict) else ""
            with self._state_lock:
                watch = self._turns.get(turn_id)
            if watch is not None:
                watch.done.set()
        thread_id = str(params.get("threadId") or "")
        listener: Optional["queue.Queue[object]"] = None
        with self._state_lock:
            if self._closed:
                return
            if thread_id:
                item = params.get("item")
                if isinstance(item, dict) and item.get("type") == "subAgentActivity":
                    # Bound here, not by the turn: the agent may speak, or ask
                    # permission, before the turn has read this message.
                    agent, parent = item.get("agentThreadId"), self._threads.get(thread_id)
                    if agent and parent is not None:
                        self._threads.setdefault(str(agent), parent)
                # Nobody reading means the turn it belongs to has ended -- a
                # trailing delta or a `turn/completed` for a turn that was
                # interrupted. Keeping it would hand the *next* turn on this
                # conversation somebody else's ending to act on.
                listener = self._threads.get(thread_id)
            elif len(self._threads) == 1:
                # `threadId` is required on every notification and every server
                # request this worker acts on (checked against the app server's
                # own `generate-json-schema` for 0.149.1). What is left without
                # one is process-wide -- `configWarning`, `thread/started` --
                # and with a single conversation open there is no ambiguity
                # about who should hear it. With more than one there is, so an
                # unnamed message is dropped rather than told to the wrong tab.
                listener = next(iter(self._threads.values()))
        if listener is None:
            if method and "id" in message:
                # A request, though, must still be answered. Codex holds the
                # id open until it is, and the turn it belongs to never ends.
                # Outside the state lock: send takes the write lock, and the
                # two are never held together.
                self.send(_declined_request(message))
            return
        listener.put_nowait(message)

    def _close(self, error: str) -> None:
        """Wake everyone waiting on this server and say why, once."""
        with self._state_lock:
            if self._closed:
                return
            self._closed = True
            self._read_error = error
            listeners = list(self._waiting.values()) + list(self._threads.values())
            # Replies can no longer arrive, and no further notification can be
            # routed, so nothing is left to deliver to either.
            self._waiting.clear()
            self._thread_replies.clear()
            self._threads.clear()
            # stdout has ended, so this process is finished with every turn it
            # was running. Saying so lets a cancel racing the death answer at
            # once instead of spending its whole verify budget on a pipe that
            # will never speak again.
            turns = list(self._turns.values())
        for listener in listeners:
            listener.put_nowait(_CODEX_CLOSED)
        for watch in turns:
            watch.done.set()

    def confirm_interrupt(self, thread_id: str, turn_id: str, timeout: float) -> bool:
        """Wait for Codex to say the turn stopped. Overridden in tests.

        This runs on the thread that called `cancel`, not the turn's own, so
        it must not read the message loop: it waits on the event the shared
        reader sets when it sees `turn/completed` for this turn id. Returning
        False means nothing confirmed, which is what makes "interrupt, verify,
        abandon the thread if unsure" a decision rather than a guess.
        """
        done = self.watch_turn(turn_id)
        try:
            return done.wait(timeout)
        finally:
            self.forget_turn(turn_id)

    def interrupt(self, thread_id: str, turn_id: str, timeout: float) -> bool:
        """Ask Codex to stop this turn and say whether it confirmed."""
        if not thread_id or not turn_id:
            return False
        # Held across the send, so a completion arriving the instant the
        # interrupt lands is not missed, and given back either way: the caller
        # may be `cancel`, which has no turn of its own to clean up after.
        self.watch_turn(turn_id)
        try:
            if not self.send(
                {
                    "method": "turn/interrupt",
                    "id": self.next_id(),
                    "params": {"threadId": thread_id, "turnId": turn_id},
                }
            ):
                return False
            return self.confirm_interrupt(thread_id, turn_id, timeout)
        finally:
            self.forget_turn(turn_id)

    def stop(self) -> None:
        try:
            with _no_plan_renewal(self.plan_account_id):
                process_utils.end_process_group(self.proc, timeout=2)
        finally:
            # Both happen even when the process had already exited: waiting
            # turns must still be woken, and the pipe handles must still be
            # released.
            self._close("")
            process_utils._close_process_pipes(self.proc)


@contextlib.contextmanager
def _no_plan_renewal(account_id: int) -> Iterator[None]:
    """Keep a plan account's token command from being killed halfway.

    Codex runs that command as its own child, so stopping Codex stops it too.
    Between OpenAI spending the old refresh token and the new one being saved,
    that signs the account out. The command holds this lock for that stretch.
    """
    with contextlib.ExitStack() as held:
        if account_id:
            from accessible_ai.providers import chatgpt

            try:
                held.enter_context(
                    chatgpt._cross_process_refresh_lock(account_id, PLAN_STOP_WAIT_SECONDS)
                )
            except (chatgpt.ChatGPTError, OSError):
                # An unreachable sign-in service must not keep Codex running.
                pass
        yield


def _app_version() -> str:
    """BlindPilot's version, for the clientInfo Codex logs.

    Read off the window's module when it is loaded rather than imported from
    it, because that module imports this one.
    """
    app = sys.modules.get("blindpilot_app")
    return str(getattr(app, "APP_VERSION", "") or "unknown")


def _run_token_command(command: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """Run the plan-token command once and hand back what it printed and said."""
    return subprocess.run(
        list(command),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=PLAN_TOKEN_TIMEOUT_MS / 1000.0,
        **process_utils.no_window_kwargs(),
    )


def _plan_token_failure(account: PlanAccount, reason: str) -> str:
    return tr(
        "The ChatGPT-plan account {label} could not be used for Codex: "
        "its token command failed. {reason}",
        label=account.label,
        reason=reason,
    )


def _plan_token_or_report(account: PlanAccount) -> None:
    """Fetch a token now, so a broken credential is reported instead of a turn.

    Codex runs this same command itself before each request, and a failure there
    reaches the person as a turn that came back with nothing said. Running it
    here makes the failure an error naming the account, before any process is
    started. It costs one process and its exchange; the chat path refreshes
    again when it first asks, since nothing but the stored record is shared.
    """
    command = plan_token_command(account.account_id)
    try:
        done = _run_token_command(command)
    except subprocess.TimeoutExpired as exc:
        # str(exc) is the whole argv, which a screen reader then reads out.
        raise PlanTokenError(
            _plan_token_failure(
                account,
                tr(
                    "It did not answer within {minutes} minutes. "
                    "The system keyring may be locked and waiting for its password.",
                    minutes=PLAN_TOKEN_TIMEOUT_MS // 60_000,
                ),
            )
        ) from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise PlanTokenError(_plan_token_failure(account, str(exc).strip())) from exc
    printed = (done.stdout or "").strip()
    if done.returncode == 0 and printed:
        return
    said = [line.strip() for line in (done.stderr or "").splitlines() if line.strip()]
    reason = said[-1].removeprefix("error:").strip() if said else ""
    raise PlanTokenError(
        _plan_token_failure(
            account,
            reason or tr("it exited with {code} and printed no token", code=done.returncode),
        )
    )


def _start_codex_server(
    binary: str = "", plan_account: Optional[PlanAccount] = None, api_key: str = ""
) -> CodexServer:
    """Launch the shared app-server. Raises OSError if it cannot be started.

    Given a ``plan_account``, the server runs on that ChatGPT-plan account: it is
    pointed at OpenAI's Responses endpoint and runs ``plan_token_command`` to
    obtain its own bearer token. Without one, Codex uses whatever login the user
    already has, which is the behaviour every existing setup relies on.
    """
    binary = binary or find_backend_cli(BACKEND_CODEX) or ""
    if not binary:
        raise OSError(tr("Codex is not installed. Run: npm install -g @openai/codex"))
    server_binary = _codex_app_server_binary(binary)
    plan: tuple[str, ...] = ()
    env = subprocess_env(server_binary)
    if api_key:
        # API credits: an OpenAI key, sent only to api.openai.com, on a
        # process of its own so the ChatGPT sign-in is left as it is.
        import api_credits

        plan = api_credits.codex_args()
        env = api_credits.codex_env(env, api_key)
    elif plan_account is not None:
        _plan_token_or_report(plan_account)
        plan = codex_plan_args(plan_account.account_id)
    # Browser use: without an access host Codex's Computer Use plugin refuses
    # every browser call (see codex_browser).
    import codex_browser

    env.update(codex_browser.env())
    proc = owned_popen(
        [server_binary, *plan, *codex_question_args(), "app-server", "--stdio"],
        cwd=str(Path.home()),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
        encoding="utf-8",
        errors="replace",
        env=env,
        # npm's `codex` is a Node launcher that runs the real Codex as a child
        # of its own; stopping only the launcher leaves that child holding the
        # app-server session.
        **process_utils.own_group_kwargs(),
        **process_utils.no_window_kwargs(),
    )
    server = CodexServer(proc)
    server.binary = binary
    if plan_account is not None and not api_key:
        server.plan_account_id = plan_account.account_id
    server.start_readers()
    return server


def codex_adapter() -> backend_pool.Adapter:
    """How the pool starts, checks, interrupts and stops Codex."""

    def alive(server: object) -> bool:
        return bool(cast(CodexServer, server).alive())

    def stop(server: object) -> None:
        cast(CodexServer, server).stop()

    def busy(server: object) -> bool:
        # Borrowing, not reading: a turn that has sent `thread/start` and is
        # waiting for the reply holds the process while bound to no
        # conversation at all, and is exactly the turn the reaper must not
        # stop the process underneath.
        return cast(CodexServer, server).borrower_count() > 0

    return backend_pool.Adapter(
        alive=alive,
        # The pool's generic interrupt has no turn to name. Codex's cancel path
        # goes through CodexServer.interrupt with the ids it holds; reaching
        # here means nothing could be confirmed.
        interrupt=lambda _server, _timeout: False,
        stop=stop,
        busy=busy,
    )


class _TurnWorker(threading.Thread):
    """What every turn in this module is built on, whichever backend runs it.

    The provider workers differ in how they talk to a provider, not in how
    a turn starts and stops: each is handed the same message, conversation and
    six callbacks, each has to say why it stopped exactly once, and each has to
    report a crash rather than leave the window silent with Send re-enabled.
    Written out per backend, that scaffold was three copies, and a fix to one
    of them was a fix to one third of the app.

    A subclass supplies `_do_run` (the turn itself), `_setup` for the fields
    its own protocol needs, and, if it borrowed anything, `_teardown`. It does
    not restate the signature: the window builds whichever worker the backend
    chose from one set of arguments, and writing that set out once is what
    keeps the three of them interchangeable.
    """

    # This backend as `BACKENDS` names it: the diagnostics record is filed
    # under it, and a crash report calls the provider by its label.
    _backend = ""

    def __init__(
        self,
        prompt: str,
        session_id: Optional[str],
        cwd: str,
        permission_mode: str,
        *,
        model: str = "",
        effort: str = "",
        compact: bool = False,
        attachments: tuple[str, ...] = (),
        on_session: Callable[[str], None],
        on_started: Callable[[], None],
        on_activity: Callable[[str, str], None],
        on_complete: Callable[[str], None],
        on_failed: Callable[[str], None],
        on_done: Callable[[], None],
        on_question: Optional[questions.AskQuestions] = None,
        on_permission: Optional[Callable[[str, dict, list], dict]] = None,
        on_subagent: Optional[SubagentReport] = None,
        plan_account: object = UNBOUND,
        fork_source: str = "",
        fork_at: str = "",
        api_key: str = "",
        service_tier: str = "",
        skills: tuple[tuple[str, str], ...] = (),
        request: Optional[tuple[str, dict]] = None,
        profile: str = "",
    ) -> None:
        super().__init__(daemon=True)
        self._prompt = prompt
        self._session_id = session_id
        self._cwd = cwd
        self._permission_mode = permission_mode
        self._model = model
        self._effort = effort
        # Compaction is a request of its own rather than a message, so this
        # turn summarises the conversation instead of adding to it. Backends
        # that cannot compact are never asked to (see `supports_compaction`).
        self._compact = compact
        # Files handed to the turn itself rather than written into the prompt.
        # Only the backends that take them read this; the rest never see one.
        self._attachments = list(attachments or [])
        self._on_session = on_session
        self._on_started = on_started
        self._on_activity = on_activity
        self._on_complete = on_complete
        self._on_failed = on_failed
        self._on_done = on_done
        self._on_question = on_question
        self._on_permission = on_permission
        self._on_subagent = on_subagent or ignore_subagents
        # The Account the turn's conversation is bound to, or `UNBOUND` to take
        # the saved choice. Only Codex reads this; the rest never see one. It
        # is `object` because `None` is itself a binding -- Codex's own login.
        self._plan_account = plan_account
        # An OpenAI key the turn is charged to (api_credits); only Codex reads it.
        self._api_key = api_key
        # Codex only: the speed tier, the skills the message names, and the
        # request (a review, a goal) that starts the turn instead of a message.
        self._service_tier = service_tier
        self._skills = skills
        self._request = request
        # A named Codex permission profile used in place of the mode's sandbox.
        self._profile = profile
        self._fork_source = fork_source
        self._fork_at = fork_at
        self._cancelled = False
        # Set once the turn's ending has been reported, whichever way it
        # ended. The first account of a failure is the one that can be acted
        # on; a crash while cleaning up after it is not worth speaking over
        # the top of it. An Event rather than a flag because either thread can
        # get there first -- a turn can end on the reader while the window's
        # own thread is failing it.
        self._settled = threading.Event()
        self._accepting_input = threading.Event()
        self._setup()

    def _setup(self) -> None:
        """The state this backend's turn needs on top of the shared fields."""

    def accepting_input(self) -> bool:
        return self._accepting_input.is_set() and not self._cancelled

    def _fail(self, message: str) -> None:
        """Report why the turn ended, once."""
        if self._settled.is_set():
            return
        self._settled.set()
        diagnostics.log_unfinished_turn(
            self._backend,
            session_id=self._session_id or "(new)",
            permission_mode=self._permission_mode,
            model=self._model or "(default)",
            cancelled=self._cancelled,
            detail=message,
        )
        self._on_failed(message)

    def run(self) -> None:
        try:
            self._do_run()
        except Exception as exc:
            # `finally` re-enables Send and stops the progress earcon either
            # way, so anything thrown here used to end the turn exactly as a
            # finished one ends - with no answer and nothing said. The
            # traceback went to a stderr the windowed build does not have.
            self._fail(
                tr(
                    "BlindPilot stopped reading {backend_label}: {error}",
                    backend_label=backend_label(self._backend),
                    error=exc,
                )
            )
        finally:
            self._accepting_input.clear()
            self._teardown()
            self._on_done()

    def _do_run(self) -> None:
        """The turn itself. Every subclass has one."""
        raise NotImplementedError

    def _teardown(self) -> None:
        """Let go of whatever this turn borrowed, however it ended."""


def subagent_finished_line(status: str) -> str:
    """What an agent's log says at its end when the agent itself said nothing."""
    said = {
        SUBAGENT_COMPLETED: "Finished: completed",
        SUBAGENT_FAILED: "Finished: failed",
        SUBAGENT_STOPPED: "Finished: stopped",
    }.get(status)
    return tr(said) if said else tr("Finished: {status}", status=status)


def auto_review_line(params: dict) -> str:
    """What Codex's automatic approval review decided, in one sentence.

    ``item/autoApprovalReview/completed`` (codex-cli 0.164.0, marked unstable):
    ``review`` holds the status, risk level and rationale; ``action`` what was
    asked for. Still in progress, or a shape this does not know, says nothing.
    """
    review = params.get("review")
    action = params.get("action")
    if not isinstance(review, dict):
        return ""
    verdict = {
        "approved": "Automatic review approved {what}",
        "denied": "Automatic review denied {what}",
        "timedOut": "Automatic review timed out on {what}",
        "aborted": "Automatic review stopped reviewing {what}",
    }.get(str(review.get("status") or ""))
    if not verdict:
        return ""
    what = tr("a request")
    if isinstance(action, dict):
        kind = action.get("type")
        if kind == "command" and action.get("command"):
            command = subagent_line(codex_command(action["command"]), 120)
            what = tr("running {command}", command=command)
        elif kind == "execve" and action.get("program"):
            what = tr("running {command}", command=action["program"])
        elif kind == "applyPatch":
            what = tr("a file change")
        elif kind == "networkAccess" and action.get("host"):
            what = tr("network access to {host}", host=action["host"])
        elif kind == "mcpToolCall" and action.get("toolName"):
            what = tr("the {tool} tool", tool=action["toolName"])
        elif kind == "writeStdin":
            what = tr("input to a running command")
        elif kind == "requestPermissions":
            what = tr("extra permissions")
    line = tr(verdict, what=what)
    risk = review.get("riskLevel")
    if isinstance(risk, str) and risk:
        known = {"low": ", low risk", "medium": ", medium risk", "high": ", high risk"}
        line += tr(known[risk]) if risk in known else tr(", {risk} risk", risk=risk)
    rationale = review.get("rationale")
    if isinstance(rationale, str) and rationale.strip():
        line += f": {subagent_line(rationale, 200)}"
    return line + ("" if line.endswith(".") else ".")


def codex_command(command: object) -> str:
    """A command as it was written, without the shell Codex wraps it in.

    Only an exact shell, options, script shape is unwrapped, so nothing that
    will run is ever left out of what is read aloud.
    """
    if isinstance(command, list):
        command = shlex.join(map(str, command))
    text = str(command or "")
    try:
        parts = shlex.split(text)
    except ValueError:
        return text
    if len(parts) < 3 or parts[-2] not in ("-Command", "-c", "-lc"):
        return text
    shell = re.split(r"[\\/]", parts[0])[-1].lower().removesuffix(".exe")
    if shell not in ("pwsh", "powershell", "bash", "zsh", "sh"):
        return text
    if any(part not in ("-NoProfile", "-NoLogo", "-l") for part in parts[1:-2]):
        return text
    return parts[-1]


def _codex_item_label(item: dict) -> str:
    """The line that says what a Codex item is doing as it starts, or nothing."""
    kind = item.get("type")
    if kind == "commandExecution":
        command = codex_command(item.get("command"))
        return tr("Running: {command}", command=command) if command else tr("Running: command")
    if kind == "fileChange":
        changes = item.get("changes") or []
        paths = [str(c.get("path")) for c in changes if isinstance(c, dict) and c.get("path")]
        return tr("Editing {short}", short=", ".join(paths)) if paths else tr("Editing files")
    if kind == "mcpToolCall":
        return tr(
            "Using {server}: {tool}",
            server=item.get("server") or "MCP",
            tool=item.get("tool") or tr("tool"),
        )
    if kind == "webSearch":
        return tr("Searching the web: {query}", query=item.get("query") or "").strip()
    if kind == "imageView":
        path = item.get("path")
        return tr("Viewing {path}", path=path) if path else tr("Viewing image")
    if kind == "enteredReviewMode":
        review = item.get("review")
        return tr("Reviewing {review}", review=review) if review else tr("Reviewing changes")
    if kind == "contextCompaction":
        return tr("Compacting the conversation")
    if kind == "dynamicToolCall":
        tool = item.get("tool")
        return tr("Calling {tool}", tool=tool) if tool else tr("Calling a dynamic tool")
    if kind == "imageGeneration":
        return tr("Generating an image")
    return ""


#: The app-server notifications BlindPilot turns into spoken notices. Every
#: other notification is either handled by name in the worker's loop or is
#: progress nobody needs read aloud.
CODEX_NOTICE_METHODS = frozenset(
    {
        "model/rerouted",
        "model/safetyBuffering/updated",
        "model/verification",
        "guardianWarning",
        "deprecationNotice",
        "hook/completed",
        "mcpServer/startupStatus/updated",
        "error",
    }
)


def _notice_text(value: object) -> str:
    """One notification field as a single spoken line, or nothing."""
    if isinstance(value, str):
        return " ".join(value.split())
    if isinstance(value, dict):
        for key in ("message", "text", "summary"):
            text = _notice_text(value.get(key))
            if text:
                return text
    return ""


def codex_notice_lines(method: str, params: object, *, buffering_said: bool = False) -> list[str]:
    """The spoken notice for one Codex notification, or nothing.

    Pure: the worker owns the one piece of state (buffering is said once
    per turn) and passes it in as ``buffering_said``. Notifications that
    carry no news for a listener -- a hook that ran fine, an MCP server
    that started, an error Codex is not retrying -- return nothing.
    """
    if not isinstance(params, dict):
        return []
    if method == "model/rerouted":
        came = _notice_text(params.get("fromModel") or params.get("from"))
        went = _notice_text(params.get("toModel") or params.get("to"))
        if came and went:
            return [tr("Model rerouted from {came} to {went}", came=came, went=went)]
        return [tr("Model rerouted to a different model")]
    if method == "model/safetyBuffering/updated":
        if params.get("showBufferingUi") is not True or buffering_said:
            return []
        faster = _notice_text(params.get("fasterModel"))
        if faster:
            return [
                tr(
                    "Safety buffering: {faster} is answering while the reply is checked",
                    faster=faster,
                )
            ]
        return [tr("Safety buffering is on for this reply")]
    if method == "model/verification":
        detail = _notice_text(
            params.get("summary") or params.get("verification") or params.get("status")
        )
        return [
            tr("Model verification: {detail}", detail=detail)
            if detail
            else tr("Model verification updated")
        ]
    if method == "guardianWarning":
        detail = _notice_text(params.get("message") or params.get("text"))
        return [
            tr("Guardian warning: {detail}", detail=detail)
            if detail
            else tr("Guardian warning from Codex")
        ]
    if method == "deprecationNotice":
        summary = _notice_text(params.get("summary"))
        details = _notice_text(params.get("details"))
        line = (
            tr("Deprecation notice: {summary}", summary=summary)
            if summary
            else tr("Deprecation notice from Codex")
        )
        if details and details != summary:
            line += f" {details}"
        return [line]
    if method == "hook/completed":
        run = params.get("run")
        run = run if isinstance(run, dict) else params
        status = str(run.get("status") or "")
        said = {
            "failed": ("Hook failed", "Hook {event} failed"),
            "blocked": ("Hook blocked", "Hook {event} blocked"),
            "stopped": ("Hook stopped", "Hook {event} stopped"),
        }.get(status)
        if said is None:
            return []
        event = _notice_text(run.get("eventName") or run.get("event") or run.get("name"))
        line = tr(said[1], event=event) if event else tr(said[0])
        message = _notice_text(run.get("statusMessage"))
        if message:
            line += f": {message}"
        entries = run.get("entries")
        texts = []
        if isinstance(entries, list):
            texts = [
                _notice_text(entry.get("text") or entry.get("message"))
                for entry in entries
                if isinstance(entry, dict)
            ]
        texts = [text for text in texts if text]
        if texts:
            line += " " + " ".join(texts)
        return [line]
    if method == "mcpServer/startupStatus/updated":
        if str(params.get("status") or "") != "failed":
            return []
        server = _notice_text(params.get("name") or params.get("server"))
        line = (
            tr("MCP server {server} failed to start", server=server)
            if server
            else tr("MCP server failed to start")
        )
        reason = _notice_text(params.get("error") or params.get("message"))
        if str(params.get("failureReason") or "") == "reauthenticationRequired":
            line += tr(". Sign-in is needed; use /mcp to reconnect")
        elif reason:
            line += f": {reason}"
        return [line]
    if method == "error":
        if params.get("willRetry") is not True:
            return []
        error = params.get("error")
        detail = _notice_text(error or params.get("message"))
        reason = _notice_text(error.get("additionalDetails")) if isinstance(error, dict) else ""
        if reason and reason != detail:
            detail = f"{detail}. {reason}" if detail else reason
        line = tr("Codex hit an error and will retry")
        return [f"{line}: {detail}" if detail else line]
    return []


def _line_change_counts(old: str, new: str) -> tuple[int, int]:
    """Lines added and removed between two versions of a block.

    A real diff rather than a count of the lines involved: replacing a
    twenty-line function to change two of its lines is a two-line edit, and
    "twenty added, twenty removed" would be a worse answer than none.
    """
    added = removed = 0
    matcher = difflib.SequenceMatcher(None, old.splitlines(), new.splitlines(), autojunk=False)
    for tag, old_start, old_end, new_start, new_end in matcher.get_opcodes():
        if tag in ("replace", "delete"):
            removed += old_end - old_start
        if tag in ("replace", "insert"):
            added += new_end - new_start
    return added, removed


def _lines_phrase(added: int, removed: int) -> str:
    """ ", 5 lines added, 3 removed" - or nothing at all.

    Appended to the line the tool call already has rather than spoken as a
    second one: this narration is long enough to fall behind on a fan-out
    without adding an utterance per edit. Halves that are zero are left out,
    because "0 removed" is a word said for no reason every time.
    """
    if added and removed:
        # "added" already carried the word "lines" when both are present.
        if added == 1:
            return tr(", 1 line added, {removed} removed", removed=removed)
        return tr(", {added} lines added, {removed} removed", added=added, removed=removed)
    if added:
        return tr(", 1 line added") if added == 1 else tr(", {added} lines added", added=added)
    if removed:
        if removed == 1:
            return tr(", 1 line removed")
        return tr(", {removed} lines removed", removed=removed)
    return ""


def _tool_use_label(name: str, params: dict) -> str:
    """One spoken line describing the tool Claude just invoked.

    This is the narration that answers "what is it doing right now" — the CLI
    does not forward thinking blocks in print mode, so the tool calls are the
    live signal. Phrased as an action ("Reading foo.py") rather than a raw tool
    name and JSON blob.
    """

    def first(*keys: str) -> str:
        for key in keys:
            value = params.get(key)
            if isinstance(value, str) and value.strip():
                return " ".join(value.split())
        return ""

    target = first("file_path", "path", "notebook_path")
    short = os.path.basename(target) if target else ""

    def text(key: str) -> str:
        value = params.get(key)
        return value if isinstance(value, str) else ""

    if name == "Read":
        return tr("Reading {short}", short=short) if short else tr("Reading a file")
    if name in ("Edit", "NotebookEdit", "MultiEdit"):
        # How much it changed is the only sense of scale available to somebody
        # who cannot see the diff, and "changed a line" and "rewrote the file"
        # are the same sentence without it.
        edits = params.get("edits")
        if isinstance(edits, list):
            added = removed = 0
            for edit in edits:
                if not isinstance(edit, dict):
                    continue
                one, two = edit.get("old_string"), edit.get("new_string")
                if isinstance(one, str) and isinstance(two, str):
                    more, fewer = _line_change_counts(one, two)
                    added += more
                    removed += fewer
        else:
            added, removed = _line_change_counts(text("old_string"), text("new_string"))
        where = tr("Editing {short}", short=short) if short else tr("Editing a file")
        return where + _lines_phrase(added, removed)
    if name == "Write":
        where = tr("Writing {short}", short=short) if short else tr("Writing a file")
        written = len(text("content").splitlines())
        if not written:
            return where
        return where + (tr(", 1 line") if written == 1 else tr(", {lines} lines", lines=written))
    if name in ("Bash", "PowerShell"):
        cmd = first("command")
        return (
            tr("Running: {command}", command=cmd)
            if cmd
            else tr("Running a {name} command", name=name)
        )
    if name in ("Grep", "Glob"):
        pattern = first("pattern")
        return tr("Searching for {pattern}", pattern=pattern) if pattern else tr("Searching")
    if name in ("WebFetch", "WebSearch"):
        what = first("url", "query")
        return tr("Fetching {what}", what=what) if what else tr("Searching the web")
    if name == "Task":
        task = first("description")
        return tr("Delegating: {task}", task=task) if task else tr("Delegating: a subtask")
    if name == "TodoWrite":
        return tr("Updating the task list")
    detail = first("description", "command", "query", "prompt")
    return (
        tr("Using {name}: {detail}", name=name, detail=detail)
        if detail
        else tr("Using {name}", name=name)
    )


_ANSI_RE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\)|[()][A-Z0-9])")


def _strip_terminal_noise(text: str) -> str:
    text = _ANSI_RE.sub("", text).replace("\r", "\n")
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _freebuff_chat_folders(cwd: str) -> list[Path]:
    """Every folder a FreeBuff chat for this workspace could be stored under."""
    root = Path.home() / ".config" / "manicode" / "projects"
    candidates = [root / Path(cwd).name / "chats", root / "chats"]
    try:
        candidates.extend(path for path in root.glob("*/chats") if path not in candidates)
    except OSError:
        pass
    return candidates


def _freebuff_chat_dirs(cwd: str) -> dict[str, float]:
    """Return known FreeBuff chat ids and modification times.

    FreeBuff derives its storage bucket from the Git root, which is not always
    the workspace basename supplied with ``--cwd``.  Search every chat bucket
    so a newly-created id can still be captured and resumed.
    """
    found: dict[str, float] = {}
    for folder in _freebuff_chat_folders(cwd):
        try:
            for path in folder.iterdir():
                if path.is_dir():
                    found[path.name] = max(found.get(path.name, 0.0), path.stat().st_mtime)
        except OSError:
            pass
    return found


def _freebuff_chat_path(cwd: str, session_id: str) -> Optional[Path]:
    """Locate one FreeBuff chat regardless of its Git-derived project bucket."""
    if not session_id:
        return None
    for folder in _freebuff_chat_folders(cwd):
        candidate = folder / session_id
        if candidate.is_dir():
            return candidate
    return None


def _freebuff_resume_chat_path(cwd: str, session_id: str) -> Optional[Path]:
    """The CLI only resumes IDs in this project's bucket; otherwise it falls back."""
    chat = _freebuff_chat_path(cwd, session_id)
    project = Path(cwd).resolve().name
    expected = Path.home() / ".config" / "manicode" / "projects" / project / "chats"
    return chat if chat is not None and chat.parent == expected else None


_FREEBUFF_INTERRUPTED = "[response interrupted]"
# The second is written instead of the first on a computer whose machine ID or
# hardware FreeBuff cannot read. It starts just as well.
_FREEBUFF_BOOT_FINGERPRINTS = (
    "Enhanced CLI fingerprint generated successfully",
    "Legacy fingerprint generated successfully as fallback",
)

# The model in the status line under the composer:
# " DeepSeek V4.1 Flash Fast • Balanced · ~\\project · /model to change · Chat: New chat"
_FREEBUFF_STATUS_MODEL_RE = re.compile(
    r"(?m)^\s*([^·•\n]+?)(?:\s+•[^·\n]*)?\s+·.*/model\s+to\s+change"
)

# The (chosen, used) pair last announced, so a swap is not repeated every turn.
_freebuff_model_told = ("", "")

# What FreeBuff's start screen says while it is waiting for a model to be
# chosen. The wording has moved between releases - the card was once labelled
# RECOMMENDED and is now introduced by a heading - so all of it is recognised:
# a chooser nobody answers is a terminal that never reaches its composer, and a
# message that is never sent.
_FREEBUFF_PICKER_RE = re.compile(r"(?i)RECOMMENDED|Start coding for free|See all \d+ models?")

# In the home folder, or one above it, FreeBuff asks for a project folder before
# anything else. The folder it was started in is already the one on offer, and
# its Open button takes a mouse click only: no key presses it (0.2.39).
_FREEBUFF_FOLDER_SCREEN = "Navigate to your project folder"
_FREEBUFF_OPEN_BUTTON_RE = re.compile(r"│ +(Open) +│")
_FREEBUFF_FOLDER_PATIENCE_SECONDS = 10.0
_FREEBUFF_FOLDER_MESSAGE = (
    "FreeBuff asked for a project folder and would not open this one. "
    "Press Choose Folder, pick a project folder, and send the message again."
)


def _freebuff_open_click(display: list[str]) -> str:
    """The mouse click that presses Open on the folder screen, or "" elsewhere."""
    if not any(_FREEBUFF_FOLDER_SCREEN in line for line in display):
        return ""
    for row in range(len(display), 0, -1):
        button = _FREEBUFF_OPEN_BUTTON_RE.search(display[row - 1])
        if button:
            place = f"\x1b[<0;{button.start(1) + 2};{row}"
            return f"{place}M{place}m"
    return ""


# Either phrase means the full model list is already on screen. 0.0.168 opens
# on the expanded list and says "Show fewer"; earlier releases opened on a
# recommended card with a "See all N models" entry. Navigating straight to a
# model is only correct on the expanded screen — on the collapsed one the
# first Down moves to that entry instead.
_FREEBUFF_PICKER_EXPANDED_RE = re.compile(r"(?i)show fewer|see all \d+ models?")

# The title FreeBuff draws on the box its `ask_user` tool opens. It is the one
# thing on that screen that is always there and never part of an answer, so it
# is what says a turn has stopped to ask something.
_FREEBUFF_QUESTION_MARKER = "Some questions for you"

# 0.0.180 draws each message in the transcript under a divider carrying the
# time it was sent, so a message is two lines rather than one. Measured on the
# release itself: "   [05:23 PM]" then "   Reply with the single word: pong".
# Dropping the message line and leaving the divider behind reads the time out
# as if the answer had said it.
_FREEBUFF_TIMESTAMP_RE = re.compile(r"^\[\d{1,2}:\d{2}\s*[AP]M\]$", re.IGNORECASE)

# A question in that box: collapsed (right-pointing) or open (down-pointing),
# numbered only when there is more than one.
_FREEBUFF_QUESTION_RE = re.compile(r"^([▼▶])\s*(?:\d+\.\s*)?(\S.*?)\s*$")

# One answer in the open question: a radio circle, or a checkbox where the
# question takes more than one answer.
_FREEBUFF_OPTION_RE = re.compile(r"^\s+([○●☐☑])\s+(\S.*?)\s*$")

# FreeBuff adds this entry itself, below the model's own options, and opens a
# text field when it is chosen. BlindPilot's dialog offers the same thing in
# its own words, so the entry is not repeated there.
_FREEBUFF_CUSTOM_LABEL = "Custom"

_FREEBUFF_MULTI_MARKER = "(Select multiple options)"

# The box's bottom-left corner, and the side it draws down both edges.
_FREEBUFF_BOX_BOTTOM = "╰"
_FREEBUFF_BOX_SIDE = "│"
_FREEBUFF_OPEN_MARK = "▼"
_FREEBUFF_CHECKBOXES = ("☐", "☑")

# Keys the box understands. Down moves through the answers, wrapping into the
# next question once it runs off the end of one; Enter chooses; Tab jumps to
# Submit; Escape closes the box, which FreeBuff reports to the model as the
# questions having been skipped.
_KEY_DOWN = "\x1b[B"
_KEY_ENTER = "\r"
_KEY_TAB = "\t"
_KEY_ESCAPE = "\x1b"

# Long enough for OpenTUI to repaint between keystrokes.
_FREEBUFF_KEY_SETTLE = 0.15

# FreeBuff's own tool takes at least one question and puts no ceiling on
# them; this is the point past which a box has stopped being a question
# and started being a loop.
_FREEBUFF_MAX_QUESTIONS = 8


def _freebuff_question_box(visible: str) -> list[str]:
    """The lines of FreeBuff's question box, with its border taken off."""
    lines = visible.split("\n")
    start = next(
        (index for index, line in enumerate(lines) if _FREEBUFF_QUESTION_MARKER in line),
        -1,
    )
    if start < 0:
        return []
    body: list[str] = []
    for line in lines[start + 1 :]:
        stripped = line.strip()
        if stripped.startswith(_FREEBUFF_BOX_BOTTOM):
            break
        if stripped.startswith(_FREEBUFF_BOX_SIDE):
            stripped = stripped[1:]
        if stripped.endswith(_FREEBUFF_BOX_SIDE):
            stripped = stripped[:-1]
        body.append(stripped.rstrip())
    return body


def _freebuff_open_question(visible: str) -> tuple[int, int, Optional[questions.Question]]:
    """(how many questions there are, which one is open, and that question).

    FreeBuff shows one question's answers at a time and keeps the rest folded
    away, so this reads whichever one is open. The count is what says how many
    more are still to come.
    """
    body = _freebuff_question_box(visible)
    if not body:
        return 0, -1, None
    total = 0
    open_index = -1
    text = ""
    options: list[questions.QuestionOption] = []
    multi = False
    for line in body:
        header = _FREEBUFF_QUESTION_RE.match(line)
        if header:
            if header.group(1) == _FREEBUFF_OPEN_MARK:
                if open_index >= 0:
                    # Two open questions at once is a half-drawn frame; keep
                    # the first, which is the one already read.
                    break
                open_index = total
                text = header.group(2)
                options = []
                multi = False
            total += 1
            continue
        if open_index < 0 or total != open_index + 1:
            continue
        if _FREEBUFF_MULTI_MARKER in line:
            multi = True
            continue
        option = _FREEBUFF_OPTION_RE.match(line)
        if option:
            if option.group(1) in _FREEBUFF_CHECKBOXES:
                multi = True
            options.append(questions.QuestionOption(option.group(2)))
    if open_index < 0 or not text:
        return total, -1, None
    if options and options[-1].label == _FREEBUFF_CUSTOM_LABEL:
        options = options[:-1]
    return (
        total,
        open_index,
        questions.Question(question=text, options=tuple(options), multi_select=multi),
    )


# How long a frame must hold still before it is read out. The terminal repaints
# in bursts, so this is only long enough to let one burst land whole.
_FREEBUFF_FRAME_SECONDS = 0.1

# Never wait longer than this to read out a finished sentence, however busy the
# repainting is. Text that arrives faster than the frames settle would otherwise
# never reach the listener until the turn ended.
_FREEBUFF_MAX_LAG_SECONDS = 0.4

# The longest a single FreeBuff turn is listened to. Reaching it is not the
# turn finishing, and is reported as what it is - see the end of `_do_run`.
_FREEBUFF_TURN_SECONDS = 60 * 60

# How long a starting FreeBuff may paint nothing at all before the message is
# given up on. This bounds the wait by silence rather than by the clock: any
# repaint at all -- a download progress bar, a splash, the model picker -- is
# progress and starts it again, so a slow first launch that is visibly doing
# something is never cut off. What it does catch is a FreeBuff that starts,
# connects, and then paints nothing ever again, which is what 0.0.163 does
# here: the turn's own deadline is an hour, so waiting that out cost the
# message and an hour of silence with it. Two minutes because a first launch
# downloads a 125MB FreeBuff and then unpacks it, and only the download half
# draws a progress bar.
_FREEBUFF_STARTUP_SILENCE_SECONDS = 120.0

# How long a painted composer is held for the boot's last log line. That line
# is wording FreeBuff changes, and a composer that has been up this long takes
# input whatever the log says: 0.2.39 took it in the frame it was painted.
_FREEBUFF_BOOT_HOLD_SECONDS = 5.0

# How long one of FreeBuff's own commands gets to start its agent. One that
# does not, such as /diagnostics, only prints, and the turn ends on that.
_FREEBUFF_COMMAND_SECONDS = 10.0

# How long a mid-turn drop is listened to before it is called. A session can
# rejoin on its own — the reconnection lands within a second when it does —
# and a turn abandoned at the first word of trouble would throw away work that
# a moment of patience would have saved.
_FREEBUFF_DROP_PATIENCE_SECONDS = 30.0

# How long the model picker is walked before the chosen model is given up on.
# The navigation above it is a fixed number of arrow keys, so this only ever
# elapses when the model is not on the cards at all — see the swap below.
_FREEBUFF_PICKER_PATIENCE_SECONDS = 5.0


def _screen_text(display: list[str]) -> str:
    """The screen without its blank edges.

    The first line keeps its indent. Indents are what tell reasoning from the
    answer, and a scrolled screen can start on the line they are measured from.
    """
    return "\n".join(line.rstrip() for line in display).strip("\n")


def _unwrap_screen_text(text: str) -> str:
    """Rejoin the lines the terminal broke, keeping the ones the answer meant.

    A captured frame is text laid out to the width of FreeBuff's box, so most of
    its newlines belong to the terminal rather than the answer.  Left in, every
    one of them reads as the end of a sentence, and the reading stops in the
    middle of a clause.  A line that runs the full width was broken because it
    ran out of room and continues below; a short one ended because the text did.
    """
    lines = [line.rstrip() for line in text.splitlines()]
    if len(lines) < 2:
        return text.strip()
    width = max(len(line) for line in lines)
    if width < 24:
        return text.strip()
    pieces: list[str] = []
    for index, line in enumerate(lines[:-1]):
        pieces.append(line)
        following = lines[index + 1]
        wrapped = bool(line) and bool(following) and len(line) >= width - 12
        pieces.append(" " if wrapped else "\n")
    pieces.append(lines[-1])
    return "".join(pieces).strip()


def _keyed(text: str, letters_only: bool = False) -> tuple[str, list[int]]:
    """A comparable form of ``text``, and where each kept character came from.

    Whitespace always goes, because the terminal decides where the answer
    breaks its lines and revises that as the text grows: the same words can be
    one line in one frame and two in the next. Dropping everything except
    letters and digits goes further, and makes the answer as the terminal drew
    it comparable with the Markdown it was drawn from.
    """
    kept: list[str] = []
    positions: list[int] = []
    for index, character in enumerate(text):
        if character.isspace() or (letters_only and not character.isalnum()):
            continue
        folded = character.casefold() if letters_only else character
        kept.append(folded)
        # One position per character of the *key*, not per character of the
        # text. `casefold` is not length-preserving - German "ss" comes from a
        # single letter, Turkish and the ligatures do the same - and a map with
        # one entry per input character then runs short, so the index used to
        # cut the answer pointed at the wrong letter or off the end entirely.
        positions.extend([index] * len(folded))
    # The sentinel, so an answer that was read out in full is still indexable.
    positions.append(len(text))
    return "".join(kept), positions


def _freebuff_typed(prompt: str) -> str:
    """The message as FreeBuff's composer has to be given it to send it.

    The composer reads some messages as something else (measured on 0.2.39): a
    lone "help", "new", "exit" or "logout" is a command, "!" opens a shell that
    never answers, and an @ mention at the very end leaves a file menu open
    that takes the Enter.
    """
    words = prompt.split()
    if not words:
        return prompt
    if len(words) == 1 and words[0].casefold() in ("help", "new", "exit", "logout"):
        return f"{words[0]}."
    if words == ["/review"]:
        return "/review the current changes"
    if prompt.lstrip().startswith("!") and prompt.strip() != "!":
        return f"Run this command and show me its output: {prompt.strip()[1:].strip()}"
    return f"{prompt} " if "@" in words[-1] else prompt


def _freebuff_echo(text: str) -> tuple[str, str]:
    """What to look for on screen for a message typed into FreeBuff.

    FreeBuff writes what it is given into the transcript as plain text, with
    nothing to mark it as the person's own words, so an echo is recognised by
    its content: the first line, which is what a transcript line is matched
    against, and the whole message reduced to letters and digits, which is what
    says whether the lines below that match are the rest of the echo or the
    reply's first line.
    """
    first = next((line.strip() for line in text.splitlines() if line.strip()), "")
    return first[:60], _keyed(text, letters_only=True)[0]


def _unspoken_tail(narrated: str, answer: str) -> str:
    """The part of the finished answer that was never read out.

    What was read came off the screen, laid out for a terminal; the finished
    answer comes from the saved chat, written as Markdown. Comparing only the
    letters and digits is what makes the two comparable, so that an answer
    which scrolled out of view while it was being written is still finished
    aloud, and one that was read in full is not read twice.
    """
    spoken_key, _spoken_positions = _keyed(narrated, letters_only=True)
    answer_key, positions = _keyed(answer, letters_only=True)
    if not answer_key:
        return ""
    if not spoken_key:
        return answer.strip()
    if answer_key.startswith(spoken_key):
        return answer[positions[len(spoken_key)] :].strip()
    if answer_key in spoken_key:
        return ""
    # The two do not line up at all, which means the reading was of something
    # else. Reading the answer again is better than never reading it.
    return answer.strip()


def _unspoken_parts(narrated: str, answer: str) -> list[str]:
    """What is left to read of the finished answer, in pieces that stand in it.

    The reading holds things the answer does not -- a progress line, a command
    and its output -- and misses what the screen draws its own way, such as a
    table. One difference used to have the whole answer read a second time, so
    where the two do not line up they are compared line by line. A line only
    counts as read where the reading began a line or carried straight on.
    """
    heard = _keyed(narrated, letters_only=True)[0]
    if _keyed(answer, letters_only=True)[0].startswith(heard):
        tail = _unspoken_tail(narrated, answer)
        return [tail] if tail else []
    spoken = ""
    starts = set()
    for line in narrated.splitlines():
        starts.add(len(spoken))
        spoken += _keyed(line, letters_only=True)[0]
    parts: list[str] = []
    missed: list[str] = []
    cursor = 0

    def flush() -> None:
        part = "".join(missed).strip()
        missed.clear()
        if part:
            parts.append(part)

    for line in answer.splitlines(keepends=True):
        key, positions = _keyed(line, letters_only=True)
        if not key:
            if missed:
                missed.append(line)
            continue
        # A link is drawn as its text alone.
        drawn = _keyed(re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", line), letters_only=True)[0]
        at = spoken.find(drawn, cursor)
        while at > cursor and at not in starts:
            at = spoken.find(drawn, at + 1)
        # Where the reading stopped partway through this very line, if it did.
        stopped = min(
            (
                start
                for start in {cursor, *starts}
                if cursor <= start < len(spoken) and key.startswith(spoken[start:])
            ),
            default=-1,
        )
        if at >= 0:
            flush()
            cursor = at + len(drawn)
        elif stopped >= 0:
            flush()
            missed.append(line[positions[len(spoken) - stopped] :])
            cursor = len(spoken)
        else:
            missed.append(line)
    flush()
    return parts


def _append_delta(spoken: str, current: str) -> str:
    """The part of ``current`` that has not been read out yet.

    The screen is a window onto the answer, not the whole of it: once the answer
    is taller than the terminal, the top scrolls away and a frame becomes a
    continuation rather than an extension.  Matching the longest overlap between
    the end of what was read and the start of what is on screen keeps the
    reading in one piece across that scroll, instead of repeating a paragraph or
    silently dropping one.
    """
    if not current:
        return ""
    if not spoken:
        return current
    spoken_key, _spoken_positions = _keyed(spoken)
    current_key, positions = _keyed(current)
    if not current_key:
        return ""
    if current_key.startswith(spoken_key):
        return current[positions[len(spoken_key)] :]
    # The tail of what was read is normally still on screen, so find it there
    # first; that is one string search rather than a scan over every overlap.
    anchor = spoken_key[-160:]
    if anchor:
        position = current_key.rfind(anchor)
        if position >= 0:
            return current[positions[position + len(anchor)] :]
    for size in range(min(len(spoken_key), len(current_key), 400), 0, -1):
        if spoken_key.endswith(current_key[:size]):
            return current[positions[size] :]
    return current


def _freebuff_answer_message(payload: object) -> Optional[dict]:
    """Return the newest AI message that actually carries a reply.

    FreeBuff writes a ``mode-divider`` message ahead of every turn, and it also
    has ``variant: "ai"``.  Skipping messages with no reply blocks keeps the
    identity of the turn's real answer stable from the moment it appears.
    """
    if not isinstance(payload, list):
        return None
    for item in reversed(payload):
        if not isinstance(item, dict) or item.get("variant") != "ai":
            continue
        blocks = item.get("blocks")
        if isinstance(blocks, list) and any(
            isinstance(block, dict) and block.get("type") in ("text", "agent") for block in blocks
        ):
            return item
    return None


def _freebuff_answer_id(chat: Optional[Path]) -> str:
    """Identify the newest answer already in a chat, before a new turn starts."""
    if chat is None:
        return ""
    try:
        payload = json.loads((chat / "chat-messages.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    message = _freebuff_answer_message(payload)
    return str(message.get("id") or "") if message else ""


def _freebuff_turn_error(chat: Optional[Path]) -> tuple[str, str]:
    """The id and text of an error FreeBuff saved on the chat's last message.

    A turn its service refused -- a session that ended, an allowance that ran
    out -- is saved with this and no answer.
    """
    if chat is None:
        return "", ""
    try:
        payload = json.loads((chat / "chat-messages.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "", ""
    last = payload[-1] if isinstance(payload, list) and payload else None
    text = last.get("userError") if isinstance(last, dict) else None
    if not isinstance(text, str) or not text.strip():
        return "", ""
    return str(last.get("id") or ""), text.strip()  # type: ignore[union-attr]


def _freebuff_run_started(chat: Optional[Path], offset: int) -> bool:
    """Whether FreeBuff's log shows it gave this launch's message to its agent."""
    return chat is not None and any(
        message.startswith(("[send-message] Sending", "Start agent "))
        for message in _freebuff_log_messages(_freebuff_log_tail(chat, offset))
    )


def _freebuff_chat_snapshot(
    chat: Optional[Path],
) -> tuple[str, str, str, list[tuple[str, str, str, tuple[str, ...]]]]:
    """Read the newest answer's id, reasoning, text, and agent states.

    Each agent comes with its log so far: the task it was given, each tool
    it called, and what it wrote.

    The id is what tells one turn's answer from the one before it: FreeBuff
    rewrites the whole file on every save, so text alone cannot distinguish new
    output from a resumed conversation's history.
    """
    if chat is None:
        return "", "", "", []
    try:
        payload = json.loads((chat / "chat-messages.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "", "", "", []
    message = _freebuff_answer_message(payload)
    if message is None:
        return "", "", "", []
    message_id = str(message.get("id") or "")

    thinking: list[str] = []
    answer: list[str] = []
    agents: list[tuple[str, str, str, tuple[str, ...]]] = []
    blocks = message.get("blocks")
    if not isinstance(blocks, list):
        blocks = []
    for index, block in enumerate(blocks):
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if kind == "text":
            content = str(block.get("content") or "").strip()
            # Closing the hidden terminal stamps this marker onto whatever the
            # turn had produced, so it has to come off the end as well as being
            # rejected on its own.
            if content.endswith(_FREEBUFF_INTERRUPTED):
                content = content[: -len(_FREEBUFF_INTERRUPTED)].strip()
            if not content:
                continue
            if block.get("textType") == "reasoning":
                thinking.append(content)
            else:
                answer.append(content)
        elif kind == "agent":
            name = str(block.get("agentName") or block.get("agentType") or "").strip()
            status = str(block.get("status") or "running").strip().casefold()
            agent_id = str(block.get("agentId") or f"{index}:{name or 'agent'}")
            agents.append((agent_id, name or tr("agent"), status, _freebuff_agent_log(block)))
    return message_id, "\n\n".join(thinking), "\n\n".join(answer), agents


def _freebuff_agent_log(block: dict) -> tuple[str, ...]:
    """One spawned agent's log, from its block in the saved chat."""
    lines: list[str] = []
    task = subagent_line(block.get("initialPrompt"))
    if task:
        lines.append(tr("Task: {task}", task=task))
    inner = block.get("blocks")
    for step in inner if isinstance(inner, list) else []:
        if not isinstance(step, dict):
            continue
        kind = step.get("type")
        if kind == "tool":
            params = step.get("input")
            lines.append(
                _tool_use_label(
                    str(step.get("toolName") or tr("tool")),
                    params if isinstance(params, dict) else {},
                )
            )
        elif kind == "text":
            text = subagent_line(step.get("content"))
            if text:
                lines.append(text)
        elif kind == "agent":
            agent = step.get("agentName") or step.get("agentType")
            lines.append(tr("Started {agent}", agent=agent) if agent else tr("Started an agent"))
    return tuple(lines)


def _freebuff_chat_stamp(chat: Optional[Path]) -> tuple:
    """A cheap fingerprint of a chat's files, to skip re-reading them.

    The loop looks at the chat many times a second so that the end of a turn is
    noticed the moment it happens; asking the filesystem what changed is orders
    of magnitude cheaper than parsing the whole conversation to find out.
    """
    if chat is None:
        return ()
    marks: list[tuple[int, int]] = []
    for name in ("chat-messages.json", "log.jsonl"):
        try:
            stat = (chat / name).stat()
            marks.append((stat.st_mtime_ns, stat.st_size))
        except OSError:
            marks.append((0, 0))
    return tuple(marks)


def _freebuff_run_status(chat: Optional[Path], offset: int = 0) -> str:
    """Return complete/cancelled/disconnected from FreeBuff's per-chat log.

    "session over" alone is not a drop: 0.0.168 opens every new chat with
    "Freebuff session over; holding queued messages until rejoin" and then
    reconnects within a second. A drop is a "session over" that no later
    "Reconnection detected" or "Start agent" line answers, so the reader
    walks the lines in order and only reports what is still pending at the
    end. Complete and cancelled stay whole-log readings, since a turn that
    finished is finished however the session ended afterwards.
    """
    if chat is None:
        return ""
    tail = _freebuff_log_tail(chat, offset)
    if not tail:
        return ""
    messages = _freebuff_log_messages(tail)
    if any(message.startswith("Agent run cancelled by user") for message in messages):
        return "cancelled"
    if "Main prompt finished" in messages:
        return "complete"
    if _freebuff_log_pending_drop(tail):
        return "disconnected"
    return ""


def _freebuff_log_messages(tail: str) -> list[str]:
    """Read event names, never prompt or answer text inside the log data."""
    messages = []
    for line in tail.splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            # The final line can still be in the middle of being written.
            continue
        if isinstance(entry, dict) and isinstance(entry.get("msg"), str):
            messages.append(entry["msg"])
    return messages


def _freebuff_whole_answer(log: str, saved: str) -> str:
    """The saved answer, with its last message completed from the turn's log.

    FreeBuff's last save of a turn can fail, which leaves the chat holding the
    answer as it stood partway through a sentence. Its log has the last message
    whole, written when the agent ended.
    """
    last = ""
    for line in log.splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or not str(entry.get("msg")).startswith("End agent "):
            continue
        data = entry.get("data")
        # Agents the main one started log their endings here too.
        if isinstance(data, dict) and data.get("agentId") == "main-agent":
            last = str(data.get("fullResponse") or "").strip()
    if not last or last in saved:
        return saved
    for start in (0, *(match.end() for match in re.finditer(r"\n\n", saved))):
        if last.startswith(saved[start:]):
            return saved[:start] + last
    return f"{saved}\n\n{last}"


def _freebuff_log_pending_drop(tail: str) -> bool:
    """Whether a log's last word on the session is a drop nobody answered.

    The lines are walked in order: "session over" opens a pending drop and a
    later "Reconnection detected" or "Start agent" closes it. What is left
    pending at the end is the session's state right now.

    Every boot logs one "session over" of its own. The fallback fingerprint is
    quick enough to be written before it, so the first one after a fingerprint
    is still the boot, not a drop.
    """
    pending = False
    drops = 0
    fingerprinted = False
    for line in _freebuff_log_messages(tail):
        if line.startswith("[chat-runtime] Freebuff session over;"):
            drops += 1
            pending = drops > 1 or not fingerprinted
        elif (
            line.startswith(("Reconnection detected", "Start agent "))
            or line in _FREEBUFF_BOOT_FINGERPRINTS
        ):
            pending = False
            fingerprinted |= line in _FREEBUFF_BOOT_FINGERPRINTS
    return pending


def _freebuff_log_tail(chat: Path, offset: int = 0) -> str:
    """The per-chat log from ``offset`` on, decoded lossily."""
    try:
        with (chat / "log.jsonl").open("rb") as handle:
            handle.seek(max(0, offset))
            return handle.read().decode("utf-8", "replace")
    except OSError:
        return ""


# Said once, in the same words, wherever a genuine drop is noticed: a turn
# accepted and then never answered, on a session that logged "session over"
# and never reconnected.
_FREEBUFF_REJOIN_MESSAGE = (
    "FreeBuff lost its session and did not answer. Send the message again. If it keeps "
    "happening, run freebuff in a terminal to see what it says."
)


def _freebuff_log_boot_finished(tail: str) -> bool:
    """Whether a launch's log shows a FreeBuff that can take a message.

    Every measured boot (0.0.180, 2026-09-01; 0.2.26, 2026-10-12) writes the
    same sequence: "session over", then the enhanced-fingerprint line once
    sign-in is settled, then -- in the older release -- "Reconnection
    detected". 0.2.26 never writes the reconnection line, so the fingerprint
    is the last boot milestone both releases share. A boot is finished when
    that line is in the log, or when a session that dropped has visibly
    reconnected. Nothing earlier counts: the MCP-servers line is first, and
    a tail with no drop yet is a boot that has not reached the drop either.
    """
    messages = _freebuff_log_messages(tail)
    if _freebuff_log_pending_drop(tail):
        return False
    if any(message in _FREEBUFF_BOOT_FINGERPRINTS for message in messages):
        return True
    return any(
        message.startswith(("Reconnection detected", "Start agent ")) for message in messages
    )


def _freebuff_boot_ready(
    cwd: str,
    before: dict[str, float],
    chat_path: Optional[Path],
    log_offset: int,
    pid: int = 0,
) -> bool:
    """Whether FreeBuff's chat runtime has reconnected and can take a message.

    0.0.168 paints its composer before it has finished starting, and a message
    given to that composer is lost silently: the chat log records no send at
    all. That is still true in 0.2.26, and worse: measured live, keystrokes
    sent 1.4 seconds after launch vanish without reaching the composer,
    while the same send at 2.6 seconds is answered. The recovery used to be
    visible in the chat's own log -- "session over" answered by
    "Reconnection detected" within a second -- but 0.2.26 writes no
    reconnection line, so readiness is the boot's last shared milestone (see
    :func:`_freebuff_log_boot_finished`). For a conversation this launch
    created, the whole log is read and the milestone must be seen; for a
    resumed one, only the lines written since the launch started are read,
    and the milestone must appear in those new lines too. A launch that has
    created no chat yet cannot be ready either: its
    chat is created when the terminal starts, so a missing chat is a boot
    still in progress, and the startup-silence failure is the honest end of
    a launch that never gets there. Taking it as ready was the hole the
    1.4-second send fell through.
    """
    if chat_path is not None:
        tail = _freebuff_log_tail(chat_path, log_offset)
        if not tail.strip():
            return False
        return _freebuff_log_boot_finished(tail)
    new_tail = _freebuff_new_chat_log(before, cwd, pid)
    if new_tail is None:
        return False
    if not new_tail.strip():
        # A chat folder with nothing logged yet is a boot still in progress;
        # the recovery line arrives moments later.
        return False
    return _freebuff_log_boot_finished(new_tail)


def _freebuff_new_chat_path(before: dict[str, float], cwd: str, pid: int = 0) -> Optional[Path]:
    """Find this terminal's chat using the process id FreeBuff logs at boot."""
    after = _freebuff_chat_dirs(cwd)
    new_ids = set(after) - set(before)
    if not new_ids:
        return None
    family = process_utils._descendant_pids({pid}) if pid else set()
    for chat_id in sorted(new_ids, key=lambda chat_id: after[chat_id], reverse=True):
        target = _freebuff_chat_path(cwd, chat_id)
        if target is None:
            continue
        if not pid:
            return target
        try:
            with (target / "log.jsonl").open("rb") as log:
                first_lines = log.read(8192).decode("utf-8", "replace")
        except OSError:
            continue
        for line in first_lines.splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict) and entry.get("pid") in family:
                return target
    return None


def _freebuff_new_chat_log(before: dict[str, float], cwd: str, pid: int = 0) -> Optional[str]:
    """The whole log of the chat this launch created, or None if it made none."""
    target = _freebuff_new_chat_path(before, cwd, pid)
    if target is None:
        return None
    return _freebuff_log_tail(target, 0)


def _freebuff_dropped_new_chat(before: dict[str, float], cwd: str, pid: int = 0) -> bool:
    """Whether a chat created during this launch is waiting on a dead session.

    "session over" is also the first line of a healthy boot, so the question
    is not whether it was logged but whether anything ever answered it. Only
    chats created during this launch are consulted: a drop logged by an
    earlier session must not fail this one.
    """
    tail = _freebuff_new_chat_log(before, cwd, pid)
    return bool(tail and tail.strip()) and _freebuff_log_pending_drop(cast(str, tail))


def _last_visible_line(visible: str) -> str:
    """The last non-blank line on the screen, short enough to be spoken."""
    lines = [line.strip() for line in _strip_terminal_noise(visible).splitlines()]
    reason = next((line for line in reversed(lines) if line), "")
    if len(reason) > 200:
        reason = reason[:199] + "…"
    return reason


def _freebuff_launch_failure(visible: str) -> str:
    """Say why FreeBuff's terminal closed, in its own words where it gave any.

    A terminal that dies during start-up has usually printed one line saying
    why. ``env: node: No such file or directory`` is the common one on macOS,
    where an application started from the Dock inherits a PATH holding no Node
    at all, and it is far more use than a guess at reinstalling.
    """
    reason = _last_visible_line(visible)
    if not reason:
        return tr(
            "FreeBuff's terminal closed before it was ready for a prompt, "
            "without saying why. Check that FreeBuff runs in a terminal, then "
            "try again."
        )
    if "node" in reason.casefold() and "not found" in reason.casefold().replace(
        "no such file or directory", "not found"
    ):
        return tr(
            "FreeBuff could not start: {reason}. FreeBuff runs on Node.js, and "
            "BlindPilot could not find it. Install Node.js, or use File \u2192 "
            "Manage Backends to let BlindPilot install one for you.",
            reason=reason,
        )
    return tr(
        "FreeBuff's terminal closed before it was ready for a prompt: {reason}", reason=reason
    )


def _freebuff_startup_silence(visible: str, seconds: float) -> str:
    """Say that FreeBuff started, went quiet, and never asked for a prompt.

    A terminal that dies prints why on its way out, and
    :func:`_freebuff_launch_failure` reports that sentence. This is the other
    shape of the same lost message: FreeBuff is still running, still connected,
    and simply never paints a composer to type into.
    """
    waited = int(seconds)
    reason = _last_visible_line(visible)
    if reason:
        return tr(
            "FreeBuff stopped short of a prompt and printed nothing for {waited} "
            "seconds. The last thing it showed was: {reason}",
            waited=waited,
            reason=reason,
        )
    return tr(
        "FreeBuff started but printed nothing at all for {waited} seconds, so "
        "there was never a prompt to send the message to. Run freebuff in a "
        "terminal to see what it does there: if it hangs there too, the "
        "installed FreeBuff release is at fault rather than BlindPilot.",
        waited=waited,
    )


class FreebuffTerminal(Protocol):
    """The pseudo-terminal handle, whichever implementation produced it.

    _ConPtyTerminal on Windows and pexpect everywhere else hand back objects
    with nothing in common but the three calls made on them here. What those
    calls give back differs too, and none of it is used, so none of it is named.
    """

    def write(self, text: str, /) -> object: ...

    def terminate(self, force: bool = False) -> object: ...

    def close(self, force: bool = False) -> object: ...


def _drain_to_queue(
    read_one: Callable[[], Optional[str]], stream_ended: threading.Event
) -> Callable[[float], str]:
    """Pump a terminal into a queue on a thread of its own, and hand back a reader.

    Draining starts at launch rather than when somebody first asks for
    output: a prewarmed terminal has no worker reading it yet, and a full PTY
    buffer blocks the TUI before it can process input even though its
    connection log says ready.

    ``read_one`` hands back whatever has arrived, "" for nothing yet, and
    None once nothing more ever will. Reading to that rather than while the
    terminal is alive is what keeps the last line of a terminal that died at
    startup -- the one that says why -- still buffered after isalive() goes
    false.
    """
    chunks: queue.Queue[str] = queue.Queue()

    def pump() -> None:
        try:
            while not stream_ended.is_set():
                data = read_one()
                if data is None:
                    break
                if data:
                    chunks.put(data)
        finally:
            # Nothing more will ever arrive. Saying so turns a terminal that
            # died at startup into a reported failure instead of an hour of
            # silence.
            stream_ended.set()

    threading.Thread(target=pump, daemon=True).start()

    def read(timeout: float) -> str:
        try:
            return chunks.get(timeout=timeout)
        except queue.Empty:
            return ""

    return read


class _ConPtyTerminal:
    """A process in a pseudoconsole this process created itself.

    pywinpty cannot be used for this: its native module calls AllocConsole
    in the host process before CreatePseudoConsole (the import is in the
    shipped ``_winpty`` binary), so a windowless BlindPilot gains a real
    console window -- hidden again by its own watcher only after it has
    appeared and taken screen-reader focus, which NVDA announces as
    "terminal". Calling CreatePseudoConsole directly allocates nothing in
    this process: the pseudoconsole's hosting window is not created, and
    the only console host spawned is OpenConsole in headless mode.
    """

    def __init__(
        self, args: list[str], cwd: str, env: dict[str, str], rows: int, cols: int
    ) -> None:
        import codecs
        import ctypes
        import ctypes.wintypes as wintypes

        self._ctypes = ctypes

        class _Coord(ctypes.Structure):
            _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]

        self._coord = _Coord
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self.pid = 0
        self._closed = False
        kernel32 = ctypes.windll.kernel32
        handle = ctypes.c_void_p
        kernel32.CreatePipe.argtypes = [
            ctypes.POINTER(handle),
            ctypes.POINTER(handle),
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        kernel32.CreatePipe.restype = wintypes.BOOL
        kernel32.CreatePseudoConsole.argtypes = [
            self._coord,
            handle,
            handle,
            wintypes.DWORD,
            ctypes.POINTER(handle),
        ]
        kernel32.CreatePseudoConsole.restype = ctypes.c_long
        kernel32.CreateProcessW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.LPWSTR,
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.BOOL,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.LPCWSTR,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        kernel32.CreateProcessW.restype = wintypes.BOOL
        kernel32.ReadFile.argtypes = [
            handle,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.c_void_p,
        ]
        kernel32.ReadFile.restype = wintypes.BOOL
        kernel32.WriteFile.argtypes = kernel32.ReadFile.argtypes
        kernel32.WriteFile.restype = wintypes.BOOL
        kernel32.InitializeProcThreadAttributeList.argtypes = [
            ctypes.c_void_p,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.POINTER(ctypes.c_size_t),
        ]
        kernel32.InitializeProcThreadAttributeList.restype = wintypes.BOOL
        kernel32.UpdateProcThreadAttribute.argtypes = [
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.c_size_t,
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_size_t),
        ]
        kernel32.UpdateProcThreadAttribute.restype = wintypes.BOOL
        kernel32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.argtypes = [handle]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.GetExitCodeProcess.argtypes = [handle, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.TerminateProcess.argtypes = [handle, wintypes.UINT]
        kernel32.TerminateProcess.restype = wintypes.BOOL
        kernel32.WaitForSingleObject.argtypes = [handle, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.ClosePseudoConsole.argtypes = [handle]
        kernel32.PeekNamedPipe.argtypes = [
            handle,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD),
        ]
        kernel32.PeekNamedPipe.restype = wintypes.BOOL

        input_read, input_write = handle(), handle()
        output_read, output_write = handle(), handle()
        if not kernel32.CreatePipe(ctypes.byref(input_read), ctypes.byref(input_write), None, 0):
            raise OSError("CreatePipe failed for the terminal's input")
        if not kernel32.CreatePipe(ctypes.byref(output_read), ctypes.byref(output_write), None, 0):
            kernel32.CloseHandle(input_read)
            kernel32.CloseHandle(input_write)
            raise OSError("CreatePipe failed for the terminal's output")
        self._input_write = input_write
        self._output_read = output_read
        self._pseudo = handle()
        self._process = None
        self._job: Optional[_WindowsJob] = None
        try:
            pseudo = handle()
            result = kernel32.CreatePseudoConsole(
                self._coord(cols, rows), input_read, output_write, 0, ctypes.byref(pseudo)
            )
            if result != 0:
                raise OSError(f"CreatePseudoConsole failed: HRESULT {result & 0xFFFFFFFF:#x}")
            self._pseudo = pseudo
            self._process, pid = self._create_process(args, cwd, env, pseudo)
        except Exception:
            self.close()
            raise
        finally:
            # The pseudoconsole keeps its own references to these two ends.
            kernel32.CloseHandle(input_read)
            kernel32.CloseHandle(output_write)
        self.pid = int(pid)

    def _create_process(self, args: list[str], cwd: str, env: dict[str, str], pseudo: object):
        import ctypes
        import ctypes.wintypes as wintypes

        kernel32 = ctypes.windll.kernel32

        class _StartupInfo(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("lpReserved", wintypes.LPWSTR),
                ("lpDesktop", wintypes.LPWSTR),
                ("lpTitle", wintypes.LPWSTR),
                ("dwX", wintypes.DWORD),
                ("dwY", wintypes.DWORD),
                ("dwXSize", wintypes.DWORD),
                ("dwYSize", wintypes.DWORD),
                ("dwXCountChars", wintypes.DWORD),
                ("dwYCountChars", wintypes.DWORD),
                ("dwFillAttribute", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD),
                ("wShowWindow", wintypes.WORD),
                ("cbReserved2", wintypes.WORD),
                ("lpReserved2", ctypes.POINTER(ctypes.c_byte)),
                ("hStdInput", ctypes.c_void_p),
                ("hStdOutput", ctypes.c_void_p),
                ("hStdError", ctypes.c_void_p),
            ]

        class _StartupInfoEx(ctypes.Structure):
            _fields_ = [("StartupInfo", _StartupInfo), ("lpAttributeList", ctypes.c_void_p)]

        class _ProcessInformation(ctypes.Structure):
            _fields_ = [
                ("hProcess", ctypes.c_void_p),
                ("hThread", ctypes.c_void_p),
                ("dwProcessId", wintypes.DWORD),
                ("dwThreadId", wintypes.DWORD),
            ]

        startup = _StartupInfoEx()
        startup.StartupInfo.cb = ctypes.sizeof(_StartupInfoEx)
        # STARTF_USESTDHANDLES with no handles named: the kernel then gives
        # the child the pseudoconsole as its standard handles. Left at the
        # default, the child inherits this process's standard handles
        # instead (measured: a python child's prints reached BlindPilot's
        # own stdout, bypassing the terminal entirely), while through
        # pywinpty the same child reported proper console handles.
        startup.StartupInfo.dwFlags = 0x00000100
        startup.StartupInfo.hStdInput = None
        startup.StartupInfo.hStdOutput = None
        startup.StartupInfo.hStdError = None
        size = ctypes.c_size_t(0)
        kernel32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
        buffer = ctypes.create_string_buffer(size.value)
        startup.lpAttributeList = ctypes.cast(buffer, ctypes.c_void_p)
        if not kernel32.InitializeProcThreadAttributeList(
            startup.lpAttributeList, 1, 0, ctypes.byref(size)
        ):
            raise OSError("InitializeProcThreadAttributeList failed")
        try:
            # PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE
            if not kernel32.UpdateProcThreadAttribute(
                startup.lpAttributeList,
                0,
                ctypes.c_size_t(0x00020016),
                pseudo,
                ctypes.sizeof(ctypes.c_void_p),
                None,
                None,
            ):
                raise OSError("UpdateProcThreadAttribute failed for the pseudoconsole")
            argv = list(args)
            command = subprocess.list2cmdline(argv)
            if argv and argv[0].lower().endswith((".cmd", ".bat")):
                # CreateProcess cannot run a batch file; cmd hosts it, as it
                # did under pywinpty (its /c invocation is what process
                # listings of the old path show).
                comspec = os.environ.get("COMSPEC") or r"C:\Windows\System32\cmd.exe"
                # Expand each argument once inside quotes: literal % and shell
                # operators in a folder name must never become cmd commands.
                if any('"' in arg for arg in argv):
                    raise OSError("Batch launcher arguments cannot contain double quotes")
                env = dict(env)
                for index, arg in enumerate(argv):
                    env[f"BLINDPILOT_PTY_ARG_{index}"] = arg
                arguments = " ".join(
                    f'"%BLINDPILOT_PTY_ARG_{index}%"' for index in range(len(argv))
                )
                command = f'{subprocess.list2cmdline([comspec])} /d /v:off /s /c "{arguments}"'
            command_line = ctypes.create_unicode_buffer(command)
            env_block = ctypes.create_unicode_buffer(
                "\0".join(f"{key}={value}" for key, value in env.items()) + "\0"
            )
            info = _ProcessInformation()
            # EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT |
            # CREATE_SUSPENDED: no child can run before Job assignment.
            if not kernel32.CreateProcessW(
                None,
                command_line,
                None,
                None,
                False,
                0x00080000 | 0x00000400 | 0x00000004,
                env_block,
                cwd,
                ctypes.byref(startup),
                ctypes.byref(info),
            ):
                raise ctypes.WinError(kernel32.GetLastError())
        finally:
            kernel32.DeleteProcThreadAttributeList(startup.lpAttributeList)
        try:
            job = _WindowsJob()
            job.assign_handle(info.hProcess)
            if kernel32.ResumeThread(info.hThread) == 0xFFFFFFFF:
                raise OSError("ResumeThread failed for the FreeBuff backend")
            self._job = job
        except BaseException:
            kernel32.TerminateProcess(info.hProcess, 1)
            kernel32.CloseHandle(info.hProcess)
            if "job" in locals():
                job.close()
            raise
        finally:
            kernel32.CloseHandle(info.hThread)
        return info.hProcess, int(info.dwProcessId)

    def read_chunk(self) -> Optional[str]:
        """One read; None when nothing more will ever arrive.

        The output pipe stays open while the pseudoconsole does, even after
        the process has exited, so a plain blocking ReadFile would never
        report the end: bytes are taken only when the pipe says some are
        waiting, and the end is the exited process with an empty pipe. The
        host can still be forwarding the last output just after the exit,
        so an empty pipe has to stay empty briefly before it is believed.
        """
        ctypes = self._ctypes
        kernel32 = ctypes.windll.kernel32
        empty_since: Optional[float] = None
        idle_since: Optional[float] = None
        while True:
            if self._closed:
                return None
            available = ctypes.wintypes.DWORD(0)
            if not kernel32.PeekNamedPipe(
                self._output_read, None, 0, None, ctypes.byref(available), None
            ):
                return None
            if available.value:
                buffer = ctypes.create_string_buffer(min(4096, available.value))
                read = ctypes.wintypes.DWORD(0)
                if (
                    not kernel32.ReadFile(
                        self._output_read, buffer, len(buffer), ctypes.byref(read), None
                    )
                    or not read.value
                ):
                    return None
                return self._decoder.decode(buffer.raw[: read.value])
            delay = 0.01
            if self.isalive():
                empty_since = None
                # A live but silent terminal (an agent thinking, a prompt
                # waiting) was polled 100 times a second for as long as
                # it sat there. Back off once it has been quiet a second;
                # arriving data is still picked up within 50 ms.
                if idle_since is None:
                    idle_since = time.monotonic()
                elif time.monotonic() - idle_since > 1.0:
                    delay = 0.05
            elif empty_since is None:
                empty_since = time.monotonic()
            elif time.monotonic() - empty_since > 0.5:
                return None
            time.sleep(delay)

    def write(self, text: str) -> None:
        if self._closed:
            raise OSError("the terminal's input pipe is closed")
        ctypes = self._ctypes
        kernel32 = ctypes.windll.kernel32
        data = text.encode("utf-8")
        view = (ctypes.c_char * len(data)).from_buffer_copy(data)
        written_total = 0
        while written_total < len(data):
            written = ctypes.wintypes.DWORD(0)
            if not kernel32.WriteFile(
                self._input_write,
                ctypes.byref(view, written_total),
                len(data) - written_total,
                ctypes.byref(written),
                None,
            ):
                raise OSError("the terminal's input pipe is closed")
            written_total += written.value

    def isalive(self) -> bool:
        if self._closed:
            return False
        kernel32 = self._ctypes.windll.kernel32
        code = self._ctypes.wintypes.DWORD(0)
        if not kernel32.GetExitCodeProcess(self._process, self._ctypes.byref(code)):
            return False
        return code.value == 259  # STILL_ACTIVE

    def terminate(self, force: bool = False) -> None:
        kernel32 = self._ctypes.windll.kernel32
        if self._job is not None:
            self._job.close()
        if self.isalive():
            kernel32.TerminateProcess(self._process, 1)

    def close(self, force: bool = False) -> None:
        if self._closed:
            return
        self._closed = True
        kernel32 = self._ctypes.windll.kernel32
        # Closing the pseudoconsole ends every process attached to it --
        # FreeBuff and the tools it started -- which terminate alone, aimed
        # only at the first process, would leave running.
        for handle in (self._input_write, self._output_read):
            try:
                kernel32.CloseHandle(handle)
            except Exception:
                pass
        # End owned descendants before closing the pseudoconsole, which can
        # otherwise wait forever for a child still writing to it.
        if self._job is not None:
            self._job.close()
        if self._pseudo:
            kernel32.ClosePseudoConsole(self._pseudo)
        if self._process is None:
            return
        if kernel32.WaitForSingleObject(self._process, 2000) == 258:  # WAIT_TIMEOUT
            kernel32.TerminateProcess(self._process, 1)
        kernel32.CloseHandle(self._process)


# How long the console watcher outlives the terminal it guards.
_CONSOLE_GRACE_SECONDS = 5.0


def _spawn_freebuff_pty(
    args: list[str], cwd: str, stream_ended: threading.Event
) -> tuple[FreebuffTerminal, Callable[[float], str]]:
    """Start FreeBuff under a pseudo-terminal, off screen, and read it.

    Returns the terminal and a call that yields whatever it has produced.
    Output is pumped into a queue by a thread of its own, so a terminal that
    started before anyone asked for its output keeps every byte of it.
    """
    if platform.system() == "Windows":
        # No console is claimed for this process, and none is needed: the
        # pseudoconsole is created directly (see _ConPtyTerminal), because
        # the library that used to create it allocated a console in this
        # process on the way. The watcher below stays as the safety net for
        # consoles FreeBuff's own tools can still raise.
        roots = {os.getpid()}

        def hide_terminal() -> None:
            # Poll hard while the terminal is starting, then slowly: the
            # tools FreeBuff itself starts can each raise a console of
            # their own, and any of them would take the reader's focus.
            # Tearing the terminal down raises one last console, after the
            # output has stopped, so this outlives the stream it guards.
            started = time.monotonic()
            ended_at: Optional[float] = None
            while True:
                now = time.monotonic()
                if stream_ended.is_set():
                    if ended_at is None:
                        ended_at = now
                    elif now - ended_at > _CONSOLE_GRACE_SECONDS:
                        return
                try:
                    process_utils.hide_console_windows(roots)
                except Exception:
                    # Never let this thread die: it is the only thing
                    # keeping the terminal off the screen for the whole run.
                    pass
                quick = now - started < 8 or ended_at is not None
                # 25 ms still catches a console within a frame or two of
                # it appearing; the old 5 ms cadence held a core busy in
                # EnumWindows sweeps for the whole fast phase.
                time.sleep(0.025 if quick else 0.25)

        threading.Thread(target=hide_terminal, name="freebuff-console", daemon=True).start()

        try:
            pty = _ConPtyTerminal(args, cwd, subprocess_env(args[0]), rows=60, cols=180)
        except Exception:
            # No pump will ever set this, and the watcher above polls
            # EnumWindows until it is set.
            stream_ended.set()
            raise
        if pty.pid:
            roots.add(int(pty.pid))

        def read_one() -> Optional[str]:
            # ConPTY has no timeout of its own: the read blocks until either
            # bytes or the end of the terminal, and anything it raises is
            # the end of it.
            try:
                return pty.read_chunk()
            except Exception:
                return None

        return pty, _drain_to_queue(read_one, stream_ended)

    import pexpect

    child = pexpect.spawn(
        args[0],
        args[1:],
        cwd=cwd,
        encoding="utf-8",
        # Without this the terminal inherits whatever PATH the window was
        # started with. Launched from the macOS Dock that is launchd's, which
        # holds no Node, and FreeBuff's `#!/usr/bin/env node` shim dies before
        # it can paint anything.
        env=subprocess_env(args[0]),
        dimensions=(60, 180),
        timeout=0.25,
    )

    def read_one_posix() -> Optional[str]:
        # pexpect reads with a timeout of its own, so a quiet terminal is a
        # TIMEOUT rather than the end of one.
        try:
            return cast(str, child.read_nonblocking(4096, timeout=0.25))
        except pexpect.TIMEOUT:
            return ""
        except (pexpect.EOF, OSError):
            return None

    return child, _drain_to_queue(read_one_posix, stream_ended)


class _HiddenConsoleProcess:
    """The handle for a command given a console Windows created hidden.

    The wizard asks only whether the command is still running and tells it to
    stop, which are the same two questions it asks of a pseudo-terminal, so the
    two are interchangeable from there.
    """

    def __init__(self, proc: "subprocess.Popen[bytes]") -> None:
        self._proc = proc

    def isalive(self) -> bool:
        return self._proc.poll() is None

    def terminate(self, force: bool = False) -> None:
        process_utils.end_process_group(self._proc)

    def close(self, force: bool = False) -> None:
        try:
            self._proc.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            pass


def _start_owned(*args, **kwargs):
    """Start a hidden console as an owned process.

    A seam of its own so the ownership rule can be tested without patching a
    name this module imported by value, which proves nothing about the call.
    """
    return owned_popen(*args, **kwargs)


def _spawn_hidden_console(args: list[str], cwd: str) -> object:
    """Start a command with a console of its own that is never shown.

    ``CREATE_NEW_CONSOLE`` gives it the real terminal that commands like these
    need, and the startup show flag has Windows create that console hidden
    rather than hiding it afterwards. The alternative, ``AllocConsole``, hands
    back a console that has already appeared and hiding it is the next thing
    that happens: a frame of a console window, titled with our own executable,
    in front of the user. A sign-in creates no window rather than hiding one.
    """
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = subprocess.SW_HIDE
    # Owned, so terminating it can end the tree rather than the wrapper: a
    # .cmd launcher's node child otherwise outlives it and keeps the sign-in
    # state nobody can see or release.
    proc = _start_owned(
        args,
        cwd=cwd,
        env=subprocess_env(args[0]),
        creationflags=subprocess.CREATE_NEW_CONSOLE,
        startupinfo=startupinfo,
        close_fds=True,
    )
    # Belt and braces. Nothing was shown a moment ago, and nothing should be
    # shown while this runs either: a console window is the one thing this must
    # never put in front of the user. The same watcher FreeBuff runs hides
    # anything Windows raises anyway.
    roots = {os.getpid(), proc.pid}

    def watch() -> None:
        started = time.monotonic()
        while proc.poll() is None:
            try:
                process_utils.hide_console_windows(roots)
            except Exception:
                # Never let this thread die: it is the only thing keeping the
                # console off screen for the whole run.
                pass
            time.sleep(0.025 if time.monotonic() - started < 8 else 0.25)

    threading.Thread(target=watch, daemon=True).start()
    return _HiddenConsoleProcess(proc)


def spawn_hidden_terminal(args: list[str], cwd: str) -> object:
    """Run a command in a terminal nobody can see, and hand back its handle.

    A backend whose sign-in mounts a terminal UI needs a real terminal even
    when the user never looks at it: Command Code's login renders an Ink
    spinner that refuses to start without one. The alternative to a hidden
    terminal is a console window that appears, can take focus and screen-reader
    focus with it, and exists only to satisfy the UI.

    Windows gets a console created hidden (see :func:`_spawn_hidden_console`).
    Everywhere else there is no window to avoid, so it is the off-screen
    pseudo-terminal FreeBuff runs in, whose output is drained and thrown away:
    a terminal buffer nobody reads fills up and stops the command writing into
    it. `end_hidden_terminal` stops either.
    """
    if platform.system() == "Windows":
        return _spawn_hidden_console(args, cwd)
    ended = threading.Event()
    pty, read = _spawn_freebuff_pty(args, cwd, ended)

    def drain() -> None:
        while not ended.is_set():
            read(0.25)

    threading.Thread(target=drain, daemon=True).start()
    return pty


# A FreeBuff terminal takes seconds to reach its composer, and that wait is the
# largest part of how long a message takes to start answering. One is therefore
# started ahead of time, for the conversation the next message will most likely
# continue, and handed to the run that claims it.
_FREEBUFF_PREWARM_LOCK = threading.Lock()
_freebuff_prewarm: Optional[dict] = None
_freebuff_prewarm_generation = 0
# How long an unclaimed terminal is kept before a timer closes it. Long enough
# to cover thinking time between messages, short enough that a terminal started
# for a message that never comes does not sit there all day.
_FREEBUFF_PREWARM_TTL = 15 * 60


def end_hidden_terminal(pty: object) -> None:
    """End the terminal and give the pseudo-terminal itself back.

    Both calls are wanted, not the first one that works: `terminate` stops
    FreeBuff, `close` releases the handle the terminal was reached through.
    Returning after a successful terminate left that handle open every time.
    """
    for method, arguments in (("terminate", (True,)), ("close", (True,))):
        call = getattr(pty, method, None)
        if call is None:
            continue
        try:
            call(*arguments)
        except Exception:
            continue


def _end_prewarm(holding: dict) -> None:
    """Close a waiting terminal that will not be claimed. Not under the lock."""
    holding["ended"].set()
    timer = holding.get("timer")
    if timer is not None:
        timer.cancel()
    end_hidden_terminal(holding["pty"])


def discard_freebuff_prewarm() -> None:
    """Throw away any terminal held for the next message."""
    global _freebuff_prewarm, _freebuff_prewarm_generation
    with _FREEBUFF_PREWARM_LOCK:
        _freebuff_prewarm_generation += 1
        holding, _freebuff_prewarm = _freebuff_prewarm, None
    if holding is not None:
        _end_prewarm(holding)


def prewarm_freebuff(cwd: str, session_id: Optional[str], model: str, delay: float = 0.0) -> None:
    """Start the terminal the next FreeBuff message will use.

    Doing nothing here is always safe: a message that finds no terminal waiting,
    or one started for a different conversation, simply starts its own.
    """
    global _freebuff_prewarm_generation
    # Resolved the same way the turn resolves it, or a fresh install with no
    # recorded choice prewarms under "" and the turn, looking for the
    # preferred model, kills the waiting terminal every time.
    key = (
        os.path.abspath(cwd),
        session_id or "",
        _freebuff_launch_model(model, fetch=False),
    )
    with _FREEBUFF_PREWARM_LOCK:
        holding = _freebuff_prewarm
        if holding is not None and holding["key"] == key and not holding["ended"].is_set():
            # One is already waiting for exactly this. Starting another would
            # throw away a terminal that has finished starting for one that has
            # not, which is the opposite of the point.
            return
        _freebuff_prewarm_generation += 1
        generation = _freebuff_prewarm_generation

    def work() -> None:
        if delay:
            time.sleep(delay)
        binary = find_backend_cli(BACKEND_FREEBUFF)
        if not binary:
            return
        # Claiming a terminal must wait for an in-progress spawn to publish
        # it. Otherwise Send launches a second CLI and chat discovery can
        # follow the idle background chat forever. Delayed starts must also
        # be invalidated when Send or a newer warmup has already taken over.
        with _FREEBUFF_PREWARM_LOCK:
            if generation != _freebuff_prewarm_generation:
                return
            launch(binary)

    def launch(binary: str) -> None:
        chat = _freebuff_resume_chat_path(cwd, session_id) if session_id else None
        if session_id and chat is None:
            return
        # FreeBuff reads the selected model once, at launch, and rewrites the
        # setting to its own recommendation after a turn. Applying the choice
        # before the terminal starts is what makes a waiting one usable.
        try:
            set_freebuff_model(key[2])
        except OSError:
            return
        args = [binary, "--cwd", cwd, "--trust-agents"]
        if session_id:
            args.extend(["--continue", session_id])
        # A new conversation's chat is created when the terminal starts, not
        # when it is given a message, so the record of which chats existed
        # beforehand has to be taken here. Taken later it would already include
        # this one, and the message would finish without ever learning the id of
        # the conversation it had just had.
        before = _freebuff_chat_dirs(cwd)
        log_offset = 0
        if chat is not None:
            try:
                log_offset = (chat / "log.jsonl").stat().st_size
            except OSError:
                pass
        ended = threading.Event()
        try:
            pty, read = _spawn_freebuff_pty(args, cwd, ended)
        except Exception:
            return
        holding: dict = {
            "key": key,
            "pty": pty,
            "read": read,
            "ended": ended,
            "before": before,
            "log_offset": log_offset,
            "expires": time.monotonic() + _FREEBUFF_PREWARM_TTL,
        }

        def expire() -> None:
            global _freebuff_prewarm
            with _FREEBUFF_PREWARM_LOCK:
                if _freebuff_prewarm is not holding:
                    # Claimed or replaced meanwhile; it is somebody else's now.
                    return
                _freebuff_prewarm = None
            _end_prewarm(holding)

        timer = threading.Timer(_FREEBUFF_PREWARM_TTL, expire)
        timer.daemon = True
        holding["timer"] = timer
        global _freebuff_prewarm
        stale, _freebuff_prewarm = _freebuff_prewarm, holding
        timer.start()
        if stale is not None:
            _end_prewarm(stale)

    threading.Thread(target=work, daemon=True).start()


def _take_freebuff_prewarm(cwd: str, session_id: Optional[str], model: str) -> Optional[dict]:
    """Claim the waiting terminal, if it is the one this message needs."""
    key = (os.path.abspath(cwd), session_id or "", model)
    global _freebuff_prewarm, _freebuff_prewarm_generation
    with _FREEBUFF_PREWARM_LOCK:
        _freebuff_prewarm_generation += 1
        holding = _freebuff_prewarm
        if holding is None:
            return None
        expired = time.monotonic() > holding["expires"]
        _freebuff_prewarm = None
        if holding["key"] == key and not expired and not holding["ended"].is_set():
            timer = holding.get("timer")
            if timer is not None:
                timer.cancel()
            return holding
    # Whatever is waiting cannot serve this message. Drop it rather than leave
    # a terminal running for a conversation nobody resumed.
    _end_prewarm(holding)
    return None


atexit.register(discard_freebuff_prewarm)


# ------------------------------------------------------------------------
# opencode
#
# opencode is driven through its own headless HTTP server rather than through
# one process per turn, because the server is the same surface its terminal
# interface talks to and is the only one that exposes everything BlindPilot
# needs from a provider: a streaming answer, steering a turn that is already
# running, answering a permission request, compaction, the catalog behind
# ``/model``, and the provider catalog behind ``/connect``. One server is
# started on first use and shared by every tab. It listens on the loopback
# interface behind a password generated for this run, so nothing else on the
# machine can drive it.

_OPENCODE_SERVER_LOCK = threading.Lock()
_opencode_server: Optional["OpencodeServer"] = None
# The executable the shared server was last started from, kept for the log:
# when it fails to start, which opencode it was is the first thing to know.
_opencode_server_path = ""
_OPENCODE_CATALOG_LOCK = threading.Lock()
# One catalog per working directory: a project can pin its own model list.
_opencode_catalog_cache: dict[str, dict] = {}

# Effort levels are per-model in opencode — a model's "variants". The picker
# wants one list, so the levels every model offers are pooled and shown in the
# order a person would expect rather than the order they were discovered in.
_OPENCODE_EFFORT_ORDER = ("none", "minimal", "low", "medium", "high", "max", "thinking")


def _opencode_data_dir() -> Path:
    """Where opencode keeps its database and credentials, on every platform."""
    override = os.environ.get("OPENCODE_DATA")
    if override:
        return Path(override)
    base = os.environ.get("XDG_DATA_HOME")
    root = Path(base) if base else Path.home() / ".local" / "share"
    return root / "opencode"


def _opencode_database_path() -> Path:
    """opencode's database: ``opencode.db``, or what OPENCODE_DB names instead."""
    named = os.environ.get("OPENCODE_DB", "").strip()
    if named and named != ":memory:":
        return _opencode_data_dir() / named
    return _opencode_data_dir() / "opencode.db"


def _free_port() -> int:
    """A port the operating system says is free right now."""
    import socket

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _opencode_server_binary(binary: str) -> str:
    """Prefer opencode's own executable over an npm wrapper on Windows.

    Same reason Codex gets the same treatment: terminating a ``.cmd`` launcher
    does not terminate the native child it started, and a server nobody owns
    keeps both its port and its database open for the rest of the session.
    """
    if platform.system() != "Windows" or Path(binary).suffix.casefold() == ".exe":
        return binary
    # @opencode/cli's bin is bin/opencode.exe, hard-linked by its postinstall
    # from the platform package. Running that exe directly is what lets the
    # tree kill own the server; the .cmd shim is only the fallback.
    native = Path(binary).parent / "node_modules" / "@opencode" / "cli" / "bin" / "opencode.exe"
    if os.path.isfile(native):
        return str(native)
    return binary


def opencode_error_text(error: object, fallback: str) -> str:
    """A sentence worth speaking out of whatever the server or urllib raised."""
    import urllib.error

    if isinstance(error, urllib.error.HTTPError):
        try:
            payload = json.loads(error.read().decode("utf-8", "replace"))
        except (OSError, ValueError):
            payload = None
        if isinstance(payload, dict):
            data = payload.get("data")
            if isinstance(data, dict) and isinstance(data.get("message"), str):
                return data["message"]
            for key in ("message", "error"):
                if isinstance(payload.get(key), str) and payload[key]:
                    return str(payload[key])
        return tr("{fallback} (HTTP {code})", fallback=fallback, code=error.code)
    if isinstance(error, dict):
        data = error.get("data")
        if isinstance(data, dict) and isinstance(data.get("message"), str):
            return data["message"]
        for key in ("message", "name"):
            if isinstance(error.get(key), str) and error[key]:
                return str(error[key])
    text = str(error).strip()
    return text or fallback


# Major version per executable, keyed by path, size and modification time so
# an upgrade in place is noticed without asking the same binary every turn.
_OPENCODE_VERSIONS: dict[tuple[str, int, int], int] = {}


def opencode_major_version(binary: str) -> int:
    """The major version for the opencode at this path; 1 when it cannot be told.

    Runs ``opencode --version``, so it starts a process: call it from a worker
    thread only, never from a window callback. An answer that cannot be read
    counts as 1, so a binary that cannot even name its version is refused
    with the version 1 upgrade message rather than started blind.
    """
    try:
        stat = os.stat(binary)
        key = (binary, stat.st_size, stat.st_mtime_ns)
    except OSError:
        key = (binary, 0, 0)
    cached = _OPENCODE_VERSIONS.get(key)
    if cached is not None:
        return cached
    try:
        result = subprocess.run(
            [binary, "--version"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            env=subprocess_env(binary),
            **process_utils.no_window_kwargs(),
        )
        major = opencode2.major_version(f"{result.stdout}\n{result.stderr}")
    except (OSError, subprocess.TimeoutExpired):
        # Not remembered: a computer busy enough to miss the time once must not
        # leave opencode refused as version 1 until BlindPilot is restarted.
        return 1
    major = 2 if major >= 2 else 1
    _OPENCODE_VERSIONS[key] = major
    return major


def _opencode_database_state() -> tuple[set[str], Optional[str]]:
    """The table names in opencode's database, and an unreadable error if any.

    Only ``sqlite_master`` is read, through a read-only connection, so a
    database a running opencode holds is never written to from here. A missing
    database answers with no tables and no error, which is a fresh start. A
    file that exists but cannot be read as a database answers with the error,
    so the caller can refuse rather than launch opencode 2 into it blind.
    """
    import sqlite3

    path = _opencode_database_path()
    if not path.is_file():
        return set(), None
    try:
        connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=5)
    except (sqlite3.Error, ValueError) as exc:
        return set(), str(exc)
    try:
        rows = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        return {str(row[0]) for row in rows}, None
    except sqlite3.Error as exc:
        return set(), str(exc)
    finally:
        connection.close()


def _backup_opencode_database() -> Path:
    """Copy opencode's database beside itself, never overwriting a backup.

    The copy goes through SQLite's backup API from a read-only connection, so
    it is one consistent snapshot: the ``-wal`` and ``-shm`` side files are
    neither copied nor needed, because their committed content is part of the
    backup. The first backup is ``opencode.db.pre-v2-backup``; later ones add
    a timestamp, and then a counter, rather than replacing an earlier backup.
    """
    import sqlite3
    from datetime import datetime

    source = _opencode_database_path()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    candidates = [source.with_name(f"{source.name}.pre-v2-backup")]
    candidates.append(source.with_name(f"{source.name}.pre-v2-backup-{stamp}"))
    counter = 2
    while True:
        destination = next((c for c in candidates if not c.exists()), None)
        if destination is None:
            extra = source.with_name(f"{source.name}.pre-v2-backup-{stamp}-{counter}")
            candidates.append(extra)
            counter += 1
            continue
        break
    try:
        source_connection = sqlite3.connect(f"{source.as_uri()}?mode=ro", uri=True, timeout=5)
    except (sqlite3.Error, ValueError) as exc:
        raise OSError(tr("could not open the database to back it up: {error}", error=exc)) from exc
    destination_connection = None
    try:
        destination_connection = sqlite3.connect(str(destination))
        source_connection.backup(destination_connection)
    except sqlite3.Error as exc:
        if destination_connection is not None:
            destination_connection.close()
            destination_connection = None
        try:
            destination.unlink(missing_ok=True)
        except OSError:
            pass
        raise OSError(tr("could not back up the database: {error}", error=exc)) from exc
    finally:
        source_connection.close()
        if destination_connection is not None:
            destination_connection.close()
    return destination


def _guard_opencode_database() -> Optional[Path]:
    """Back up a version 1 database before opencode 2 upgrades it in place.

    Returns the backup path made, or None when no backup was needed: no
    database yet, an empty one, or one opencode 2 has already upgraded. A
    database that exists but cannot be read is refused outright, with nothing
    deleted, because launching into it blind could upgrade a file whose shape
    nobody has seen.
    """
    path = _opencode_database_path()
    tables, error = _opencode_database_state()
    if error is not None:
        raise OSError(
            tr(
                "BlindPilot could not read your opencode database at "
                "{path}, so it will not start opencode 2 against it. "
                "opencode said the file could not be read as a database: {error}. "
                "Nothing has been changed or deleted. Close opencode everywhere, "
                "then check that file, or move it aside yourself and start again "
                "so opencode 2 creates a fresh database.",
                path=path,
                error=error,
            )
        )
    if not opencode2.database_needs_upgrade(tables):
        return None
    try:
        return _backup_opencode_database()
    except OSError as exc:
        raise OSError(
            tr(
                "BlindPilot found an opencode database that opencode 2 is about "
                "to upgrade, but it could not back it up first, so it will not "
                "start opencode 2. {error} Free space beside the database, or back "
                "it up yourself, then try again. The database is at {path}.",
                error=exc,
                path=path,
            )
        ) from exc


def _is_managed_opencode(binary: str) -> bool:
    """Whether this binary is the copy BlindPilot installed into its own prefix."""
    try:
        managed = blindpilot_data_dir() / "npm"
        managed_bin = managed if platform.system() == "Windows" else managed / "bin"
        return Path(binary).absolute().is_relative_to(managed_bin.absolute())
    except (OSError, ValueError):
        return False


def _opencode_v1_message(binary: str) -> str:
    """What to say when the opencode found is version 1 and v2 is the only path."""
    if _is_managed_opencode(binary):
        return tr(
            "BlindPilot found opencode version 1, and it is BlindPilot's own "
            "managed copy. BlindPilot now uses opencode 2 only, so it will not "
            "start version 1. Use BlindPilot's Install or Update for opencode, "
            "and it will replace the managed copy with opencode 2 from the "
            "@opencode/cli package, removing the old opencode-ai package. Or "
            "upgrade it yourself in a terminal with: opencode upgrade --major"
        )
    return tr(
        "BlindPilot found opencode version 1 at {binary}. BlindPilot now "
        "uses opencode 2 only, so it will not start version 1. Upgrade it in "
        "a terminal with: opencode upgrade --major. Or use BlindPilot's "
        "Install or Update for opencode, which installs opencode 2 from the "
        "@opencode/cli package.",
        binary=binary,
    )


# How long a starting opencode 2 is given to load its provider catalog.
_OPENCODE2_CATALOG_WAIT = 10.0


class OpencodeServer:
    """The one ``opencode serve`` process BlindPilot talks to, opencode 2 only.

    ``api`` is kept as 2 so older test stand-ins and callers that read it keep
    working; there is no version 1 server left to branch on.
    """

    def __init__(self, binary: str, api: int = 2) -> None:
        import base64
        import secrets
        from collections import deque

        self.api = 2
        password = secrets.token_urlsafe(24)
        env = subprocess_env(binary)
        env["OPENCODE_SERVER_PASSWORD"] = password
        # opencode 2's own name for it; the old one is still read too.
        env["OPENCODE_PASSWORD"] = password
        self._log: "deque[str]" = deque(maxlen=50)
        self._url = ""
        self._auth = "Basic " + base64.b64encode(f"opencode:{password}".encode("utf-8")).decode(
            "ascii"
        )
        # The probe in _free_port closes before this child can bind, so
        # another process may take the port in between; a second attempt on a
        # fresh port turns that race into a slower start instead of a failed
        # turn. The child exits promptly when the port is gone, so a failed
        # attempt does not wait out the 60 seconds.
        # shortcut: three attempts, enough for a busy machine; raise with the
        # wait above if start-up races stay common.
        for _attempt in range(3):
            self._listening = threading.Event()
            port = _free_port()
            # Started from the home directory rather than any one project: one
            # server serves them all, and the ``directory`` query parameter on each
            # request is what says which project a call is about.
            self._proc = owned_popen(
                [binary, "serve", "--port", str(port), "--hostname", "127.0.0.1"],
                cwd=str(Path.home()),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                encoding="utf-8",
                errors="replace",
                env=env,
                **process_utils.own_group_kwargs(),
                **process_utils.no_window_kwargs(),
            )
            threading.Thread(target=self._pump, daemon=True).start()
            self._wait_for_api(f"http://127.0.0.1:{port}", 60)
            if self._url:
                break
            self.stop()
        if not self._url:
            # opencode 2 dies with a stack trace whose last lines are frames;
            # the line that says what went wrong comes before them.
            said = [line for line in self._log if not line.strip().startswith("at ")]
            detail = "\n".join(said[-5:]).strip()
            # This text is shown in a dialog and written to the log. opencode
            # has no reason to print the password it was started with, but if
            # some version ever does, it stops here.
            detail = detail.replace(password, "[password]")
            raise OSError(detail or tr("opencode's server did not start."))

    # The reader doubles as the thing that keeps the pipe from filling up, so
    # it runs for the life of the process rather than only until start-up.
    def _pump(self) -> None:
        stdout = self._proc.stdout
        if stdout is not None:
            for line in stdout:
                text = line.rstrip()
                if text:
                    self._log.append(text)
                if not self._url:
                    found = re.search(r"listening on (http://\S+)", text)
                    if found:
                        self._url = found.group(1).rstrip("/")
                        self._listening.set()
        # The process ended. Release anyone still waiting to be told the URL.
        self._listening.set()

    def _wait_for_api(self, url: str, limit: float) -> None:
        """Wait for opencode 2 to answer ``GET /api/info`` on the port it was given.

        opencode 2's start-up output is not a documented interface, so instead
        of reading it, the server is asked: the port was chosen here, and its
        info route is the documented way to tell it is ready.
        """
        import urllib.error
        import urllib.request

        deadline = time.monotonic() + limit
        while time.monotonic() < deadline and self._proc.poll() is None and not self._url:
            request = urllib.request.Request(url + "/api/info", method="GET")
            request.add_header("Authorization", self._auth)
            try:
                with urllib.request.urlopen(request, timeout=2) as response:
                    response.read()
                self._url = url
                break
            except urllib.error.HTTPError:
                # Answering at all, even with an error, means it is listening;
                # the error itself is the next request's to report.
                self._url = url
                return
            except (OSError, ValueError):
                time.sleep(0.25)
        if self._url:
            self._wait_for_catalog(_OPENCODE2_CATALOG_WAIT)

    def _wait_for_catalog(self, limit: float) -> None:
        """Wait, briefly, for opencode 2 to load its list of providers.

        opencode 2 answers ``/api/info`` before it has read its provider
        catalog, and until then lists no providers and no models at all; read
        in that moment, the model picker says nothing is connected. The
        catalog is in within about a second. Offline it may never come, so
        the wait is bounded and the server is used as it is.

        Providers are listed a moment before their models, and with nothing
        connected and opencode's free models turned off there may be no
        models at all; so once the providers are in, the models are given a
        short grace rather than the whole wait.
        """
        deadline = time.monotonic() + limit
        while time.monotonic() < deadline and self._proc.poll() is None:
            try:
                if opencode2.data(self.request("GET", "/api/model", timeout=5)):
                    return
                if opencode2.data(self.request("GET", "/api/integration", timeout=5)):
                    deadline = min(deadline, time.monotonic() + 2)
            except (OSError, ValueError):
                pass
            time.sleep(0.25)

    @property
    def base_url(self) -> str:
        return self._url

    def alive(self) -> bool:
        return self._proc.poll() is None

    def open(
        self,
        method: str,
        path: str,
        params: Optional[dict] = None,
        body: object = None,
        timeout: Optional[float] = 120,
    ):
        """The raw response, for callers that want to read it as it arrives."""
        import urllib.parse
        import urllib.request

        url = self._url + path
        query = {key: value for key, value in (params or {}).items() if value}
        if query:
            url += "?" + urllib.parse.urlencode(query)
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(url, data=data, method=method)
        request.add_header("Authorization", self._auth)
        if data is not None:
            request.add_header("Content-Type", "application/json")
        return urllib.request.urlopen(request, timeout=timeout)

    def request(
        self,
        method: str,
        path: str,
        params: Optional[dict] = None,
        body: object = None,
        timeout: Optional[float] = 120,
    ) -> object:
        with self.open(method, path, params, body, timeout) as response:
            raw = response.read().decode("utf-8", "replace")
        return json.loads(raw) if raw.strip() else None

    def stop(self) -> None:
        proc = self._proc
        try:
            if proc.poll() is None:
                if platform.system() != "Windows":
                    # It owns a SQLite database, so it is asked to close before
                    # it is made to. On Windows terminate() is TerminateProcess,
                    # which asks nothing and would leave its children behind, so
                    # there the tree is ended in one go below.
                    try:
                        proc.terminate()
                        proc.wait(timeout=5)
                    except (OSError, subprocess.TimeoutExpired):
                        pass
                process_utils.end_process_group(proc, timeout=5)
        finally:
            # Released whether the process was stopped just now or had already
            # exited on its own: a dead server's stdout pipe is still a handle
            # until something closes it.
            process_utils._close_process_pipes(proc)


def opencode_server() -> OpencodeServer:
    """The shared server, started on first use and reused from then on."""
    global _opencode_server, _opencode_server_path
    with _OPENCODE_SERVER_LOCK:
        running = _opencode_server
        if running is not None and running.alive():
            return running
        binary = find_backend_cli(BACKEND_OPENCODE)
        if not binary:
            _opencode_server_path = ""
            raise OSError(tr("opencode is not installed. Run: npm install -g @opencode/cli"))
        _opencode_server_path = _opencode_server_binary(binary)
        _opencode_server = _start_opencode_server(binary, _opencode_server_path)
        return _opencode_server


_OPENCODE_LOAD_SECONDS = 15.0


def opencode2_load_location(server: OpencodeServer, cwd: Optional[str]) -> None:
    """Have opencode 2 load a folder before anything is read about it.

    opencode 2 loads each folder's agents, providers and models the first
    time it is asked about that folder, and answers that first question
    before loading has finished: with an empty list. ``GET /api/location``
    answers only once the folder is loaded, so asking it first is what makes
    the questions after it get real answers.
    """
    where = opencode2.location(cwd)
    server.request("GET", "/api/location", params=where, timeout=60)
    # With plugins to load, 2.6.7 answers that early too, and its lists stay
    # empty for a second more. There is always an agent once it has loaded.
    until = time.monotonic() + _OPENCODE_LOAD_SECONDS
    while opencode2.data(server.request("GET", "/api/agent", params=where, timeout=60)) == []:
        if time.monotonic() >= until:
            return
        time.sleep(0.1)


def _start_opencode_server(binary: str, launch: str) -> OpencodeServer:
    """Start the opencode 2 server, refusing version 1 and guarding the database.

    ``launch`` is what is actually run, which on Windows can be the native
    executable behind an npm shim. The version is asked of that same
    executable: it is the one whose API is about to be spoken to, and a
    ``.cmd`` wrapper is not something to start without a shell. A version 1
    binary is never started, because BlindPilot speaks only opencode 2's API.
    Before the first launch against a version 1 database, that database is
    backed up beside itself, because opencode 2 then upgrades it in place.
    If the server then fails to start, the error names the backup.
    """
    if opencode_major_version(launch) < 2:
        raise OSError(_opencode_v1_message(binary))
    backup = _guard_opencode_database()
    try:
        return OpencodeServer(launch, 2)
    except OSError as exc:
        if backup is not None:
            raise OSError(
                tr(
                    "{error} BlindPilot backed up your opencode database before "
                    "starting opencode 2. The backup is at {backup}. Your "
                    "database has not been deleted.",
                    error=exc,
                    backup=backup,
                )
            ) from exc
        raise


def stop_opencode_server() -> None:
    """Shut the shared server down — on exit, and before an update replaces it."""
    global _opencode_server
    with _OPENCODE_SERVER_LOCK:
        running, _opencode_server = _opencode_server, None
    if running is not None:
        running.stop()


atexit.register(stop_opencode_server)


def _opencode_catalog(cwd: Optional[str] = None, refresh: bool = False) -> dict:
    """opencode's providers, their models, and the defaults it would pick.

    Asked per directory, because a project's own ``opencode.json`` can pin a
    model or turn providers off, and cached per directory for the same reason.
    Caching matters: the catalog is hundreds of models across nearly two
    hundred providers, and the picker is opened far more often than a
    project's set of providers changes.
    """
    key = cwd or ""
    with _OPENCODE_CATALOG_LOCK:
        cached = _opencode_catalog_cache.get(key)
    if cached is not None and not refresh:
        return cached
    server = opencode_server()
    where = opencode2.location(cwd)
    opencode2_load_location(server, cwd)
    catalog = opencode2.catalog(
        server.request("GET", "/api/provider", params=where, timeout=60),
        server.request("GET", "/api/model", params=where, timeout=60),
        server.request("GET", "/api/model/default", params=where, timeout=60),
        server.request("GET", "/api/command", params=where, timeout=60),
    )
    if catalog["providers"]:
        # An empty list is kept only for this answer: opencode 2 lists
        # nothing until its catalog has loaded, and remembering that
        # would say "nothing connected" until BlindPilot restarts.
        with _OPENCODE_CATALOG_LOCK:
            _opencode_catalog_cache[key] = catalog
    return catalog


def opencode_commands(cwd: Optional[str] = None) -> list[tuple[str, str]]:
    """The commands read for this directory, or none if it has not been read.

    Deliberately never asks the server: the slash picker opens on a key press,
    and the catalog is already read in the background whenever opencode is the
    chosen backend.
    """
    with _OPENCODE_CATALOG_LOCK:
        catalog = _opencode_catalog_cache.get(cwd or "")
    commands = catalog.get("commands") if catalog else None
    return list(commands) if isinstance(commands, list) else []


def _opencode_models_from_cli() -> list[str]:
    """The catalog as the CLI prints it, for when the server will not start."""
    binary = find_backend_cli(BACKEND_OPENCODE)
    if not binary or opencode_major_version(binary) < 2:
        # A version 1 binary is never run into a version 2 flow; asking its
        # version is the only question BlindPilot puts to it.
        return []
    try:
        # Listing models opens the same database, so it gets the same backup
        # before opencode 2 upgrades it that starting the server gets.
        _guard_opencode_database()
    except OSError:
        return []
    try:
        result = subprocess.run(
            [_opencode_server_binary(binary), "models"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            env=subprocess_env(binary),
            **process_utils.no_window_kwargs(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    models: list[str] = []
    for line in (result.stdout or "").splitlines():
        name = line.strip()
        if name and "/" in name and " " not in name and name not in models:
            models.append(name)
    return models


def opencode_model_options(
    cwd: Optional[str] = None,
) -> tuple[list[str], list[str], str, str, str]:
    """Every model opencode can reach, the effort levels they offer, and the
    model it would use if BlindPilot named none."""
    try:
        catalog = _opencode_catalog(cwd)
    except (OSError, ValueError) as exc:
        models = _opencode_models_from_cli()
        if not models:
            return (
                [],
                [],
                "",
                "",
                opencode_error_text(exc, tr("opencode's model list is unavailable.")),
            )
        return (
            models,
            list(_OPENCODE_EFFORT_ORDER),
            "",
            "",
            tr("Could not reach opencode's server; showing the list its CLI prints."),
        )

    models = []
    efforts: list[str] = []
    for provider in catalog["providers"]:
        if not isinstance(provider, dict):
            continue
        provider_id = str(provider.get("id") or "")
        entries = provider.get("models")
        if not provider_id or not isinstance(entries, dict):
            continue
        for model_id, model in sorted(entries.items()):
            models.append(f"{provider_id}/{model_id}")
            variants = model.get("variants") if isinstance(model, dict) else None
            if isinstance(variants, dict):
                for variant in variants:
                    if variant not in efforts:
                        efforts.append(variant)

    known = [effort for effort in _OPENCODE_EFFORT_ORDER if effort in efforts]
    efforts = known + sorted(effort for effort in efforts if effort not in known)
    if not models:
        return [], efforts, "", "", tr("opencode has no connected providers yet. Type /connect.")
    return models, efforts, opencode_default_model(catalog=catalog), "", ""


def opencode_default_model(cwd: Optional[str] = None, catalog: Optional[dict] = None) -> str:
    """The ``provider/model`` opencode itself would run, or "" if it has none."""
    try:
        catalog = catalog if catalog is not None else _opencode_catalog(cwd)
    except (OSError, ValueError):
        return ""
    configured = catalog.get("model")
    if isinstance(configured, str) and "/" in configured:
        return configured
    defaults = catalog.get("default") or {}
    for provider in catalog.get("providers") or []:
        if not isinstance(provider, dict):
            continue
        provider_id = str(provider.get("id") or "")
        model_id = defaults.get(provider_id)
        if provider_id and isinstance(model_id, str) and model_id:
            return f"{provider_id}/{model_id}"
    return ""


def opencode_split_model(model: str) -> tuple[str, str]:
    """``provider/model`` as the two halves the server asks for separately."""
    provider, _, name = (model or "").partition("/")
    return (provider.strip(), name.strip()) if name.strip() else ("", "")


def opencode_model_efforts(model: str, cwd: Optional[str] = None) -> list[str]:
    """The effort levels this one model offers, so an unusable one is dropped.

    opencode rejects a variant a model does not define, and the picker offers
    the levels pooled across every model, so the choice has to be checked
    against the model it is about to be sent with.
    """
    provider_id, model_id = opencode_split_model(model)
    if not provider_id:
        return []
    try:
        catalog = _opencode_catalog(cwd)
    except (OSError, ValueError):
        return []
    for provider in catalog["providers"]:
        if isinstance(provider, dict) and provider.get("id") == provider_id:
            entry = (provider.get("models") or {}).get(model_id)
            variants = entry.get("variants") if isinstance(entry, dict) else None
            return list(variants) if isinstance(variants, dict) else []
    return []


# ---- /connect: the providers, and the credentials that reach them ----


def opencode_providers() -> tuple[list[tuple[str, str]], set[str], str]:
    """Every provider opencode knows, and which of them are already connected.

    This is what its ``/connect`` command offers. The ones already reachable
    come first, so the list opens on what is actually in use.
    """
    try:
        server = opencode_server()
        listed, linked = opencode2.providers(server.request("GET", "/api/integration", timeout=60))
        return listed, linked, "" if listed else tr("opencode listed no providers.")
    except (OSError, ValueError) as exc:
        error = opencode_error_text(exc, tr("Could not read opencode's provider list."))
        _log_opencode_failure("could not read opencode's provider list", error)
        return [], set(), _opencode_providers_failure(error)


def _log_opencode_failure(what: str, error: str) -> None:
    """Write opencode's own words to the log, with which opencode said them.

    The dialog that shows the error is closed long before anybody asks for a
    bug report, so without this the exact text is gone. The resolved path is
    logged as well as the launcher because it names the package behind a shim.
    """
    path = _opencode_server_path
    try:
        resolved = os.path.realpath(path) if path else ""
    except (OSError, ValueError):
        resolved = ""
    try:
        logging.getLogger("blindpilot.opencode").warning(
            "%s: binary=%r resolved=%r error=%r",
            what,
            path or "(not found)",
            resolved if resolved != path else "",
            error[:2000],
        )
    except Exception:
        pass


def _opencode_providers_failure(error: str) -> str:
    """The dialog's explanation of an empty list, with opencode's words kept."""
    return tr(
        "The provider list is empty because opencode did not start or did not answer. "
        "opencode said: {error}\n\nThe full error is in BlindPilot's log.",
        error=error,
    )


def opencode_auth_methods(provider_id: str) -> list[dict]:
    """How this provider can be signed in to.

    Providers with nothing special to say are absent from opencode's own list;
    for them the only way in is an API key, which is what the fallback says.
    """
    try:
        server = opencode_server()
        offered = opencode2.auth_methods(
            server.request("GET", f"/api/integration/{_path_part(provider_id)}", timeout=60)
        )
        return offered or [{"type": "api", "label": tr("Manually enter API key")}]
    except (OSError, ValueError):
        return [{"type": "api", "label": tr("Manually enter API key")}]


def _opencode_write(
    method: str, path: str, body: Optional[dict], timeout: int, failure: str
) -> str:
    """Change what opencode has stored. Returns "" on success, else the error.

    Every one of these writes leaves the cached provider list stale, so the
    invalidation belongs with the write rather than with each caller: forget
    it once and the sign-in screen goes on showing an account that has just
    been disconnected.
    """
    try:
        opencode_server().request(method, path, body=body, timeout=timeout)
    except (OSError, ValueError) as exc:
        return opencode_error_text(exc, failure)
    invalidate_backend_cache(BACKEND_OPENCODE)
    return ""


def _path_part(value: str) -> str:
    """One id as a URL path segment, so an odd id cannot reach another route."""
    import urllib.parse

    return urllib.parse.quote(str(value), safe="")


def opencode_connect_api_key(provider_id: str, key: str, metadata: Optional[dict] = None) -> str:
    """Store an API key for a provider. Returns "" on success, else the error."""
    try:
        opencode_server()
    except OSError as exc:
        return opencode_error_text(
            exc, tr("Could not connect {provider_id}.", provider_id=provider_id)
        )
    answers = {str(k): str(v) for k, v in (metadata or {}).items() if v}
    body: dict = {"key": key}
    if answers:
        body["answer"] = answers
    return _opencode_write(
        "POST",
        f"/api/integration/{_path_part(provider_id)}/connect/key",
        body,
        60,
        tr("Could not connect {provider_id}.", provider_id=provider_id),
    )


def opencode_disconnect(provider_id: str) -> str:
    """Forget a provider's credentials. Returns "" on success, else the error."""
    failure = tr("Could not disconnect {provider_id}.", provider_id=provider_id)
    try:
        server = opencode_server()
        # Credentials are listed by integration; the list of stored
        # secrets (GET /api/credential) carries the secrets themselves and
        # is deliberately never read.
        stored, environment = opencode2.credential_ids(
            server.request("GET", f"/api/integration/{_path_part(provider_id)}", timeout=60)
        )
        if not stored:
            if environment:
                return tr(
                    "{provider_id} is connected through {environment} in the "
                    "environment, not a stored sign-in. Remove it there.",
                    provider_id=provider_id,
                    environment=", ".join(environment),
                )
            return tr("{provider_id} has no stored sign-in to remove.", provider_id=provider_id)
        for credential in stored:
            error = _opencode_write(
                "DELETE", f"/api/credential/{_path_part(credential)}", None, 60, failure
            )
            if error:
                return error
        return ""
    except (OSError, ValueError) as exc:
        return opencode_error_text(exc, failure)


def opencode_oauth_start(
    provider_id: str, method: int, inputs: Optional[dict] = None
) -> tuple[dict, str]:
    """Begin a browser sign-in. Returns (authorization, error).

    The authorization carries the URL to open, instructions worth reading out,
    and whether the provider finishes on its own ("auto") or hands back a code
    the user has to paste ("code").
    """
    try:
        server = opencode_server()
        return _opencode2_oauth_start(server, provider_id, method, inputs)
    except (OSError, ValueError) as exc:
        return {}, opencode_error_text(
            exc, tr("Could not start sign-in for {provider_id}.", provider_id=provider_id)
        )


# The OAuth attempt opencode 2 started for each integration, kept between the
# start of a browser sign-in and its finish: (attempt id, mode).
_OPENCODE2_ATTEMPTS: dict[str, tuple[str, str]] = {}
_OPENCODE2_ATTEMPTS_LOCK = threading.Lock()


def _opencode2_oauth_start(
    server: OpencodeServer, provider_id: str, method: int, inputs: Optional[dict]
) -> tuple[dict, str]:
    """Begin an opencode 2 browser sign-in by the method the dialog chose.

    The dialog chose by position in the list ``opencode_auth_methods`` gave
    it, so the same list is read again to find that method's own id.
    """
    path = f"/api/integration/{_path_part(provider_id)}"
    methods = opencode2.auth_methods(server.request("GET", path, timeout=60))
    chosen = methods[method] if 0 <= method < len(methods) else {}
    method_id = str(chosen.get("methodID") or "")
    if not method_id:
        return {}, tr(
            "opencode offers no browser sign-in for {provider_id}.", provider_id=provider_id
        )
    body: dict = {"methodID": method_id}
    answers = {str(k): str(v) for k, v in (inputs or {}).items() if v}
    if answers:
        body["answer"] = answers
    authorization = opencode2.authorization(
        server.request("POST", f"{path}/connect/oauth", body=body, timeout=120)
    )
    if not authorization.get("attemptID"):
        return {}, tr(
            "opencode did not start a sign-in for {provider_id}.", provider_id=provider_id
        )
    with _OPENCODE2_ATTEMPTS_LOCK:
        _OPENCODE2_ATTEMPTS[provider_id] = (authorization["attemptID"], authorization["method"])
    return authorization, ""


def _opencode2_oauth_finish(server: OpencodeServer, provider_id: str, code: str) -> str:
    """Finish an opencode 2 browser sign-in, waiting for it if it finishes itself."""
    with _OPENCODE2_ATTEMPTS_LOCK:
        attempt_id, mode = _OPENCODE2_ATTEMPTS.pop(provider_id, ("", ""))
    if not attempt_id:
        return tr(
            "There is no sign-in for {provider_id} in progress. Start it again.",
            provider_id=provider_id,
        )
    path = f"/api/integration/{_path_part(provider_id)}/connect/oauth/{_path_part(attempt_id)}"
    failure = tr("Could not finish signing in to {provider_id}.", provider_id=provider_id)
    try:
        if code:
            server.request("POST", f"{path}/complete", body={"code": code}, timeout=120)
            if mode == "code":
                invalidate_backend_cache(BACKEND_OPENCODE)
                return ""
        # Automatic sign-ins finish in the browser; the attempt says when.
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            finished, error = opencode2.attempt_outcome(server.request("GET", path, timeout=30))
            if finished:
                if not error:
                    invalidate_backend_cache(BACKEND_OPENCODE)
                return error
            time.sleep(1)
    except (OSError, ValueError) as exc:
        return opencode_error_text(exc, failure)
    return tr("{failure} It was not confirmed within five minutes.", failure=failure)


def opencode_oauth_finish(provider_id: str, method: int, code: str = "") -> str:
    """Complete a browser sign-in. Returns "" on success, else the error."""
    try:
        server = opencode_server()
        return _opencode2_oauth_finish(server, provider_id, code)
    except OSError as exc:
        return opencode_error_text(
            exc, tr("Could not finish signing in to {provider_id}.", provider_id=provider_id)
        )


def _opencode_tool_label(name: str, arguments: object) -> str:
    """One spoken line for a tool that has just started."""
    values = arguments if isinstance(arguments, dict) else {}
    detail = ""
    for key in ("command", "pattern", "filePath", "path", "query", "url", "description", "id"):
        value = values.get(key)
        if isinstance(value, str) and value.strip():
            detail = " ".join(value.split())
            break
    verbs = {
        "bash": tr("Running"),
        "edit": tr("Editing"),
        "write": tr("Writing"),
        "read": tr("Reading"),
        "glob": tr("Finding files"),
        "grep": tr("Searching"),
        "list": tr("Listing"),
        "webfetch": tr("Fetching"),
        "websearch": tr("Searching the web"),
        "task": tr("Delegating"),
        # opencode 2's names for three of those.
        "shell": tr("Running"),
        "subagent": tr("Delegating"),
        "patch": tr("Editing"),
        "execute": tr("Running code"),
    }
    verb = verbs.get(name) or tr("Using {name}", name=name)
    return f"{verb}: {detail}" if detail else verb


# Magic bytes to media types for attached pictures. The server has no upload
# endpoint, so bytes travel inline with the prompt as data: URLs.
_OPENCODE_IMAGE_MAGIC: tuple[tuple[bytes, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)

# Anything past this is named by path rather than sent as bytes: the model
# gets a file it can open instead of a payload that dwarfs the prompt.
_OPENCODE_MAX_ATTACHMENT_BYTES = 8 * 1024 * 1024


def _opencode_file_part(path: str) -> Optional[dict]:
    """One attached file as a prompt file part, or None to name it in text.

    Pictures travel as data: URLs with their media type (measured: a 1x1 PNG
    round-tripped through a prompt and was stored back with its filename),
    and so does anything that reads as text; anything else -- an unreadable
    file, a picture past the cap, bytes no model would read -- is named by its
    path in the prompt text instead.
    """
    import base64

    try:
        raw = Path(path).read_bytes()
    except OSError:
        return None
    if not raw or len(raw) > _OPENCODE_MAX_ATTACHMENT_BYTES:
        return None
    mime = ""
    for magic, kind in _OPENCODE_IMAGE_MAGIC:
        if raw.startswith(magic):
            mime = kind
            break
    if not mime and raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        mime = "image/webp"
    if not mime:
        try:
            raw.decode("utf-8")
        except ValueError:
            return None
        mime = "text/plain"
    return {
        "type": "file",
        "mime": mime,
        "filename": Path(path).name,
        "url": f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}",
    }


def _opencode_file_name(value: object) -> str:
    """The bare filename of a path the server wrote, whichever slashes it used."""
    text = str(value or "")
    return text.replace("\\", "/").rsplit("/", 1)[-1] if text else ""


class AgentWorker(Protocol):
    """The part of a backend's worker that the window actually drives.

    All four workers are threads, but a thread is not what the window wants
    from them: it wants to start a turn, ask whether it is still running, stop
    it, and wait for it to let go. Saying that here is what lets the window
    hold whichever worker the backend chose without knowing which one it is —
    and lets `cancel` be a method the code is allowed to call, rather than one
    a reader has to take on trust.
    """

    def start(self) -> None: ...

    def is_alive(self) -> bool: ...

    def steer(self, text: str) -> bool: ...

    def join(self, timeout: Optional[float] = None) -> None: ...

    def cancel(self) -> None: ...


# ----- What every backend must answer -----
#
# The app asks the same three account questions of every backend: is it signed
# in, what can it say about the account, and how much allowance is left. Worker
# selection now belongs to backend_workers, alongside its typed request.


@dataclass(frozen=True)
class BackendAdapter:
    """How one backend answers the questions asked of every backend."""

    auth_ok: Callable[[int], bool]
    account_lines: Callable[[str, int], list[str]]
    usage_lines: Callable[[str, int], list[str]]


def _cli_signed_in(backend: str, args: tuple[str, ...]) -> Callable[[int], bool]:
    """Signed in when this CLI subcommand exits successfully."""

    def check(timeout: int) -> bool:
        binary = find_backend_cli(backend)
        if not binary:
            return False
        program = _codex_app_server_binary(binary) if backend == BACKEND_CODEX else binary
        proc = subprocess.run(
            [program, *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            env=subprocess_env(binary),
            **process_utils.no_window_kwargs(),
        )
        return proc.returncode == 0

    return check


def _stored_signed_in(backend: str, read: Callable[[], bool]) -> Callable[[int], bool]:
    """Signed in when the CLI is installed and its stored credential says so."""

    def check(_timeout: int) -> bool:
        return bool(find_backend_cli(backend)) and read()

    return check


def _usage_lines(windows: Sequence[UsageWindow]) -> list[str]:
    return [line for line in map(_usage_window_line, _ordered_windows(windows)) if line]


def _hermes_auth_ok(timeout: int) -> bool:
    from hermes_backend import hermes_auth_ok

    return hermes_auth_ok(timeout=max(timeout, 25))


def _museai_auth_ok(timeout: int) -> bool:
    from museai_backend import museai_auth_ok

    return museai_auth_ok(timeout=max(timeout, 20))


def _commandcode_auth_ok(timeout: int) -> bool:
    # `command-code status` is a Node start-up plus a request; the default
    # twelve seconds has been enough, but give it room like Hermes.
    from commandcode_backend import commandcode_auth_ok

    return commandcode_auth_ok(timeout=max(timeout, 25))


def _gemini_auth_ok(_timeout: int) -> bool:
    from google_backend import gemini_auth_ok

    return gemini_auth_ok()


def _antigravity_auth_ok(timeout: int) -> bool:
    from google_backend import antigravity_auth_ok

    return antigravity_auth_ok(timeout=max(timeout, 30))


def _copilot_auth_ok(timeout: int) -> bool:
    from copilot_backend import copilot_auth_ok

    return copilot_auth_ok(timeout=max(timeout, 20))


def _museai_account_lines() -> list[str]:
    from museai_backend import museai_account_lines

    return museai_account_lines()


def _commandcode_account_lines() -> list[str]:
    from commandcode_backend import commandcode_account_lines

    return commandcode_account_lines()


def _commandcode_usage_lines(timeout: int) -> list[str]:
    from commandcode_backend import commandcode_balance_lines

    return commandcode_balance_lines(timeout)


def _antigravity_usage_lines(binary: str, timeout: int) -> list[str]:
    from google_backend import antigravity_balance_lines, antigravity_quota_lines

    return antigravity_quota_lines(binary, timeout) + antigravity_balance_lines(binary, timeout)


def _copilot_usage_lines(binary: str, timeout: int) -> list[str]:
    from copilot_backend import copilot_balance_lines

    return copilot_balance_lines(binary, timeout)


def _gemini_account_lines() -> list[str]:
    from google_backend import gemini_account_lines

    return gemini_account_lines()


def _antigravity_account_lines() -> list[str]:
    from google_backend import antigravity_account_lines

    return antigravity_account_lines()


def _copilot_account_lines() -> list[str]:
    from copilot_backend import copilot_account_lines

    return copilot_account_lines()


ADAPTERS: dict[str, BackendAdapter] = {
    BACKEND_CLAUDE: BackendAdapter(
        auth_ok=_cli_signed_in(BACKEND_CLAUDE, ("auth", "status")),
        account_lines=lambda binary, timeout: _claude_account_lines(
            *_probe_backend(binary, ["auth", "status"], timeout)
        ),
        usage_lines=_claude_usage_lines,
    ),
    BACKEND_CODEX: BackendAdapter(
        auth_ok=_cli_signed_in(BACKEND_CODEX, ("login", "status")),
        account_lines=lambda binary, timeout: _codex_account_lines(
            *_probe_backend(binary, ["login", "status"], timeout)
        ),
        usage_lines=_codex_usage_lines,
    ),
    BACKEND_FREEBUFF: BackendAdapter(
        auth_ok=_stored_signed_in(
            BACKEND_FREEBUFF, lambda: _freebuff_signed_in(_freebuff_account())
        ),
        account_lines=lambda _binary, _timeout: _freebuff_account_lines(),
        usage_lines=lambda _binary, timeout: _usage_lines(
            _freebuff_usage_windows(_freebuff_usage_payload(timeout))
        ),
    ),
    BACKEND_OPENCODE: BackendAdapter(
        auth_ok=_stored_signed_in(BACKEND_OPENCODE, lambda: bool(_opencode_providers())),
        account_lines=lambda _binary, _timeout: _opencode_account_lines(),
        usage_lines=lambda _binary, _timeout: [],
    ),
    BACKEND_HERMES: BackendAdapter(
        auth_ok=_hermes_auth_ok,
        account_lines=lambda _binary, _timeout: _hermes_account_lines(),
        usage_lines=_hermes_usage_lines,
    ),
    BACKEND_MUSE: BackendAdapter(
        auth_ok=lambda _timeout: _muse_signed_in_checked(),
        account_lines=lambda _binary, _timeout: _muse_account_lines(),
        usage_lines=lambda _binary, _timeout: _usage_lines(
            _muse_usage_windows(_muse_usage_payload())
        ),
    ),
    BACKEND_MUSEAI: BackendAdapter(
        auth_ok=_museai_auth_ok,
        account_lines=lambda _binary, _timeout: _museai_account_lines(),
        usage_lines=lambda _binary, _timeout: [],
    ),
    BACKEND_COMMANDCODE: BackendAdapter(
        auth_ok=_commandcode_auth_ok,
        account_lines=lambda _binary, _timeout: _commandcode_account_lines(),
        usage_lines=lambda _binary, timeout: _commandcode_usage_lines(timeout),
    ),
    BACKEND_GEMINI: BackendAdapter(
        auth_ok=_gemini_auth_ok,
        account_lines=lambda _binary, _timeout: _gemini_account_lines(),
        usage_lines=lambda _binary, _timeout: [],
    ),
    BACKEND_ANTIGRAVITY: BackendAdapter(
        auth_ok=_antigravity_auth_ok,
        account_lines=lambda _binary, _timeout: _antigravity_account_lines(),
        usage_lines=_antigravity_usage_lines,
    ),
    BACKEND_COPILOT: BackendAdapter(
        auth_ok=_copilot_auth_ok,
        account_lines=lambda _binary, _timeout: _copilot_account_lines(),
        usage_lines=_copilot_usage_lines,
    ),
}


def _adapter(backend: str) -> BackendAdapter:
    """This backend's answers, or a KeyError naming the one that is missing."""
    backend = normalize_backend(backend)
    adapter = ADAPTERS.get(backend)
    if adapter is None:
        raise KeyError(f"no backend adapter for {backend}")
    return adapter
