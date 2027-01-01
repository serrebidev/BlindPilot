"""Build metadata: which commit a packaged copy was built from, and when.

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

BUILD_COMMIT = ""
BUILD_DATE = ""


def build_info_lines() -> list[str]:
    """The build metadata as lines for About and for a bug report.

    Empty when this copy was not built by a release workflow, so local and
    unpackaged builds say nothing rather than something invented.
    """
    lines = []
    if BUILD_COMMIT:
        lines.append(tr("Build commit: {commit}", commit=BUILD_COMMIT))
    if BUILD_DATE:
        lines.append(tr("Build date: {date}", date=BUILD_DATE))
    return lines
