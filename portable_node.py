"""The portable Node.js and npm BlindPilot installs for itself.

BlindPilot installs its npm-backed backends without asking for elevation, so it
needs a Node and an npm it owns: a per-user npm prefix under the data folder,
and a Node LTS unpacked into ``runtimes/node`` from nodejs.org, checksum
verified. This module is that machinery — the discovery, the download, the
archive extraction, npm's environment and the npm install/update command lines,
and the logged process runner those commands go through.

Split out of ``blindpilot_app.py`` (issue #34) so the window calls the installer
instead of defining it. The window reaches these as
``portable_node.install_portable_node`` and the like, so it keeps no re-export:
the names are gone from blindpilot_app rather than aliased. The URLs, the flags,
the messages and the folders are unchanged by the move.

``APP_VERSION`` is the one thing read from the window module, and it is read
through ``agent_backends._app_version`` rather than imported, because the window
module imports this one. That is the same route Codex's clientInfo takes.

Copyright (c) 2026 doubletaponair and BlindPilot contributors.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import tarfile
import tempfile
import threading
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable, List, Optional

import install_path
from agent_backends import (
    BACKENDS,
    _app_version,
    blindpilot_data_dir,
    normalize_backend,
    subprocess_env,
)
from certificates import open_url
from localization import tr
from process_utils import end_process_group, no_window_kwargs

# An install that has produced no EOF after this long is not going to: a
# detached child inherited the pipe. Ten minutes is generous for npm.
_INSTALLER_READ_TIMEOUT_SECONDS = 600.0


def _backend_installs_with_npm(backend: str) -> bool:
    """Whether this backend is one BlindPilot can install for the user.

    Not every backend ships on npm: Hermes installs itself from its own
    installer, so telling the user that npm is required would send them after
    the wrong thing entirely.
    """
    return bool(BACKENDS[normalize_backend(backend)].npm_package)


NODE_RELEASE_INDEX_URL = "https://nodejs.org/dist/index.json"
NODE_RELEASE_BASE_URL = "https://nodejs.org/dist"
_NODE_MINIMUM_MAJOR = 18


def _managed_npm_prefix() -> Path:
    """A writable per-user prefix owned by BlindPilot, never a system folder."""
    return blindpilot_data_dir() / "npm"


def _managed_npm_bin_dir() -> Path:
    prefix = _managed_npm_prefix()
    return prefix if platform.system() == "Windows" else prefix / "bin"


def _node_runtime_root() -> Path:
    return blindpilot_data_dir() / "runtimes" / "node"


def _node_archive_spec(
    version: str, system: Optional[str] = None, machine: Optional[str] = None
) -> Optional[tuple[str, str]]:
    """Return the official Node archive name and its extracted folder."""
    system = system or platform.system()
    machine = (machine or platform.machine()).casefold()
    os_name = {"Windows": "win", "Darwin": "darwin", "Linux": "linux"}.get(system)
    arch = {
        "amd64": "x64",
        "x86_64": "x64",
        "arm64": "arm64",
        "aarch64": "arm64",
    }.get(machine)
    if not os_name or not arch:
        return None
    stem = f"node-{version}-{os_name}-{arch}"
    extension = ".zip" if system == "Windows" else ".tar.gz"
    return stem + extension, stem


def _managed_node_dir() -> Optional[Path]:
    """Newest complete portable Node runtime previously installed by BlindPilot."""
    spec = _node_archive_spec("v0.0.0")
    if spec is None:
        return None
    marker = "-".join(spec[1].split("-")[-2:])
    executable = "node.exe" if platform.system() == "Windows" else "bin/node"
    npm = "npm.cmd" if platform.system() == "Windows" else "bin/npm"
    candidates: list[tuple[tuple[int, ...], Path]] = []
    try:
        folders = _node_runtime_root().glob(f"node-v*-{marker}")
        for folder in folders:
            match = re.match(r"node-v(\d+(?:\.\d+)+)-", folder.name)
            if match and (folder / executable).is_file() and (folder / npm).is_file():
                candidates.append((tuple(int(part) for part in match.group(1).split(".")), folder))
    except OSError:
        return None
    return max(candidates, default=((), None), key=lambda item: item[0])[1]


def _managed_npm() -> Optional[str]:
    runtime = _managed_node_dir()
    if runtime is None:
        return None
    relative = "npm.cmd" if platform.system() == "Windows" else "bin/npm"
    return str(runtime / relative)


def activate_managed_cli_paths() -> None:
    """Make BlindPilot-managed Node and backend launchers usable this run."""
    runtime = _managed_node_dir()
    if runtime is not None:
        install_path._add_to_process_path(
            runtime if platform.system() == "Windows" else runtime / "bin"
        )
    managed_bin = _managed_npm_bin_dir()
    if managed_bin.is_dir():
        install_path._add_to_process_path(managed_bin)


def _find_npm() -> Optional[str]:
    return shutil.which("npm") or _managed_npm()


def _automatic_npm_install_available() -> bool:
    return _find_npm() is not None or _node_archive_spec("v0.0.0") is not None


def _fetch_url_bytes(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": f"BlindPilot/{_app_version()}"})
    with open_url(request, timeout=30) as response:
        return response.read()


def _safe_extract_node_archive(archive_path: Path, destination: Path) -> None:
    """Extract one verified Node archive without permitting path traversal."""
    destination.mkdir(parents=True, exist_ok=True)
    root = destination.resolve()
    if archive_path.suffix.casefold() == ".zip":
        with zipfile.ZipFile(archive_path) as archive:
            for member in archive.infolist():
                target = (destination / member.filename).resolve()
                if os.path.commonpath((str(root), str(target))) != str(root):
                    raise OSError(tr("The Node.js archive contains an unsafe path."))
            archive.extractall(destination)
        return
    with tarfile.open(archive_path, mode="r:gz") as archive:
        archive.extractall(destination, filter="data")


def install_portable_node(log: Callable[[str], None]) -> Optional[str]:
    """Install the latest Node LTS and npm for this user, with no elevation."""
    existing = _managed_npm()
    if existing:
        node_bin = Path(existing).parent
        try:
            changed = install_path.ensure_on_path(node_bin)
            if changed:
                log(tr("Added {node_bin} to {changed}.", node_bin=node_bin, changed=changed))
        except OSError as exc:
            log(tr("Node.js is installed, but adding it to PATH failed: {exc}", exc=exc))
        return existing
    if _node_archive_spec("v0.0.0") is None:
        log(
            tr(
                "Automatic Node.js installation is not available for {system} {machine}.",
                system=platform.system(),
                machine=platform.machine(),
            )
        )
        return None

    log(tr("Node.js and npm were not found. Installing the latest Node.js LTS for this user."))
    try:
        releases = json.loads(_fetch_url_bytes(NODE_RELEASE_INDEX_URL).decode("utf-8"))
        release = next(
            item
            for item in releases
            if isinstance(item, dict)
            and item.get("lts")
            and isinstance(item.get("version"), str)
            and int(item["version"].lstrip("v").split(".", 1)[0]) >= _NODE_MINIMUM_MAJOR
        )
        version = release["version"]
        archive_name, extracted_name = _node_archive_spec(version) or ("", "")
        if not archive_name:
            raise OSError(tr("No official Node.js archive is available for this computer."))
        release_url = f"{NODE_RELEASE_BASE_URL}/{version}"
        checksums = _fetch_url_bytes(f"{release_url}/SHASUMS256.txt").decode("utf-8")
        checksum = next(
            line.split()[0] for line in checksums.splitlines() if line.split()[1:] == [archive_name]
        )
    except (OSError, ValueError, StopIteration, urllib.error.URLError) as exc:
        log(tr("Could not discover the current Node.js LTS release: {exc}", exc=exc))
        return None

    runtime_root = _node_runtime_root()
    destination = runtime_root / extracted_name
    if destination.is_dir():
        npm = destination / ("npm.cmd" if platform.system() == "Windows" else "bin/npm")
        return str(npm) if npm.is_file() else None

    try:
        runtime_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="install-", dir=runtime_root) as temporary:
            temporary_path = Path(temporary)
            archive_path = temporary_path / archive_name
            log(tr("Downloading Node.js {version} from nodejs.org...", version=version))
            request = urllib.request.Request(
                f"{release_url}/{archive_name}",
                headers={"User-Agent": f"BlindPilot/{_app_version()}"},
            )
            digest = hashlib.sha256()
            with (
                open_url(request, timeout=60) as response,
                open(archive_path, "wb") as output,
            ):
                while chunk := response.read(1024 * 1024):
                    output.write(chunk)
                    digest.update(chunk)
            if digest.hexdigest().casefold() != checksum.casefold():
                raise OSError(tr("The downloaded Node.js archive failed SHA-256 verification."))
            extract_root = temporary_path / "extracted"
            _safe_extract_node_archive(archive_path, extract_root)
            extracted = extract_root / extracted_name
            if not extracted.is_dir():
                raise OSError(tr("The Node.js archive did not contain its expected folder."))
            try:
                os.replace(extracted, destination)
            except FileExistsError:
                pass  # Another install thread completed the same release first.
    except (OSError, tarfile.TarError, zipfile.BadZipFile, urllib.error.URLError) as exc:
        log(tr("Node.js installation failed: {exc}", exc=exc))
        return None

    npm_path = destination / ("npm.cmd" if platform.system() == "Windows" else "bin/npm")
    node_bin = destination if platform.system() == "Windows" else destination / "bin"
    if not npm_path.is_file():
        log(tr("Node.js was extracted, but npm was missing from the installed runtime."))
        return None
    try:
        changed = install_path.ensure_on_path(node_bin)
        if changed:
            log(tr("Added {node_bin} to {changed}.", node_bin=node_bin, changed=changed))
    except OSError as exc:
        log(tr("Node.js was installed, but adding it to PATH failed: {exc}", exc=exc))
    log(tr("Installed Node.js and npm: {npm_path}", npm_path=npm_path))
    return str(npm_path)


def _npm_environment(npm: str) -> dict[str, str]:
    """npm's own directory first, then everything a terminal would have.

    npm is itself a shim that has to find `node`, so it fails from the macOS
    Dock for exactly the reason the provider CLIs do.
    """
    env = subprocess_env(npm)
    env.update(
        {
            "CI": "1",
            "npm_config_yes": "true",
            "npm_config_progress": "false",
            "npm_config_fund": "false",
            "npm_config_audit": "false",
        }
    )
    return env


def _npm_install_argv(
    backend: str, latest: bool = False, prefix: Optional[Path] = None
) -> Optional[List[str]]:
    """The npm command that installs a backend, or None if npm is unavailable.

    `latest` pins the package's latest tag, which is what an update wants.
    """
    package = BACKENDS[normalize_backend(backend)].npm_package
    npm = _find_npm()
    if not package or not npm:
        return None
    return [
        npm,
        "install",
        "--global",
        "--prefix",
        str(prefix or _managed_npm_prefix()),
        f"{package}@latest" if latest else package,
    ]


def _npm_update_argv(backend: str, prefix: Optional[Path] = None) -> Optional[List[str]]:
    return _npm_install_argv(backend, latest=True, prefix=prefix)


def _own_npm_prefix(backend: str, binary: str) -> Optional[Path]:
    """The person's own npm folder this launcher is in, when it can be written.

    Updating there keeps one copy. Anywhere else the update goes to the managed
    prefix, which BlindPilot runs first.
    """
    package = BACKENDS[normalize_backend(backend)].npm_package
    folder = Path(binary).parent
    windows = platform.system() == "Windows"
    prefix = folder if windows else folder.parent
    modules = prefix / "node_modules" if windows else prefix / "lib" / "node_modules"
    if prefix == _managed_npm_prefix() or not os.path.isdir(modules / package):
        return None
    return prefix if os.access(modules, os.W_OK) and os.access(folder, os.W_OK) else None


def _npm_uninstall_argv(package: str) -> Optional[List[str]]:
    """The npm command that removes one package from the managed prefix."""
    npm = _find_npm()
    if not npm:
        return None
    return [
        npm,
        "uninstall",
        "--global",
        "--prefix",
        str(_managed_npm_prefix()),
        package,
    ]


AGENT_BROWSER_PACKAGE = "agent-browser"


def find_agent_browser() -> Optional[str]:
    """agent-browser on PATH, or the copy in BlindPilot's managed npm prefix.

    muse-cli reads a Chrome sign-in on Windows and Linux through
    agent-browser, and a GUI process inherits a PATH that often lacks both
    places it can live, so the managed prefix is checked directly -- the
    same allowance find_uv makes for uv's per-user bin folder.
    """
    found = shutil.which(AGENT_BROWSER_PACKAGE)
    if found:
        return found
    name = "agent-browser.cmd" if platform.system() == "Windows" else "agent-browser"
    candidate = _managed_npm_bin_dir() / name
    return str(candidate) if candidate.is_file() else None


def agent_browser_install_argv() -> Optional[List[str]]:
    """The npm command that installs agent-browser into the managed prefix.

    None when npm is unavailable; the caller answers that by installing the
    portable Node first, the way the npm backends' installer does.
    """
    npm = _find_npm()
    if not npm:
        return None
    return [
        npm,
        "install",
        "--global",
        "--prefix",
        str(_managed_npm_prefix()),
        AGENT_BROWSER_PACKAGE,
    ]


def _managed_opencode_v1_present() -> bool:
    """Whether the managed prefix still holds the old opencode-ai package."""
    prefix = _managed_npm_prefix()
    return (prefix / "lib" / "node_modules" / "opencode-ai").is_dir() or (
        prefix / "node_modules" / "opencode-ai"
    ).is_dir()


def _remove_managed_opencode_v1(log: Callable[[str], None]) -> bool:
    """Remove managed opencode-ai so @opencode/cli can own the bin directory.

    Both packages install a command called ``opencode``, so leaving the old
    package in the managed prefix would keep two packages owning one launcher.
    Only the managed prefix is touched. Returns True when no managed
    opencode-ai package remains afterwards.
    """
    if not _managed_opencode_v1_present():
        return True
    argv = _npm_uninstall_argv("opencode-ai")
    if argv is None:
        log(tr("npm could not be found, so the old managed opencode-ai package cannot be removed."))
        return False
    log(tr("Removing the old managed opencode-ai package so opencode 2 can take its place..."))
    rc = _run_logged_process(argv, log, env=_npm_environment(argv[0]))
    if rc is None:
        return False
    if _managed_opencode_v1_present():
        log(tr("The old managed opencode-ai package is still there after the removal attempt."))
        return False
    return True


def _managed_backend_binary(backend: str) -> Optional[str]:
    executable = BACKENDS[normalize_backend(backend)].executable
    suffixes = (".exe", ".cmd", ".ps1", "") if platform.system() == "Windows" else ("",)
    return next(
        (
            str(candidate)
            for suffix in suffixes
            if (candidate := _managed_npm_bin_dir() / f"{executable}{suffix}").is_file()
        ),
        None,
    )


def _run_logged_process(
    argv: List[str], log: Callable[[str], None], env: Optional[dict[str, str]] = None
) -> Optional[int]:
    try:
        proc = subprocess.Popen(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env if env is not None else subprocess_env(argv[0]),
            **no_window_kwargs(),
        )
    except OSError as exc:
        log(tr("The installer could not be started: {exc}", exc=exc))
        return None
    assert proc.stdout is not None
    output = proc.stdout

    def pump() -> None:
        for raw in output:
            text = raw.rstrip()
            if text:
                log(text)

    # Streamed on a reader thread so the wait can be bounded: an installer that
    # spawns a detached child passes it our stdout pipe, EOF then never arrives,
    # and reading to the end would hang the wizard forever. Every other runner
    # in this codebase already has a timeout; this one did not.
    reader = threading.Thread(target=pump, daemon=True)
    reader.start()
    reader.join(_INSTALLER_READ_TIMEOUT_SECONDS)
    if reader.is_alive():
        end_process_group(proc)
        log(tr("Stopped an installer that never finished."))
        return None
    return proc.wait()
