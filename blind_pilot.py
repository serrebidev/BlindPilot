"""Stable BlindPilot application entry point.

Based on the original Claude Code Reader application by doubletaponair
(https://github.com/doubletaponair/claude-code-reader) and distributed under
the MIT License. A compatibility module keeps older imports and integrations
working after the implementation was renamed for BlindPilot.
"""

import os
import sys


def _system_library_path() -> None:
    """Give programs BlindPilot starts the system's libraries, not the bundle's.

    PyInstaller points LD_LIBRARY_PATH at the bundle so the frozen app loads
    its own libraries, and every child inherits that: the system curl then
    loaded the bundled libcurl, died on a missing symbol, and `curl | bash`
    installers "finished" having installed nothing. The dynamic loader read
    the variable when this process started, so changing it now affects only
    children. PyInstaller keeps the original in LD_LIBRARY_PATH_ORIG.
    """
    if not getattr(sys, "frozen", False) or not sys.platform.startswith("linux"):
        return
    original = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
    if original:
        os.environ["LD_LIBRARY_PATH"] = original
    else:
        os.environ.pop("LD_LIBRARY_PATH", None)


def _main() -> int:
    _system_library_path()
    if "--print-plan-token" in sys.argv:
        from accessible_ai.plan_token import main as plan_token_main

        return plan_token_main(sys.argv[1:])

    from blindpilot_app import main

    return main()


if __name__ == "__main__":
    sys.exit(_main())
