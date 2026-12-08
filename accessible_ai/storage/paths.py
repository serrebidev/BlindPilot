from __future__ import annotations

import os
import sys
from pathlib import Path


APP_NAME = "BlindPilot"


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def bundle_dir() -> Path | None:
    """The folder or bundle that an update replaces, or None when run from source."""
    if not is_frozen():
        return None
    executable = Path(sys.executable).resolve()
    if sys.platform == "darwin":
        for parent in executable.parents:
            if parent.suffix == ".app":
                return parent
    return executable.parent


def system_config_dir() -> Path:
    """The platform's usual per-user settings folder for this application.

    ``BLINDPILOT_HOME`` overrides the location. The subprocess tests use it to
    point the whole process at a temporary data folder; nothing else should set
    it in normal use.
    """
    override = os.environ.get("BLINDPILOT_HOME")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = os.environ.get("APPDATA")
        # APPDATA is always set in a normal session; the home folder is only a
        # fallback for a stripped environment such as a service account.
        return Path(base) / APP_NAME if base else Path.home() / f".{APP_NAME.lower()}"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME
    # Beside config.json (agent_backends.blindpilot_config_dir), as the README
    # says. This was $XDG_CONFIG_HOME/BlindPilot, a second folder that differs
    # only in case; agent_backends.migrate_linux_chat_dir moves it once.
    return Path.home() / ".config" / APP_NAME.lower()


def app_data_dir() -> Path:
    """BlindPilot's existing per-user settings folder."""
    path = system_config_dir()
    path.mkdir(parents=True, exist_ok=True)
    return path


def database_path() -> Path:
    return app_data_dir() / "chat.sqlite3"
