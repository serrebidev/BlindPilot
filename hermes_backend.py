"""Hermes Agent backend for BlindPilot.

Hermes Agent (https://github.com/NousResearch/hermes-agent) speaks several
protocols. This adapter uses its TUI gateway JSON-RPC, which Hermes documents
as the protocol for "custom hosts that want fine-grained control of sessions,
slash commands, approvals, and streaming events" — everything a screen-reader
front end needs, and the one Hermes protocol that runs over *both* a local
pipe and a network socket.

That last property is why this adapter uses the TUI gateway rather than
Hermes' ACP mode. ACP is stdio-only, so a remote Hermes would have needed a
second, unrelated protocol and a second worker. Here one worker drives both:

    local   -- ``python -m tui_gateway.entry`` over a pipe, nothing to configure
    remote  -- the same JSON-RPC over a WebSocket to ``hermes serve``

The wire format is identical on both paths — one JSON object per line, no
Content-Length framing — because Hermes' own TUI parses stdout lines and
WebSocket frames with the same call. So :class:`HermesWorker` is written
against a transport interface and never learns which one it got.

Copyright (c) 2026 doubletaponair and BlindPilot contributors.
Based on the original Claude Code Reader application by doubletaponair:
https://github.com/doubletaponair/claude-code-reader
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import queue
import re
import shutil
import subprocess
import threading
import time
import urllib.parse
from http.cookiejar import CookieJar
from pathlib import Path
from typing import Any, Optional, Protocol, Sequence

from certificates import certificate_context
from owned_process import owned_popen
from process_utils import read_stderr_lines
from localization import tr

# Hermes' launcher is a plain executable on PATH, but the gateway itself is a
# Python module inside Hermes' own virtual environment. A GUI cannot rely on
# either being importable, so both are located on disk instead.
HERMES_SOURCE_DIRNAME = "hermes-agent"
HERMES_GATEWAY_MODULE = "tui_gateway.entry"

# The subprotocol a running gateway's WebSocket answers to, and the bounded
# wait for asking Hermes whether one is already running. The protocol name is
# Hermes' own (``gateway.session_contract.CANONICAL_GATEWAY_PROTOCOL``
# upstream); it is spelled out here because the check below runs against an
# installed Hermes, whose modules BlindPilot cannot import.
GATEWAY_WS_PROTOCOL = "hermes-gateway-v1"
GATEWAY_ATTACH_TIMEOUT = 20.0

# Hermes writes warnings to stderr that have nothing to do with the protocol:
# SQLite build advisories, optional-tool notices, MCP server descriptions.
# Treating those as failures would break sessions that are working fine, so
# stderr is only ever used to explain an exit that already happened.
STDERR_KEEP_LINES = 20


def _no_window_kwargs() -> dict:
    """``subprocess`` keyword arguments that keep children off the screen."""
    if platform.system() == "Windows":
        return {"creationflags": 0x08000000}  # CREATE_NO_WINDOW
    return {}


def _text_output_kwargs() -> dict:
    """Decode a child's output as UTF-8, whatever the console code page is.

    Windows defaults to the legacy ANSI code page here, which raises
    UnicodeDecodeError the moment a child prints a byte outside it -- Hermes'
    own banner is enough to trigger it. Everything read from Hermes is UTF-8,
    so that is what gets asked for, and undecodable bytes are replaced rather
    than allowed to abort a check.
    """
    return {"text": True, "encoding": "utf-8", "errors": "replace"}


# --------------------------------------------------------------------------
# Locating Hermes
# --------------------------------------------------------------------------


def hermes_home() -> Path:
    """Where Hermes keeps its configuration, sessions, and installed source.

    Hermes' own default (``hermes_constants._platform_default_hermes_home``) is
    ``%LOCALAPPDATA%\\hermes`` on Windows and ``~/.hermes`` elsewhere. Its
    Windows installer no longer sets HERMES_HOME persistently, so a fresh
    install leaves nothing in the environment and only the default is right.
    """
    override = os.environ.get("HERMES_HOME", "").strip()
    if override:
        return Path(override).expanduser()
    if platform.system() == "Windows":
        local = os.environ.get("LOCALAPPDATA", "").strip()
        return (Path(local) if local else Path.home() / "AppData" / "Local") / "hermes"
    return Path.home() / ".hermes"


def hermes_source_root() -> Optional[Path]:
    """The Hermes source tree, which is what ``-m tui_gateway.entry`` needs.

    Hermes installs itself under its home directory rather than into the
    interpreter running BlindPilot, so importing it is not an option: the
    gateway has to be launched as a subprocess out of that tree.
    """
    candidates = [hermes_home() / HERMES_SOURCE_DIRNAME]
    if platform.system() == "Windows":
        # Where the official Windows installer puts the source tree, measured:
        # %LOCALAPPDATA%\hermes\hermes-agent, with HERMES_HOME set
        # persistently for the shells that start afterwards. A process that
        # was already running when the installer finished -- this application,
        # during a wizard-driven install -- has the old environment, so the
        # default location is checked on disk rather than trusted from it.
        local = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        candidates.append(local / "hermes" / HERMES_SOURCE_DIRNAME)
    launcher = shutil.which("hermes")
    if launcher:
        # A packaged install ships the launcher next to the venv that holds the
        # source, so walk up from it before giving up.
        here = Path(launcher).resolve().parent
        candidates.extend([here.parent, here.parent.parent])
    for candidate in candidates:
        if (candidate / HERMES_GATEWAY_MODULE.split(".")[0]).is_dir():
            return candidate
    return None


def _pm_venv(root: Path) -> Optional[Path]:
    """The environment Hermes' package manager (PM) committed for *root*.

    Installs made since PM took over keep no venv in the checkout: it lives at
    ``<home>/installs/<key>/environments/<generation>/venv`` and is recorded in
    ``<home>/installs/<key>/facts.json``. ``<key>`` is the first 16 hex digits
    of the SHA-256 of the resolved checkout path (``pm.environments.install_key``
    upstream). The home that owns the checkout is the one it sits in, so that
    is asked first.
    """
    key = hashlib.sha256(str(root.resolve()).encode("utf-8")).hexdigest()[:16]
    for home in dict.fromkeys((root.parent, hermes_home())):
        try:
            facts = json.loads(
                (home / "installs" / key / "facts.json").read_text(encoding="utf-8-sig")
            )
            venv = Path(facts["packages"]["venv"]["environment"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if (venv / "pyvenv.cfg").is_file():
            return venv
    return None


def hermes_python() -> Optional[str]:
    """The interpreter that can import Hermes, i.e. the one in its venv.

    PM's committed environment wins over an in-tree ``venv``: an install that
    predates PM keeps its old in-tree venv after migrating, and that copy goes
    stale. A fresh install has only PM's, which is why it used to read as "not
    installed".
    """
    root = hermes_source_root()
    if root is None:
        return None
    names = ("python.exe", "python") if platform.system() == "Windows" else ("python3", "python")
    venvs = [v for v in (_pm_venv(root),) if v] + [root / "venv", root / ".venv"]
    for venv in venvs:
        for directory in ("Scripts", "bin"):
            for name in names:
                candidate = venv / directory / name
                if candidate.is_file():
                    return str(candidate)
    return None


def find_hermes_cli() -> Optional[str]:
    """Hermes' own launcher, used for version and authentication checks."""
    found = shutil.which("hermes")
    if found:
        return found
    home = Path.home()
    venv_roots = [hermes_home()]
    if platform.system() == "Windows":
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
        # The official Windows installer's bin directory -- measured, next to
        # the managed uv it installs -- ahead of the older guesses.
        candidates = [
            local / "hermes" / "bin" / "hermes.exe",
            local / "hermes" / "bin" / "hermes",
            home / ".local" / "bin" / "hermes.exe",
            home / ".local" / "bin" / "hermes",
            local / "Programs" / "hermes" / "hermes.exe",
        ]
        venv_roots.append(local / "hermes")
    else:
        candidates = [
            home / ".local" / "bin" / "hermes",
            Path("/usr/local/bin/hermes"),
            Path("/opt/homebrew/bin/hermes"),
        ]
    # The gateway's own venv launcher, which the older code only looked for
    # through `bin/hermes` -- a POSIX layout. On Windows the venv is
    # `Scripts\hermes.exe`, so a complete install looked incomplete.
    for base in venv_roots:
        venv = base / HERMES_SOURCE_DIRNAME / "venv"
        if platform.system() == "Windows":
            candidates.extend([venv / "Scripts" / "hermes.exe", venv / "Scripts" / "hermes"])
        else:
            candidates.append(venv / "bin" / "hermes")
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def hermes_installed() -> bool:
    """Whether a local Hermes can actually be driven, not merely found.

    The launcher alone is not enough: the gateway is a module in Hermes' venv,
    so a copy with a launcher but no importable source cannot run a session.
    """
    return hermes_python() is not None or wsl_hermes_available()


