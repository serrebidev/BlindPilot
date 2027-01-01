"""Write the release build's commit and date into ``build_info.py``.

Run by the release workflows after checkout and before PyInstaller, and by
nothing else: a plain checkout keeps the committed empty module, so a local
or unpackaged build never claims a commit it may not match.

    python tools/write_build_info.py [--commit SHA] [--date ISO8601]

The commit defaults to ``git rev-parse HEAD`` in the checkout (the workflow
may check out a tag or a named ref, so ``GITHUB_SHA`` is not always the
commit being packaged). The date defaults to now, in UTC.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

TEMPLATE = '''"""Build metadata: which commit a packaged copy was built from, and when.

The copy committed here is deliberately empty. A build made from a plain
checkout -- running from source, or a local PyInstaller run -- has no honest
commit or date to claim: the checkout may be dirty, and the machine's clock
is not a release record. The release workflows rewrite this module with
``tools/write_build_info.py`` after checkout and before PyInstaller runs, so
only a packaged build carries values, and PyInstaller collects this module
into it because ``blindpilot_app`` imports it.

Read through :func:`build_info_lines`, never the constants directly, so an
unpackaged build omits the lines entirely instead of showing blanks.
"""

from localization import tr

BUILD_COMMIT = "{commit}"
BUILD_DATE = "{date}"


def build_info_lines() -> list[str]:
    """The build metadata as lines for About and for a bug report.

    Empty when this copy was not built by a release workflow, so local and
    unpackaged builds say nothing rather than something invented.
    """
    lines = []
    if BUILD_COMMIT:
        lines.append(tr("Build commit: {{commit}}", commit=BUILD_COMMIT))
    if BUILD_DATE:
        lines.append(tr("Build date: {{date}}", date=BUILD_DATE))
    return lines
'''


def render_build_info(commit: str, date: str) -> str:
    """The whole ``build_info.py`` for one build, in the committed shape."""
    for value in (commit, date):
        if any(char in value for char in ('"', "\\", "\n", "\r")):
            raise ValueError(f"build metadata is not a plain value: {value!r}")
    return TEMPLATE.format(commit=commit, date=date)


def write_build_info(root: Path, commit: str, date: str) -> Path:
    path = root / "build_info.py"
    path.write_text(render_build_info(commit, date), encoding="utf-8")
    return path


def _checkout_commit() -> str:
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", default="", help="commit the build is made from")
    parser.add_argument("--date", default="", help="build date, ISO 8601")
    args = parser.parse_args(argv)
    commit = args.commit or _checkout_commit()
    date = args.date or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    path = write_build_info(ROOT, commit, date)
    print(f"Wrote {path}: commit {commit}, date {date}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
