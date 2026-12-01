"""Build commit and date: shown when a release build filled them in, omitted otherwise.

The committed `build_info` module is empty, so a copy run from source or
built locally has nothing honest to claim. The release workflows rewrite
the module with `tools/write_build_info.py` after checkout and before
PyInstaller runs, for every packaged platform. About and the bug report
both read the same lines, so the two cannot disagree.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

import blindpilot_app as app
import build_info

ROOT = Path(__file__).resolve().parent.parent
COMMIT = "11aa6a92fe54a00669d1cafb2d545e56947a9ab3"
DATE = "2026-11-30T19:32:00Z"


@pytest.fixture()
def packaged(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(build_info, "BUILD_COMMIT", COMMIT)
    monkeypatch.setattr(build_info, "BUILD_DATE", DATE)


def _writer():
    spec = importlib.util.spec_from_file_location(
        "write_build_info", ROOT / "tools" / "write_build_info.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_an_unpackaged_build_has_no_lines_to_show():
    assert build_info.BUILD_COMMIT == ""
    assert build_info.BUILD_DATE == ""
    assert build_info.build_info_lines() == []


def test_about_omits_build_metadata_it_does_not_have():
    assert "Build commit" not in app.about_description()
    assert "Build date" not in app.about_description()


def test_bug_report_omits_build_metadata_it_does_not_have():
    facts = app.bug_report_facts(app.BACKEND_CLAUDE, app.APP_MODE_AGENT)
    assert "Build commit" not in facts
    assert "Build date" not in facts
    assert facts.splitlines()[0] == f"BlindPilot: {app.APP_VERSION}"


def test_lines_name_commit_then_date(packaged):
    assert build_info.build_info_lines() == [
        f"Build commit: {COMMIT}",
        f"Build date: {DATE}",
    ]


def test_about_shows_the_build_lines(packaged):
    text = app.about_description()
    assert f"Build commit: {COMMIT}" in text
    assert f"Build date: {DATE}" in text


def test_bug_report_shows_the_build_lines_under_the_version(packaged):
    lines = app.bug_report_facts(app.BACKEND_CLAUDE, app.APP_MODE_AGENT).splitlines()
    assert lines[:3] == [
        f"BlindPilot: {app.APP_VERSION}",
        f"Build commit: {COMMIT}",
        f"Build date: {DATE}",
    ]


def test_a_part_filled_build_shows_only_what_it_has(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(build_info, "BUILD_COMMIT", COMMIT)
    assert build_info.build_info_lines() == [f"Build commit: {COMMIT}"]


def test_the_writer_round_trips_through_a_real_module(tmp_path: Path):
    writer = _writer()
    path = writer.write_build_info(tmp_path, COMMIT, DATE)
    spec = importlib.util.spec_from_file_location("written_build_info", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.build_info_lines() == [
        f"Build commit: {COMMIT}",
        f"Build date: {DATE}",
    ]


def test_the_writer_reproduces_the_committed_module_when_empty():
    """An empty render is the committed file, so a workflow run that writes
    nothing has not drifted the module's shape from the one in the tree."""
    writer = _writer()
    assert writer.render_build_info("", "") == (ROOT / "build_info.py").read_text(encoding="utf-8")


def test_the_writer_refuses_a_value_that_would_break_the_module():
    writer = _writer()
    with pytest.raises(ValueError):
        writer.render_build_info('bad " commit', DATE)


@pytest.mark.parametrize("workflow", ["release.yml", "windows-release.yml", "macos-release.yml"])
def test_every_packaging_workflow_records_the_metadata_before_packaging(workflow: str):
    text = (ROOT / ".github" / "workflows" / workflow).read_text(encoding="utf-8")
    assert "tools/write_build_info.py" in text, f"{workflow} never records build metadata"
    assert text.index("tools/write_build_info.py") < text.index("-m PyInstaller"), (
        f"{workflow} records build metadata only after PyInstaller has run"
    )
