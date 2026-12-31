"""What differs in a copy of BlindPilot that the Microsoft Store or a system package installed."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

STORE_UPDATES_URL = "ms-windows-store://downloadsandupdates"
# The package manifest's execution alias. Windows lets other programs start a Store app only
# through one, not by the path of its executable.
ALIAS = "BlindPilotStore.exe"


def store_app_id() -> str:
    """This copy's Windows app id when the Microsoft Store installed it, else "".

    The Store installs apps as MSIX packages. Such a copy cannot replace its own files, and
    Windows ignores the file associations it writes: the Store updates it, and its package
    manifest lists what it opens.
    """
    if sys.platform != "win32":
        return ""
    import ctypes

    length = ctypes.c_uint32(256)
    name = ctypes.create_unicode_buffer(length.value)
    failed = ctypes.windll.kernel32.GetCurrentApplicationUserModelId(ctypes.byref(length), name)
    return "" if failed else name.value


def updated_by_system() -> bool:
    """Whether the system's own updates replace this copy, so BlindPilot must not.

    The SerrebiOS DNF package puts .release-tag beside the program; the downloads from the
    release page have no such file.
    """
    return (
        sys.platform.startswith("linux")
        and bool(getattr(sys, "frozen", False))
        and Path(sys.executable).resolve().with_name(".release-tag").is_file()
    )


def alias_path() -> str:
    """The path other programs can start this Store copy by."""
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return str(Path(local) / "Microsoft" / "WindowsApps" / ALIAS)


def share_data_folder(folder: Path) -> None:
    """Create ``folder``, under AppData, so that programs this app starts can see it too.

    Windows hides an AppData folder that a Store copy creates from every other program. One that
    an outside program created stays shared, with everything put in it, so ``cmd`` makes it.
    """
    if store_app_id() and not os.path.isdir(folder):
        subprocess.run(
            f'cmd /d /c mkdir "{folder}"', creationflags=subprocess.CREATE_NO_WINDOW, check=False
        )