# --------------------------------------------------------------------------
# Hermes inside WSL
#
# A very common arrangement on Windows: the desktop is a Windows program, but
# Hermes lives in a WSL distribution, where it was installed with the same
# one-line installer as on Linux. Nothing in Windows' PATH points at it, so
# without this it looks like Hermes is not installed at all -- which is what a
# Windows machine with a perfectly good Hermes reported before this existed.
#
# The gateway speaks over stdin and stdout, and "wsl.exe -e" connects those
# straight through, so the same protocol works with no translation. Paths are
# the one thing that does not carry across, which is why the working directory
# is converted below rather than passed as-is.
# --------------------------------------------------------------------------


# Cached because every backend check would otherwise start a WSL process, and
# the answer cannot change while the app is running.
_WSL_HERMES: Optional[str] = None
_WSL_CHECKED = False

# How long a history query inside WSL may take. The dialog runs this on the GUI
# thread, so it has to fail rather than freeze the window.
WSL_QUERY_TIMEOUT = 20.0


def wsl_exe() -> Optional[str]:
    """Windows' WSL launcher, or None when this is not Windows."""
    if platform.system() != "Windows":
        return None
    return shutil.which("wsl.exe") or shutil.which("wsl")


def wsl_hermes_path(timeout: int = 20) -> Optional[str]:
    """Hermes' path inside WSL, or None when there is no Hermes there."""
    global _WSL_HERMES, _WSL_CHECKED
    if _WSL_CHECKED:
        return _WSL_HERMES
    launcher = wsl_exe()
    if not launcher:
        return None
    try:
        proc = subprocess.run(
            [launcher, "-e", "sh", "-lc", "command -v hermes"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
            **_text_output_kwargs(),
            **_no_window_kwargs(),
        )
    except (OSError, subprocess.TimeoutExpired):
        # Not an answer: WSL starting cold can take longer than this.
        return None
    _WSL_CHECKED = True
    if proc.returncode != 0:
        return None
    path = (proc.stdout or "").strip().splitlines()
    _WSL_HERMES = path[0].strip() if path and path[0].strip() else None
    return _WSL_HERMES


def wsl_hermes_available() -> bool:
    """Whether a Hermes in WSL can be driven from this Windows desktop."""
    return wsl_hermes_python() is not None


# Cached alongside the launcher: same reasoning, same lifetime.
_WSL_PYTHON: Optional[str] = None
_WSL_PYTHON_CHECKED = False
_WSL_STATE_DB: Optional[str] = None
_WSL_STATE_DB_CHECKED = False


def wsl_hermes_python(timeout: int = 25) -> Optional[str]:
    """The interpreter inside WSL that can import Hermes' gateway.

    Hermes' launcher has no subcommand for this protocol, so the gateway has to
    be started as a module -- which means finding the interpreter of the venv
    Hermes installed itself into. Its home is resolved inside WSL rather than
    guessed from Windows, so a distribution with HERMES_HOME set, or a home
    directory that is not /home/<user>, still works.
    """
    global _WSL_PYTHON, _WSL_PYTHON_CHECKED
    if _WSL_PYTHON_CHECKED:
        return _WSL_PYTHON
    launcher = wsl_exe()
    if not launcher:
        return None
    # Printed by WSL's own shell, so ${HERMES_HOME:-$HOME/.hermes} is expanded
    # there and the answer is a path that exists on that side.
    probe = (
        'root="${HERMES_HOME:-$HOME/.hermes}/' + HERMES_SOURCE_DIRNAME + '"; '
        'for p in "$root/venv/bin/python3" "$root/venv/bin/python"; do '
        'if [ -x "$p" ] && [ -d "$root/' + HERMES_GATEWAY_MODULE.split(".")[0] + '" ]; '
        'then printf %s "$p"; exit 0; fi; done; exit 1'
    )
    try:
        proc = subprocess.run(
            [launcher, "-e", "sh", "-lc", probe],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
            **_text_output_kwargs(),
            **_no_window_kwargs(),
        )
    except (OSError, subprocess.TimeoutExpired):
        # The probe never ran, so nothing is known: the flag stays clear and
        # the next call tries again rather than caching the failure forever.
        return None
    _WSL_PYTHON_CHECKED = True
    if proc.returncode != 0:
        return None
    found = (proc.stdout or "").strip()
    _WSL_PYTHON = found or None
    return _WSL_PYTHON


def wsl_state_db() -> Optional[str]:
    """Hermes' session store inside WSL, as the POSIX path WSL sees.

    Both the path and Hermes' home are resolved inside WSL rather than guessed,
    so a distribution with HERMES_HOME set still works.
    """
    global _WSL_STATE_DB, _WSL_STATE_DB_CHECKED
    if _WSL_STATE_DB_CHECKED:
        return _WSL_STATE_DB
    launcher = wsl_exe()
    if not launcher:
        return None
    try:
        proc = subprocess.run(
            [
                launcher,
                "-e",
                "sh",
                "-lc",
                'db="${HERMES_HOME:-$HOME/.hermes}/state.db"; [ -f "$db" ] && printf %s "$db"',
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=25,
            **_text_output_kwargs(),
            **_no_window_kwargs(),
        )
    except (OSError, subprocess.TimeoutExpired):
        # The probe never ran -- a cold distribution, a timeout -- so nothing
        # is known. The flag stays clear and the next call probes again instead
        # of caching the failure for the rest of the run.
        return None
    _WSL_STATE_DB_CHECKED = True
    if proc.returncode != 0:
        return None
    found = (proc.stdout or "").strip()
    _WSL_STATE_DB = found or None
    return _WSL_STATE_DB


def wsl_sqlite_query(sql: str, params: "Sequence" = ()) -> "list[dict]":
    """Run one read-only query against Hermes' store from inside WSL.

    The store is also reachable from Windows under \\\\wsl.localhost, but Hermes
    keeps it in WAL mode and WAL needs shared memory that a network share
    cannot provide: SQLite answers "database is locked" and no conversation is
    ever listed. Running the query on WSL's side avoids the problem instead of
    working around it.

    The query and its parameters are passed as JSON on stdin rather than
    interpolated into a shell command, so no value is ever quoted into code.
    Rows come back as JSON, which is why the caller gets plain dicts.
    """
    launcher = wsl_exe()
    store = wsl_state_db()
    if not launcher or not store:
        return []
    reader = (
        "import json,sqlite3,sys\n"
        "req=json.load(sys.stdin)\n"
        "db=sqlite3.connect('file:'+req['db']+'?mode=ro',uri=True,timeout=5.0)\n"
        "db.row_factory=sqlite3.Row\n"
        "try:\n"
        "    rows=[dict(r) for r in db.execute(req['sql'],tuple(req['params'])).fetchall()]\n"
        "finally:\n"
        "    db.close()\n"
        "json.dump(rows,sys.stdout,default=str)\n"
    )
    payload = json.dumps({"db": store, "sql": sql, "params": list(params)})
    try:
        proc = subprocess.run(
            [launcher, "-e", "python3", "-c", reader],
            input=payload,
            capture_output=True,
            timeout=WSL_QUERY_TIMEOUT,
            **_text_output_kwargs(),
            **_no_window_kwargs(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    if proc.returncode != 0:
        return []
    try:
        rows = json.loads(proc.stdout or "[]")
    except ValueError:
        return []
    return rows if isinstance(rows, list) else []


def windows_path_to_wsl(path: str) -> str:
    """Translate a Windows working directory into its WSL equivalent.

    Only the drive-letter form is translated, since that is what the folder
    picker produces. Anything already in POSIX form, or a network path with no
    WSL equivalent, is passed through for WSL itself to interpret.
    """
    text = str(path or "").strip()
    if len(text) >= 2 and text[1] == ":" and text[0].isalpha():
        drive = text[0].lower()
        # Collapse repeated separators: "D:\\projekty\\\\x" and a trailing slash
        # both otherwise produce a path with empty components in it.
        parts = [p for p in text[2:].replace("\\", "/").split("/") if p]
        return f"/mnt/{drive}/" + "/".join(parts) if parts else f"/mnt/{drive}"
    return text.replace("\\", "/")


def wsl_path_to_windows(path: str) -> str:
    """Translate a WSL path back into the Windows form, where one exists.

    Hermes records the working directory as it saw it, so a conversation run
    through WSL carries "/mnt/d/work". Reopening it in a Windows desktop needs
    the drive-letter form back. Paths inside the distribution's own filesystem
    have no drive-letter equivalent and are returned unchanged, for the caller
    to reject.
    """
    text = str(path or "").strip().replace("\\", "/")
    parts = [p for p in text.split("/") if p]
    if len(parts) >= 2 and parts[0].lower() == "mnt" and len(parts[1]) == 1:
        drive = parts[1].upper()
        rest = "\\".join(parts[2:])
        return f"{drive}:\\{rest}" if rest else f"{drive}:\\"
    return str(path or "")


def hermes_auth_ok(timeout: int = 25) -> bool:
    """Best-effort, non-interactive check that Hermes has a model configured.

    Hermes has no ``auth status`` command, and ``hermes model`` is the
    interactive picker rather than a report, so neither can answer this. What
    makes Hermes usable is a configured provider and model, and ``hermes
    status`` prints both without prompting for anything. Its exit code is 0
    even when nothing is set up, so the output is what gets inspected.
    """
    binary = find_hermes_cli()
    if not binary:
        wsl_path = wsl_hermes_path()
        launcher = wsl_exe()
        if not wsl_path or not launcher:
            return False
        command = [launcher, "-e", wsl_path, "status"]
    else:
        command = [binary, "status"]
    try:
        proc = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
            **_text_output_kwargs(),
            **_no_window_kwargs(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    if proc.returncode != 0:
        return False
    for line in (proc.stdout or "").splitlines():
        # "Model:" followed by anything real means a provider is selected. The
        # line is decorated for the terminal, so only its shape is relied on.
        if "Model:" in line:
            value = line.split("Model:", 1)[1].strip()
            if value and value.lower() not in ("(not set)", "not set", "none", "-"):
                return True
    return False


# --------------------------------------------------------------------------
# Transports
# --------------------------------------------------------------------------


# How long to wait for a remote handshake. Long enough for a sleepy machine on
# a private network, short enough that a wrong address is reported rather than
# leaving the user listening to silence.
REMOTE_CONNECT_TIMEOUT = 20.0

# Read timeouts that mean "nothing arrived yet", not "the connection is gone".
# The websocket library raises its own timeout type, and the socket underneath
# raises the built-in one; a client that cannot tell either from a real failure
# hangs up on a connection that is still healthy. Named as a tuple so the
# reading loop states the distinction once, where it is easy to check.
_WS_TIMEOUT_ERRORS: tuple = (TimeoutError,)
try:  # pragma: no cover - depends on the optional remote dependency
    from websocket import WebSocketTimeoutException as _WSTimeout  # type: ignore

    _WS_TIMEOUT_ERRORS = (_WSTimeout, TimeoutError)
except ImportError:
    # The local (stdio) path does not need websocket-client at all, so its
    # absence must not stop the application starting.
    pass

# Credential kinds the remote settings can hold.
#
# "token" is the session token of a Hermes bound to the loopback address, where
# it needs no login of its own. "password" is for a Hermes reachable from
# another machine: any non-loopback bind makes Hermes require a real login, and
# the WebSocket upgrade then wants a one-shot ticket rather than a token.
#
# Those tickets live thirty seconds -- measured, not assumed -- so pasting one
# into a settings field is not usable. The password is stored instead and the
# ticket is minted automatically before each connection.
REMOTE_CREDENTIALS = ("token", "password")

# What Hermes' WebSocket upgrade accepts as a query parameter. Deliberately
# separate from REMOTE_CREDENTIALS: a password is stored in the settings but
# never sent this way -- it buys a ticket first.
WS_QUERY_CREDENTIALS = ("token", "ticket")

# Opt-in for a password login over a plain-HTTP address. Without it a remote
# given as ws:// refuses the login rather than handing the password to the
# network in clear text; the environment variable is the escape hatch for a
# trusted private link the user has decided is acceptable.
INSECURE_LOGIN_ENV = "BLINDPILOT_HERMES_ALLOW_INSECURE_LOGIN"


def _insecure_login_allowed() -> bool:
    """Whether the user has explicitly accepted a clear-text password login."""
    return os.environ.get(INSECURE_LOGIN_ENV, "").strip() == "1"


def _http_base(url: str) -> str:
    """The plain-HTTP origin behind a gateway URL, for the routes beside it.

    Hermes' login and ticket routes are ordinary HTTP on the same host the
    WebSocket lives on, so the address a user configures has to be turned back
    into one. In one place, because the login, the ticket request and the
    gate probe all have to agree on it or they sign in to different servers.
    """
    base = url.split("?", 1)[0]
    for prefix, replacement in (("wss://", "https://"), ("ws://", "http://")):
        if base.startswith(prefix):
            base = replacement + base[len(prefix) :]
            break
    return base[: -len("/api/ws")] if base.endswith("/api/ws") else base


def hermes_asks_for_a_login(url: str, timeout: float = REMOTE_CONNECT_TIMEOUT) -> Optional[bool]:
    """Whether this Hermes requires a sign-in of its own, or a session token.

    The two arrangements take different credentials, and Hermes does not
    announce which one it is running: a Hermes bound to a public address
    demands a login and refuses the legacy session token outright, while one
    bound to the loopback address has no login to offer and refuses a ticket.
    Getting it wrong produces a refusal that looks exactly like a wrong
    password, which is how a correct password gets reported as broken.

    ``GET /api/auth/providers`` separates them: it is a public route on a
    dashboard that requires a login and answers with the provider list, and a
    Hermes that does not require one refuses it. Measured against both
    arrangements. ``None`` when the question cannot be answered -- the caller
    then says less rather than guessing.
    """
    import urllib.error
    import urllib.request

    base = _http_base(url)
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=certificate_context()))
    request = urllib.request.Request(base + "/api/auth/providers", method="GET")
    try:
        with opener.open(request, timeout=timeout) as response:
            json.loads(response.read() or b"{}")
            return True
    except urllib.error.HTTPError as exc:
        # A response body left unread warns "Implicitly cleaning up" when it is
        # collected, which CI's ``pytest -W error`` turns into a failure.
        code = exc.code
        exc.close()
        return False if code in (401, 403) else None
    except Exception:  # noqa: BLE001 - DNS, TLS, and proxy errors all land here
        return None


def mint_ws_ticket(url: str, username: str, password: str) -> tuple[str, str]:
    """Log in with a password and return a WebSocket ticket and its session.

    A Hermes reachable from another machine requires a login of its own, and
    its WebSocket upgrade then accepts only a ticket, which lives thirty
    seconds. So the desktop stores the password and does this every time it
    connects, rather than asking anyone to paste a value that expires while
    they are typing it.

    Returns ``(ticket, cookies)``: the ticket for the upgrade's query string,
    and the ``Cookie:`` header value of the session this login established, for
    the same upgrade to send. See :func:`_cookie_header` for why the second
    half is not optional.

    Raises ``OSError`` with a message worth showing when the login fails.
    """
    import urllib.error
    import urllib.request

    base = _http_base(url)

    # The login and ticket routes are plain HTTP beside the WebSocket, so a
    # remote given as ws:// would carry the password in clear text. Refusing is
    # the default; the environment variable above is the deliberate opt-in.
    if base.startswith("http://") and not _insecure_login_allowed():
        raise OSError(
            tr(
                "Hermes at {base} does not use TLS, so a password sent there would "
                "cross the network in clear text and will not be sent. Configure "
                "the remote with a wss:// address (turn on TLS, or put an https "
                "reverse proxy in front of it). If this connection is trusted and "
                "you accept the risk, set {INSECURE_LOGIN_ENV}=1.",
                base=base,
                INSECURE_LOGIN_ENV=INSECURE_LOGIN_ENV,
            )
        )

    # One jar spans the whole exchange and is handed back to the caller. The
    # login sets Hermes' own session cookie on it, and whatever sits between
    # the desktop and Hermes sets its own alongside: a load balancer's affinity
    # cookie, an auth proxy's session. A jar made here and dropped on return is
    # how the upgrade went out with no cookie at all while every client that
    # worked sent one.
    jar = CookieJar()
    # The packaged build's trust store, not OpenSSL's default, which the frozen
    # macOS build ships empty.
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=certificate_context()),
        urllib.request.HTTPCookieProcessor(jar),
    )

    def _post(path: str, body: Optional[dict]) -> dict:
        data = json.dumps(body).encode() if body is not None else b""
        request = urllib.request.Request(
            base + path,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with opener.open(request, timeout=REMOTE_CONNECT_TIMEOUT) as response:
            return json.loads(response.read() or b"{}")

    try:
        _post(
            "/auth/password-login",
            {"provider": "basic", "username": username, "password": password},
        )
    except urllib.error.HTTPError as exc:
        # An HTTPError carries its response body, and one left open warns
        # "Implicitly cleaning up" when it is collected -- under ``-W error``
        # that is a failure, and in real use it holds the response stream
        # until then. Close it before the exception turns into a message.
        code = exc.code
        exc.close()
        if code in (401, 403):
            raise OSError(
                tr("Hermes at {base} rejected that username and password.", base=base)
            ) from exc
        if code == 400:
            # Hermes answers 400 to a Host it was not told to expect, which is
            # what a reverse proxy sending its own Host produces. Nothing about
            # the password is involved, and "HTTP 400" alone reads like one.
            raise OSError(
                tr(
                    "Hermes at {base} refused the address, not the password: it only "
                    "answers to the name it was given. Set dashboard.public_url on that "
                    "Hermes to the address you are connecting to, or start it with "
                    "'hermes serve --host 0.0.0.0'.",
                    base=base,
                )
            ) from exc
        raise OSError(
            tr("Could not sign in to Hermes at {base}: HTTP {code}", base=base, code=code)
        ) from exc
    except Exception as exc:  # noqa: BLE001 - network, DNS, TLS all land here
        raise OSError(_remote_failure_message(base, exc)) from exc

    try:
        payload = _post("/api/auth/ws-ticket", None)
    except urllib.error.HTTPError as exc:
        code = exc.code
        exc.close()
        raise OSError(_no_ticket_message(base, code)) from exc
    except Exception as exc:  # noqa: BLE001
        raise OSError(
            tr("Signed in to Hermes at {base}, but it issued no ticket.", base=base)
        ) from exc
    ticket = str(payload.get("ticket") or "")
    if not ticket:
        raise OSError(tr("Signed in to Hermes at {base}, but it issued no ticket.", base=base))
    return ticket, _cookie_header(jar, url)


def _cookie_header(jar: "CookieJar", url: str) -> str:
    """The ``Cookie:`` value a WebSocket upgrade should carry, from the login's jar.

    ``?ticket=`` is what Hermes' own upgrade reads, but it is not the only
    thing the request has to get past. A load balancer picks its back end from
    an affinity cookie and hands a cookie-less client whichever instance it
    likes, so a ticket minted on one is unknown to the next; an auth proxy
    decides from a session cookie of its own. Both set those cookies on the
    login that has just happened, and every client that works -- the dashboard
    in a browser, Hermes' own desktop -- sends them on the upgrade. BlindPilot
    sent none, which is asking to be refused by whichever layer was watching
    while every other client is let through.

    The jar is asked which cookies it would send to this address rather than
    read out wholesale, so a cookie belonging to another host -- an SSO host
    the login was redirected through -- stays there, an expired one is dropped,
    and a Secure one is withheld over an unencrypted ``ws://``. ``wss`` counts
    as secure, which is what a browser does with the same cookie.
    """
    import urllib.request

    request = urllib.request.Request(url)
    jar.add_cookie_header(request)
    return request.get_header("Cookie") or ""


def _no_ticket_message(base: str, code: int) -> str:
    """Say why a signed-in session got no ticket, and which setting to change.

    The sign-in itself succeeded -- Hermes checked the password and set a
    session -- so the failure is about the ticket, and there are two very
    different reasons for it. Asking Hermes which arrangement it is running
    tells them apart instead of guessing at the one the user cannot see.
    """
    asks = hermes_asks_for_a_login(base)
    if asks is False:
        return tr(
            "Hermes at {base} did not ask for a sign-in, so it issued no ticket. It "
            "accepts only its own session token: choose Session token in Remote Hermes.",
            base=base,
        )
    if asks is True:
        return tr(
            "Hermes at {base} asked for a sign-in, and then did not recognise the "
            "session it had just issued (HTTP {code}). A proxy in front of it may be "
            "dropping its cookies.",
            base=base,
            code=code,
        )
    return tr(
        "Signed in to Hermes at {base}, but it issued no ticket (HTTP {code}).",
        base=base,
        code=code,
    )


def remote_ws_url(host: str, port: int = 9119, secure: bool = False) -> str:
    """Build the gateway URL from the parts a user actually types.

    Asking for a whole ``ws://host:port/api/ws`` is asking to get the path
    wrong, so the settings take a host and a port and the path is added here.
    """
    host = host.strip()
    # Tolerate someone pasting a full URL anyway.
    for prefix in ("ws://", "wss://", "http://", "https://"):
        if host.lower().startswith(prefix):
            secure = prefix in ("wss://", "https://")
            host = host[len(prefix) :]
            break
    host = host.rstrip("/")
    if host.endswith("/api/ws"):
        host = host[: -len("/api/ws")].rstrip("/")
    if host.startswith("[") and "]:" in host:
        # A bracketed IPv6 address with a port, "[::1]:9119".
        host, _, given_port = host.rpartition("]:")
        host += "]"
        if given_port.isdigit():
            port = int(given_port)
    elif ":" in host and not host.startswith("["):
        host, _, given_port = host.rpartition(":")
        if given_port.isdigit():
            port = int(given_port)
    scheme = "wss" if secure else "ws"
    return f"{scheme}://{host}:{port}/api/ws"


def _authenticated_ws_url(url: str, token: str, credential: str) -> str:
    """Put the credential in the query string, where the upgrade looks for it.

    The name has to be one Hermes' upgrade recognises -- ``token`` for a
    loopback server, ``ticket`` for a gated one. That is a different list from
    :data:`REMOTE_CREDENTIALS`, which is what the *settings* can hold: a
    password is stored, but never sent as a query parameter. Validating against
    the wrong list is exactly how a minted ticket went out as ``?token=`` and
    was rejected.
    """
    if not token:
        return url
    name = credential if credential in WS_QUERY_CREDENTIALS else "token"
    separator = "&" if "?" in url else "?"
    return f"{url}{separator}{name}={urllib.parse.quote(token, safe='')}"


def _redacted_ws_url(url: str) -> str:
    """The address without any credential, safe to show or speak."""
    return url.split("?", 1)[0]


def _remote_failure_message(url: str, exc: Exception) -> str:
    """Say what to do about a failed connection, not just that it failed.

    A blind user cannot glance at a log, so the message has to carry the
    diagnosis: refused means nothing is listening, a rejected handshake means
    the key is wrong, a timeout means the machine is not answering.

    This is the fallback for a failure with no context to reason from. A
    WebSocket upgrade that came back with a status has one, and
    :func:`_upgrade_refused_message` uses it instead -- the same status means
    different things depending on which credential was presented and whether
    the sign-in had already succeeded.
    """
    detail = str(exc).strip() or exc.__class__.__name__
    lowered = detail.lower()
    status = _handshake_status(exc)
    if status or "handshake" in lowered:
        code = f" (HTTP {status})" if status else ""
        return tr(
            "Hermes at {url} refused the connection key{code}. Check the key in "
            "Remote Hermes settings, then try again.",
            url=url,
            code=code,
        )
    if "refused" in lowered:
        return tr(
            "Nothing is listening at {url}. Start Hermes there with "
            "'hermes serve', then try again.",
            url=url,
        )
    if "name or service not known" in lowered or "getaddrinfo" in lowered:
        return tr("The address {url} could not be found. Check the host name.", url=url)
    if "timed out" in lowered or "timeout" in lowered:
        # A closed port on a reachable machine also reports a timeout rather
        # than a refusal, so name both causes instead of guessing one.
        return tr(
            "{url} did not answer. Check that Hermes is running there with "
            "'hermes serve', and that the machine is awake and reachable.",
            url=url,
        )
    return tr("Could not reach Hermes at {url}: {detail}", url=url, detail=detail)


# A WebSocket upgrade that is refused never becomes a connection: the server
# answers the HTTP request with a status instead of the 101 that would open it.
# That status is the one piece of evidence saying which layer refused, and the
# client library carries it either as an attribute or only inside the message,
# depending on the version.
_HANDSHAKE_STATUS_RE = re.compile(r"handshake status\s+(\d{3})", re.IGNORECASE)


def _handshake_status(exc: Exception) -> int:
    """The HTTP status the server refused the upgrade with, or 0 if it did not.

    The message alone cannot distinguish "the credential is wrong" from
    "something between here and Hermes refused", and reporting one as the other
    is what sent a correct password back to the settings screen.
    """
    code = getattr(exc, "status_code", None)
    if isinstance(code, int) and 100 <= code <= 599:
        return code
    match = _HANDSHAKE_STATUS_RE.search(str(exc))
    return int(match.group(1)) if match else 0


def _refusal_evidence(exc: Exception) -> str:
    """Something in front of Hermes by its own name, or "" when Hermes refused.

    Hermes' own refusal is bare -- an empty 403 with no body, measured against
    ``hermes serve`` -- because uvicorn answers a WebSocket its application
    turns down with a blank 403 and nothing else. Anything that leaves a body
    of its own is a different program writing its own error page, which is the
    only way from here to tell "Hermes turned down the ticket" apart from
    "something between this computer and Hermes turned down the WebSocket".
    Both look like a 403 otherwise, and they have opposite fixes.

    The name is quoted rather than trusted: a ``Server`` header is whatever the
    daemon chooses to call itself.
    """
    headers = getattr(exc, "resp_headers", None)
    body = getattr(exc, "resp_body", None) or b""
    if not body:
        return ""
    server = ""
    if isinstance(headers, dict):
        server = str(headers.get("server") or headers.get("Server") or "").strip()
    return (
        tr("something calling itself {server}", server=server)
        if server
        else tr("something that is not Hermes")
    )


def _upgrade_refused_message(
    url: str,
    status: int,
    *,
    credential: str,
    verified: bool,
    asks_for_login: Optional[bool],
    refuser: str = "",
) -> str:
    """Explain a refused WebSocket upgrade from the evidence, not from habit.

    Every refusal used to be reported as a wrong key. The key is correct in
    most of them -- the sign-in had just succeeded on one of these paths -- so
    the one thing the user was told to check was the one thing that was fine.
    The status, plus which credential was presented, says which layer refused.

    ``refuser`` is :func:`_refusal_evidence`'s reading of the refusal itself,
    and it matters most on the password path, where the message used to send
    the user off to check that a proxy allows WebSocket connections -- the one
    thing a working browser dashboard already proves. It does not say which
    Hermes gate answered, because a refused handshake carries no close code;
    it says whether Hermes answered at all.
    """
    if status in (401, 403):
        if verified and refuser:
            # The sign-in for this very connection already succeeded, so the
            # password is proven, and the refusal is not Hermes'. Saying "check
            # the key" or "check that the proxy allows WebSockets" would both be
            # untrue: something is answering in Hermes' place.
            return tr(
                "Hermes at {url} accepted the username and password, then refused the "
                "connection (HTTP {status}), but the refusal is not Hermes' own: it came "
                "from {refuser}. The password is not the problem and neither is the key, "
                "so look at what is between this computer and Hermes.",
                url=url,
                status=status,
                refuser=refuser,
            )
        if verified:
            # Empty refusal, so Hermes answered and turned the ticket down. A
            # ticket is only known to the process that minted it, and the login
            # that minted this one reached Hermes, so the WebSocket has to reach
            # the same Hermes -- which a load balancer in front of several does
            # not manage without session affinity.
            return tr(
                "Hermes at {url} accepted the username and password, then refused the "
                "connection (HTTP {status}) and gave no reason of its own, which is how it "
                "refuses a ticket it did not issue. The password is not the problem: the "
                "WebSocket has to reach the same Hermes that signed you in. If that address "
                "is a load balancer in front of more than one Hermes, that is what to check.",
                url=url,
                status=status,
            )
        if credential == "token" and asks_for_login:
            return tr(
                "Hermes at {url} refused the session token. That Hermes is reachable from "
                "other computers, so it requires a sign-in instead of a token: choose "
                "Username and password in Remote Hermes, then try again.",
                url=url,
            )
        return tr(
            "Hermes at {url} refused the connection key (HTTP {status}). Check the key "
            "in Remote Hermes settings, then try again.",
            url=url,
            status=status,
        )
    if status in (404, 405):
        return tr(
            "There is nothing at {url} to connect to (HTTP {status}). A proxy in front of "
            "that address may not be passing WebSocket connections through to Hermes.",
            url=url,
            status=status,
        )
    if status >= 500:
        return tr(
            "The server at {url} failed the connection (HTTP {status}). Hermes may not be "
            "running there, or the proxy in front of it may not be reaching it.",
            url=url,
            status=status,
        )
    return tr(
        "Hermes at {url} refused the connection (HTTP {status}). Check the address and the "
        "key in Remote Hermes settings, then try again.",
        url=url,
        status=status,
    )


class Transport(Protocol):
    """One JSON-RPC connection to Hermes, local or remote.

    Both transports carry the same protocol, so the worker is written against
    this interface and never branches on which one it was handed.
    """

    def send(self, message: dict) -> bool:
        """Write one frame. ``False`` means the peer is gone."""
        ...

    def receive(self, timeout: float) -> Optional[dict]:
        """Read one frame, or ``None`` when nothing arrived in ``timeout``."""
        ...

    def close(self) -> None:
        """Release the connection."""
        ...

    def connected(self) -> bool:
        """Whether this connection can still carry another turn."""
        ...

    def failure_detail(self) -> str:
        """Why the connection ended, for a message a user can act on."""
        ...


class JsonRpcCalls:
    """Request numbering and frame shapes for a worker driving a JSON-RPC peer.

    Hermes' gateway and Muse's host are both JSON-RPC 2.0 over a
    line-delimited pipe, so both workers number their requests and build
    their frames the same way; what differs is only what each does with the
    replies, which stays in the workers.

    Ids start at 101 because both peers also send requests of their own down
    the same pipe (approvals, questions), and a client that started at 1
    would be numbering alongside them.
    """

    _request_id = 100
    # Stop and steer fire from the window's thread while the turn loop
    # numbers its own requests; an unlocked += can hand both the same id.
    _id_lock = threading.Lock()

    def _next_id(self) -> int:
        with self._id_lock:
            self._request_id += 1
            return self._request_id

    @staticmethod
    def _rpc_frame(method: str, params: Optional[dict], request_id: Optional[int] = None) -> dict:
        """One frame: a request when given an id, a notification without one."""
        frame: dict = {"jsonrpc": "2.0"}
        if request_id is not None:
            frame["id"] = request_id
        frame["method"] = method
        if params is not None:
            frame["params"] = params
        return frame


# Hermes' own client bootstrap, run under Hermes' interpreter: it discovers
# the gateway already owning this profile's home and mints the one-shot
# session ticket for attaching to it. BlindPilot reuses that machinery rather
# than reimplementing discovery -- the private control socket, the ticket
# grant and the endpoint validation are all Hermes-internal and move with it.
# Prints one JSON line: {"url": ..., "protocols": [...]} or {"error": ...}.
_BOOTSTRAP_PROBE = """
import importlib.util
import json
import sys

spec = importlib.util.spec_from_file_location("gateway_bootstrap", sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
try:
    result = module.bootstrap(False)
except Exception as exc:
    print(json.dumps({"error": str(exc)}))
else:
    print(json.dumps(result))
"""


def running_gateway_target() -> Optional[tuple[str, list[str]]]:
    """Where to attach to a gateway already running for this home, if any.

    Returns ``(url, subprotocols)`` for the running gateway's WebSocket, or
    ``None`` when no gateway owns the home -- or when the installed Hermes
    predates the attach machinery, in which case the caller falls back to
    starting a gateway of its own exactly as before.

    Only the native path is probed: a Hermes inside WSL (driven from a
    Windows desktop) has no interpreter visible on this side, so it keeps
    the spawn path and the refusal message below. ponytail: probe through
    wsl.exe if a WSL user hits the refusal.
    """
    python = hermes_python()
    root = hermes_source_root()
    if not python or root is None:
        return None
    script = root / "ui-tui" / "scripts" / "gateway_bootstrap.py"
    if not script.is_file():
        return None
    env = os.environ.copy()
    env.pop("PYTHONHOME", None)
    existing = env.get("PYTHONPATH", "").strip()
    env["PYTHONPATH"] = f"{root}{os.pathsep}{existing}" if existing else str(root)
    env["HERMES_PYTHON_SRC_ROOT"] = str(root)
    try:
        completed = subprocess.run(
            [python, "-c", _BOOTSTRAP_PROBE, str(script)],
            capture_output=True,
            timeout=GATEWAY_ATTACH_TIMEOUT,
            env=env,
            **_text_output_kwargs(),
            **_no_window_kwargs(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    for line in reversed(completed.stdout.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            result = json.loads(line)
        except ValueError:
            continue
        if not isinstance(result, dict):
            return None
        url = result.get("url")
        protocols = result.get("protocols")
        if (
            isinstance(url, str)
            and url.startswith(("ws://", "wss://"))
            and isinstance(protocols, list)
            and protocols
            and all(isinstance(item, str) for item in protocols)
            and GATEWAY_WS_PROTOCOL in protocols
        ):
            return url, list(protocols)
        return None
    return None


def local_transport(cwd: str) -> "StdioTransport | WebSocketTransport":
    """The transport for a Hermes on this machine.

    A gateway already running for the configured home owns that home's
    sessions and database, and a second gateway is refused -- so attach to
    the running one when there is one, and only spawn a private gateway
    when there is not.
    """
    target = running_gateway_target()
    if target is not None:
        url, protocols = target
        return WebSocketTransport(url, "", subprotocols=protocols)
    return StdioTransport(cwd)


class StdioTransport:
    """A JSON-RPC host as a child process, spoken to over its pipes.

    This is the zero-configuration path: no address, no port, no key. The
    frames are newline-delimited JSON, which is why stdout is read by line.

    Hermes' gateway is what it runs by default, and finding that gateway is
    the only part of this class that is about Hermes. ``muse serve`` speaks
    the same framing down the same kind of pipe, so it is driven through this
    class as well: ``argv`` is a command line the caller has already worked
    out, and ``peer`` is the name a failure message calls it by.
    """

    def __init__(
        self, cwd: str, *, argv: Optional[Sequence[str]] = None, peer: str = "Hermes"
    ) -> None:
        self._cwd = cwd
        self._argv = list(argv) if argv is not None else None
        self._peer = peer
        self._proc: Optional[subprocess.Popen] = None
        self._frames: "list[dict]" = []
        self._frames_lock = threading.Lock()
        self._frames_ready = threading.Condition(self._frames_lock)
        self._stderr: list[str] = []
        self._closed = False
        # cancel() and steer() write from the GUI thread while the worker may
        # be mid-write of a large frame; two text writers would interleave.
        self._send_lock = threading.Lock()

    def start(self) -> None:
        """Launch the child. Raises ``OSError`` if it cannot be started."""
        command, cwd, env = self._launch_arguments()
        self._proc = owned_popen(
            command,
            cwd=cwd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            encoding="utf-8",
            errors="replace",
            env=env,
            **_no_window_kwargs(),
        )
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()

    def _launch_arguments(self) -> tuple[list[str], Optional[str], Optional[dict[str, str]]]:
        """What to run, where to run it, and in which environment."""
        if self._argv is not None:
            # A caller that already knows its command line: Muse, whose
            # launcher muse_backend has located and which wants nothing
            # changed in its environment. An argv that runs through wsl.exe
            # carries its own --cd, so Popen is given no working directory --
            # it would only accept a Windows path anyway.
            through_wsl = (
                platform.system() == "Windows" and Path(self._argv[0]).stem.lower() == "wsl"
            )
            cwd = None if through_wsl else self._cwd
            return list(self._argv), cwd, None
        python = hermes_python()
        root = hermes_source_root()
        env = os.environ.copy()
        if python and root is not None:
            # Hermes on this side of the machine: run its own interpreter.
            #
            # The gateway imports itself from the source tree, and Hermes' own
            # launcher clears these two before exec'ing, so mirror that: a
            # stale PYTHONHOME from the host application would break the child.
            env.pop("PYTHONHOME", None)
            existing = env.get("PYTHONPATH", "").strip()
            env["PYTHONPATH"] = f"{root}{os.pathsep}{existing}" if existing else str(root)
            env["HERMES_PYTHON_SRC_ROOT"] = str(root)
            command = [python, "-m", HERMES_GATEWAY_MODULE]
            cwd = self._cwd
        else:
            # Hermes inside WSL, driven from a Windows desktop. Its interpreter
            # is invisible to Windows, so the gateway is started with WSL's own
            # launcher instead. The module is asked for rather than a
            # subcommand, because Hermes has no CLI subcommand for this
            # protocol -- checked, rather than assumed.
            #
            # The working directory is translated and handed to WSL, not to
            # Popen, which only understands Windows paths.
            wsl_python = wsl_hermes_python()
            launcher = wsl_exe()
            if not wsl_python or not launcher:
                raise OSError(tr("Hermes Agent is installed but its Python environment is missing"))
            command = [
                launcher,
                "--cd",
                windows_path_to_wsl(self._cwd),
                "-e",
                wsl_python,
                "-m",
                HERMES_GATEWAY_MODULE,
            ]
            # Popen's cwd is a Windows path; WSL was already told where to run.
            cwd = None
        return command, cwd, env

    def _read_stdout(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                frame = json.loads(line)
            except ValueError:
                # Not protocol. Hermes keeps stdout clean, so this is either a
                # library printing over it or a truncated line; either way the
                # remedy is the same as for stderr - remember it for the
                # failure message and carry on.
                self._stderr.append(line[:400])
                continue
            with self._frames_ready:
                if self._proc is proc:
                    self._frames.append(frame)
                    self._frames_ready.notify_all()
        with self._frames_ready:
            self._closed = True
            self._frames_ready.notify_all()

    def _read_stderr(self) -> None:
        proc = self._proc
        if proc is None:
            return
        # No lock: this reader is the only one for the connection's stderr, and
        # the list is read as a tail by the same turn.
        read_stderr_lines(proc.stderr, self._stderr, STDERR_KEEP_LINES)

    def send(self, message: dict) -> bool:
        proc = self._proc
        if proc is None or proc.stdin is None:
            return False
        try:
            with self._send_lock:
                proc.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
                proc.stdin.flush()
        except (OSError, ValueError):
            return False
        return True

    def receive(self, timeout: float) -> Optional[dict]:
        # The wait applies after the stream has closed too. A caller that polls
        # for frames would otherwise spin at full speed on a dead pipe.
        with self._frames_ready:
            if not self._frames:
                self._frames_ready.wait(timeout)
            if self._frames:
                return self._frames.pop(0)
        return None

    def close(self) -> None:
        proc = self._proc
        if proc is None:
            return
        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except (OSError, ValueError):
            pass
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    proc.kill()
                except OSError:
                    pass
        job = getattr(proc, "_blindpilot_job", None)
        if job is not None:
            job.close()
        # Close the read pipes too, and only after the child is gone so the
        # reader threads are not left reading a closed handle. Leaving them to
        # the garbage collector raises ResourceWarning: unclosed file, which
        # CI's `pytest -W error` turns into a failed build - and, being
        # unraisable, it is reported against whichever test happened to be
        # running when the collector ran, not the one that opened the pipe.
        # (The same class of defect upstream fixed for its one-shot sound
        # players by keeping them referenced until reaped.)
        for stream in (proc.stdout, proc.stderr):
            if stream is None:
                continue
            try:
                stream.close()
            except (OSError, ValueError):
                pass
        # The child is finished with; dropping the reference lets Popen's own
        # finalizer see an already-waited process rather than a live one.
        self._proc = None
        with self._frames_ready:
            self._closed = True
            self._frames.clear()
            self._frames_ready.notify_all()

    def connected(self) -> bool:
        """Whether the child process is still running and usable.

        The counterpart of the remote check, so a caller holding a connection
        between turns asks the same question of either transport. The process
        is polled rather than trusted: a host that died without closing its
        pipe would otherwise be reported as connected, and a caller waiting
        on it would sit out its whole deadline.
        """
        proc = self._proc
        return proc is not None and proc.poll() is None and not self._closed

    def failure_detail(self) -> str:
        # The raw gateway-exit line names Hermes' lock files and tells a
        # terminal user to "attach to it instead" -- an instruction this app
        # already tried to follow before spawning. Say the actionable part.
        if self._peer == "Hermes" and any(
            "owned by a running gateway" in line for line in self._stderr
        ):
            return tr(
                "Hermes is already running for this profile, and Blind Pilot "
                "could not attach to it. Close the other Hermes window or "
                "stop its gateway, then try again."
            )
        detail = "\n".join(self._stderr[-6:]).strip()
        return detail or tr(
            "{peer} closed the connection before the turn completed", peer=self._peer
        )


class WebSocketTransport:
    """A Hermes running elsewhere, reached over ``hermes serve``.

    The point of this path is a Hermes that lives on another machine — a
    home server, or a WSL instance reached over a private network — so the
    desktop can drive it without a terminal. The protocol is the same as the
    local path; only the pipe changes.

    Authentication is a query parameter, not a header. Hermes' HTTP routes do
    accept ``X-Hermes-Session-Token``, but the WebSocket upgrade reads its
    credential from the URL and refuses the handshake without one - a header
    alone is answered with 403. Two credential names are meant for a client a
    person configures: ``token`` for the server's session token, and
    ``ticket`` for the one-shot ticket minted after a password login on a
    server reachable from outside this machine.

    The ticket is not the only thing the upgrade carries. The cookies the login
    established go with it, because a ticket is known only to the process that
    minted it: a load balancer that hands the upgrade to a different Hermes
    refuses one it never issued, and an auth proxy refuses an upgrade with no
    session of its own. Both are decided by a cookie, and every client that
    works sends one. See ``_cookie_header``.

    The connection is read by a thread of its own, which matters for a
    connection held between turns. A Hermes bound to a public address (the
    case whenever it is reached over a private network) pings every 20 seconds
    and closes a connection that does not answer within 20 more; the client
    library only answers those pings from inside a receive call. So a
    connection nobody is reading is dropped by the server within about half a
    minute, and the reading thread is what keeps it alive while it waits.
    Frames arriving with no one waiting for them queue up rather than being
    lost, so an event that lands between turns is still there for the next one.
    """

    def __init__(
        self,
        url: str,
        token: str = "",
        credential: str = "token",
        username: str = "",
        subprotocols: Optional[Sequence[str]] = None,
    ) -> None:
        self._base_url = url
        # A gateway on this machine is attached to, not signed into: its
        # one-shot ticket travels as a WebSocket subprotocol (Hermes' own
        # attach shape), not as a query credential, and there is no token.
        self._subprotocols = list(subprotocols) if subprotocols else None
        self._token = token
        self._credential = credential if credential in REMOTE_CREDENTIALS else "token"
        self._username = username or "hermes"
        # Kept credential-free for anything shown to the user: a token spoken
        # aloud by a screen reader is a token read out to the room.
        self._display_url = _redacted_ws_url(url)
        # Annotated rather than left to inference: `websocket` is imported inside
        # `start()` so a user on another backend need not have it installed, and
        # with no type here mypy reads the attribute as `None` and rejects the
        # assignment in `start()` on a machine where the package ships its own
        # types. Deliberately loose: naming `WebSocket` would fail wherever it
        # is untyped instead, which is the same problem the other way round.
        self._ws: Optional[Any] = None
        self._error = ""
        self._frames: "queue.Queue[dict]" = queue.Queue()
        self._reader: Optional[threading.Thread] = None
        self._closing = threading.Event()

    def start(self) -> None:
        """Connect. Raises ``OSError`` with a message worth showing a user."""
        try:
            from websocket import create_connection  # type: ignore
        except ImportError as exc:  # pragma: no cover - dependency probe
            raise OSError(
                tr("Remote Hermes needs the websocket-client package: pip install websocket-client")
            ) from exc
        signed_in = False
        cookies = ""
        if self._subprotocols:
            url = self._base_url
        elif self._credential == "password":
            # A Hermes reachable from another machine requires its own login,
            # and the ticket it then issues lives thirty seconds -- so it is
            # minted here, immediately before use, rather than stored.
            ticket, cookies = mint_ws_ticket(self._base_url, self._username, self._token)
            url = _authenticated_ws_url(self._base_url, ticket, "ticket")
            # Past this point the password is proven: Hermes checked it and
            # issued a ticket. A refusal from here on is not a wrong key, and
            # saying it was is how a correct password got reported as broken.
            signed_in = True
        else:
            url = _authenticated_ws_url(self._base_url, self._token, "token")
        # The credentials the login was given, so the upgrade arrives as the
        # same client the sign-in did rather than as a stranger asking for a
        # ticket nobody minted for it. See `_cookie_header`.
        extra: dict = {"cookie": cookies} if cookies else {}
        if self._subprotocols:
            extra["subprotocols"] = list(self._subprotocols)
            # The gateway refuses a loopback ticket whenever an Origin header is
            # present (an Origin means a browser, and browsers get the Webapp's
            # gate instead), and websocket-client sends one by default. The
            # result was a bare HTTP 403 that looked exactly like a wrong key.
            extra["suppress_origin"] = True
        try:
            self._ws = create_connection(
                url,
                timeout=REMOTE_CONNECT_TIMEOUT,
                # The reading thread and the sending turn touch the connection
                # from different threads, which the library only supports when
                # asked to.
                enable_multithread=True,
                # The packaged build's trust store; see certificates.py.
                sslopt={"context": certificate_context()},
                **extra,
            )

        except Exception as exc:  # noqa: BLE001 - any failure is "cannot reach it"
            self._error = str(exc)
            status = _handshake_status(exc)
            if not status:
                raise OSError(_remote_failure_message(self._display_url, exc)) from exc
            if self._subprotocols:
                # No key was involved: the attach presents a one-shot ticket the
                # gateway on this computer minted moments ago.
                raise OSError(
                    tr(
                        "The Hermes gateway running on this computer refused the connection "
                        "(HTTP {status}). No key is involved here; restart Hermes, then try again.",
                        status=status,
                    )
                ) from exc
            # Only a token can be swapped for a password, and only a server that
            # answers the question is worth asking.
            asks = (
                hermes_asks_for_a_login(self._base_url)
                if self._credential == "token" and status in (401, 403)
                else None
            )
            raise OSError(
                _upgrade_refused_message(
                    self._display_url,
                    status,
                    credential=self._credential,
                    verified=signed_in,
                    asks_for_login=asks,
                    refuser=_refusal_evidence(exc),
                )
            ) from exc
        if self._subprotocols:
            # The gateway echoes the canonical protocol when it accepted the
            # ticket; anything else answered the upgrade, and talking to it
            # as if it were the gateway would fail later and worse.
            answered = getattr(self._ws, "subprotocol", None)
            if answered is not None and answered != GATEWAY_WS_PROTOCOL:
                self.close()
                raise OSError(
                    tr(
                        "The running Hermes gateway answered with an unexpected "
                        "protocol ({answered}); it may be a different Hermes "
                        "version than the one installed.",
                        answered=answered,
                    )
                )
        self._closing.clear()
        self._reader = threading.Thread(target=self._read_forever, daemon=True)
        self._reader.start()

    def _read_forever(self) -> None:
        """Read frames into the queue for as long as the connection lives.

        Reading continuously is what answers the server's keepalive pings, so
        this is not merely a convenience: without it a connection held between
        turns is closed by the server after about half a minute.

        A read that times out is NOT the end of the connection. The socket
        carries the connect timeout into every later operation, so any quiet
        stretch longer than that raises a timeout here, and treating it as a
        dead peer would stop the reader and with it the ping replies.
        """
        ws = self._ws
        if ws is None:
            return
        while not self._closing.is_set():
            try:
                raw = ws.recv()
            except _WS_TIMEOUT_ERRORS:
                # Nothing arrived in time. The connection is untouched, and the
                # library has already answered any ping from inside recv, so the
                # only correct thing to do is read again.
                continue
            except Exception as exc:  # noqa: BLE001
                if not self._closing.is_set():
                    self._error = str(exc)
                return
            if not raw:
                continue
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8", "replace")
            try:
                self._frames.put(json.loads(raw))
            except ValueError:
                # Hermes speaks JSON per frame; anything else is not ours to
                # interpret, and dropping it is better than stopping the read.
                continue

    def send(self, message: dict) -> bool:
        """Write one frame. ``False`` means the peer is gone.

        A dead reading thread counts as gone, even when the socket still
        accepts bytes, because nobody would read the reply. Refusing here
        turns a silent loss into a message the turn can report.
        """
        if self._ws is None:
            return False
        reader = self._reader
        if reader is not None and not reader.is_alive() and not self._closing.is_set():
            if not self._error:
                self._error = tr("the connection to Hermes stopped being read")
            return False
        try:
            self._ws.send(json.dumps(message, ensure_ascii=False))
        except Exception as exc:  # noqa: BLE001
            self._error = str(exc)
            return False
        return True

    def receive(self, timeout: float) -> Optional[dict]:
        """The next frame the reader has, or ``None`` if none arrived in time.

        ``None`` is not a failure: the caller polls, and a turn spends most of
        its time waiting. A dead connection is reported through
        ``failure_detail`` instead, which the caller already consults.
        """
        try:
            return self._frames.get(timeout=max(0.0, timeout))
        except queue.Empty:
            return None

    def close(self) -> None:
        self._closing.set()
        if self._ws is not None:
            try:
                self._ws.close()
            except Exception:  # noqa: BLE001
                pass

    def connected(self) -> bool:
        """Whether this connection is still usable for another turn.

        Consulted before a held connection is reused: a server restart or a
        network drop is only discovered by the reading thread, which records it
        and stops.
        """
        if self._ws is None or self._closing.is_set():
            return False
        reader = self._reader
        return reader is not None and reader.is_alive()

    def failure_detail(self) -> str:
        if self._error:
            return tr(
                "Lost the connection to Hermes at {display_url}: {error}",
                display_url=self._display_url,
                error=self._error,
            )
        return tr(
            "Hermes at {display_url} closed the connection before the turn completed",
            display_url=self._display_url,
        )


# --------------------------------------------------------------------------
# The model picker
# --------------------------------------------------------------------------

# Asking the gateway costs a Python start-up, so the picker is given a bounded
# wait rather than being allowed to hang the dialog open.
MODEL_QUERY_TIMEOUT = 60.0

# What joins a provider to a model in one picker row.
#
# Not a colon. Hermes reads a colon prefix as a provider only when the left
# side is a provider it ships with; a user-defined one (any `providers:` or
# `custom_providers:` entry) is not on that list, so the whole row would be
# taken as a model name and the turn sent to the wrong endpoint. The two
# halves travel as separate protocol fields instead, and this separator only
# has to survive BlindPilot's own UI and settings. " · " appears in no
# provider slug or model id, and a screen reader reads the row as two parts.
MODEL_ROW_SEPARATOR = " · "

# The reasoning levels Hermes accepts on ``session.create``.
#
# Taken from its own validator (``hermes_constants.VALID_REASONING_EFFORTS``)
# plus "none", which that validator reads as "think as little as possible"
# rather than as an unknown word. Hermes ignores a level it does not
# recognise, so a saved value from an older list can never break a turn -- it
# just leaves the profile's own setting in place.
#
# This is a fixed list rather than something read from the catalog because the
# levels are not per-provider: the same set is offered for every model.
HERMES_EFFORTS = (
    "none",
    "minimal",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
    "ultra",
)


def split_model_row(row: str) -> tuple[str, str]:
    """Split a picker row into ``(provider, model)``.

    A row typed by hand, or restored from a version that saved the old
    colon-joined form, may have no separator at all: then there is no provider
    to name and the whole string is the model, which is exactly what Hermes
    does with a bare model name -- resolve it against the current provider.
    """
    text = (row or "").strip()
    if not text:
        return "", ""
    if MODEL_ROW_SEPARATOR in text:
        provider, _, model = text.partition(MODEL_ROW_SEPARATOR)
        return provider.strip(), model.strip()
    return "", text


def _model_rows(payload: dict) -> tuple[list[str], str]:
    """Flatten Hermes' provider catalog into picker rows.

    Hermes groups models under providers and can have the same model name in
    more than one of them, so each row is qualified with its provider. The
    row is BlindPilot's own form; ``split_model_row`` takes it apart before
    anything is sent to Hermes.
    """
    models: list[str] = []
    current = ""
    providers = payload.get("providers")
    if not isinstance(providers, list):
        return models, current
    for provider in providers:
        if not isinstance(provider, dict):
            continue
        slug = str(provider.get("slug") or "").strip()
        if not slug:
            continue
        # An unauthenticated provider is listed so the user can see it exists,
        # but picking one would fail at the first turn.
        if provider.get("authenticated") is False:
            continue
        entries = provider.get("models")
        if not isinstance(entries, list):
            continue
        for entry in entries:
            name = str(entry).strip()
            if not name:
                continue
            qualified = f"{slug}{MODEL_ROW_SEPARATOR}{name}"
            models.append(qualified)
            if provider.get("is_current") and not current:
                current = qualified
    # The payload names the model in use at its top level. The first model of
    # the current provider is only a fallback: measured, it is the newest one
    # listed (claude-fable-5-2) while config.yaml ran claude-sonnet-5-5, so the
    # picker preselected a model the account may not be able to use.
    named = f"{payload.get('provider') or ''}{MODEL_ROW_SEPARATOR}{payload.get('model') or ''}"
    if named in models:
        current = named
    return models, current


SESSION_DENY_SOURCES = ("kanban", "tool", "oneshot", "subagent")


def _ready_or_fail(transport: Transport, deadline_seconds: float) -> str:
    """Wait for the gateway announcement; return "" when ready, else the error.

    A dropped connection ends the wait at once, with the real reason, rather
    than sitting out the whole deadline and reporting a timeout.
    """
    deadline = time.monotonic() + deadline_seconds
    while time.monotonic() < deadline:
        frame = transport.receive(0.5)
        if frame is None:
            if not transport.connected():
                return transport.failure_detail() or tr("Hermes closed the connection.")
            continue
        params = frame.get("params")
        if isinstance(params, dict) and params.get("type") == "gateway.ready":
            return ""
    return tr("Hermes did not respond in time.")


def _ask(transport: Transport, request_id: int, method: str, params: dict) -> tuple[Any, str]:
    """One request and its result, or ``(None, why)``; a dropped connection ends the wait."""
    transport.send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
    deadline = time.monotonic() + MODEL_QUERY_TIMEOUT
    while time.monotonic() < deadline:
        frame = transport.receive(0.5)
        if frame is None:
            if not transport.connected():
                return None, transport.failure_detail() or tr("Hermes closed the connection.")
            continue
        if frame.get("id") != request_id:
            continue
        error = frame.get("error")
        if isinstance(error, dict):
            return None, str(error.get("message") or tr("Hermes refused {method}.", method=method))
        return frame.get("result"), ""
    return None, tr("Hermes did not answer in time.")


def hermes_session_catalog(
    cwd: Optional[str] = None,
    *,
    remote_url: str = "",
    remote_token: str = "",
    remote_credential: str = "token",
    remote_username: str = "",
) -> tuple[list[dict], set[str], str]:
    """List Hermes conversations, and say which of them are live right now.

    Returns ``(sessions, live_keys, error)``. ``sessions`` rows carry ``id``,
    ``title``, ``preview``, ``message_count``, ``source`` and ``started_at``;
    ``live_keys`` holds the session keys that currently run inside the target
    gateway process, so the caller can mark them attachable.

    Two questions, two answers. ``session.list`` reads the profile database and
    shows every human conversation on every surface (CLI, TUI, messaging) --
    that is the "go back to any conversation" list. ``session.active_list``
    reports only sessions with an agent in the gateway process -- a session on
    that list can be attached to live, with its running turn.

    A row whose source is internal bookkeeping (kanban workers, tool runs) is
    dropped, the same deny-list Hermes' own resume picker uses.
    """
    if remote_url:
        transport: Transport = WebSocketTransport(
            remote_url, remote_token, remote_credential, remote_username
        )
    else:
        if not hermes_installed():
            return [], set(), tr("Hermes Agent was not found on this computer.")
        transport = local_transport(cwd or str(Path.home()))
    try:
        transport.start()  # type: ignore[attr-defined]
    except OSError as exc:
        return [], set(), str(exc)
    try:
        problem = _ready_or_fail(transport, MODEL_QUERY_TIMEOUT)
        if problem:
            return [], set(), problem

        result, problem = _ask(transport, 1, "session.list", {"limit": 200})
        if problem:
            return [], set(), problem
        if not isinstance(result, dict):
            return [], set(), tr("Hermes returned no session list.")
        sessions: list[dict] = []
        for row in result.get("sessions") or []:
            if not isinstance(row, dict):
                continue
            source = str(row.get("source") or "").strip().lower()
            if source in SESSION_DENY_SOURCES:
                continue
            try:
                sessions.append(
                    {
                        "id": str(row.get("id") or ""),
                        "title": str(row.get("title") or ""),
                        "preview": str(row.get("preview") or ""),
                        "message_count": int(row.get("message_count") or 0),
                        "source": source,
                        "started_at": float(row.get("started_at") or 0),
                    }
                )
            except (TypeError, ValueError):
                # One row with a field that does not parse must not lose
                # the whole list.
                continue

        # Attaching is a bonus on top of the list; a refusal to enumerate
        # live sessions must not lose the list itself.
        result, _problem = _ask(transport, 2, "session.active_list", {})
        rows = result.get("sessions") if isinstance(result, dict) else None
        live = {
            str(row["session_key"])
            for row in rows or []
            if isinstance(row, dict) and row.get("session_key")
        }
        return sessions, live, ""
    finally:
        transport.close()


def hermes_slash_commands(cwd: Optional[str] = None) -> list[tuple[str, str]]:
    """Hermes' own command list, from ``complete.slash``; [] when it cannot say.

    A list kept in BlindPilot drifts: measured against the Hermes of
    2026-11-09 it had five commands Hermes no longer has and lacked 78 it
    does, /model, /new and /resume among them.
    """
    if not hermes_installed():
        return []
    transport = local_transport(cwd or str(Path.home()))
    try:
        transport.start()  # type: ignore[attr-defined]
    except OSError:
        return []
    try:
        if _ready_or_fail(transport, MODEL_QUERY_TIMEOUT):
            return []
        return _slash_rows(_ask(transport, 1, "complete.slash", {"text": "/"})[0])
    finally:
        transport.close()


def _slash_rows(result: object) -> list[tuple[str, str]]:
    """``complete.slash`` items as picker rows; paths and other kinds are left out."""
    items = result.get("items") if isinstance(result, dict) else None
    commands = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or item.get("kind", "command") != "command":
            continue
        name = str(item.get("text") or "").strip().lstrip("/")
        if name:
            commands.append(
                (f"/{name}", str(item.get("meta") or tr("Run Hermes' /{name}", name=name)))
            )
    return commands


def hermes_model_options(
    cwd: Optional[str] = None,
    *,
    remote_url: str = "",
    remote_token: str = "",
    remote_credential: str = "token",
    remote_username: str = "",
) -> tuple[list[str], list[str], str, str, str]:
    """Ask Hermes which models and reasoning levels it can run.

    Returns the same five-part shape the other backends' catalogs use: models,
    effort levels, current model, current effort, error.

    Works for a Hermes on this machine and for one reached over the network.
    ``hermes serve`` carries the same JSON-RPC surface over its WebSocket as
    the local pipe does, so ``model.options`` answers either way. The only
    difference is that the local path may have to start a gateway first.
    """
    if remote_url:
        transport: Transport = WebSocketTransport(
            remote_url, remote_token, remote_credential, remote_username
        )
    else:
        if not hermes_installed():
            return [], [], "", "", tr("Hermes Agent was not found on this computer.")
        transport = local_transport(cwd or str(Path.home()))
    try:
        transport.start()  # type: ignore[attr-defined]
    except OSError as exc:
        return [], [], "", "", str(exc)

    try:
        problem = _ready_or_fail(transport, MODEL_QUERY_TIMEOUT)
        if problem:
            return [], [], "", "", problem

        result, problem = _ask(transport, 1, "model.options", {})
        if problem:
            return [], [], "", "", problem
        if not isinstance(result, dict):
            return [], [], "", "", tr("Hermes returned no model list.")
        models, current = _model_rows(result)
        if not models:
            return [], [], "", "", tr("Hermes reported no usable models.")
        # The catalog does not carry the reasoning levels, because they are
        # not per-provider: Hermes accepts the same fixed set for every
        # model and simply ignores one a model cannot use.
        return models, list(HERMES_EFFORTS), current, "", ""
    finally:
        transport.close()
