"""Where a new worktree's branch starts: origin's main branch, fetched first, or here."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import time

import pytest

import blindpilot_app as app

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def _git(cwd, *args):
    done = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(cwd), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


def _commit(root, name):
    (root / name).write_text(name, encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", name)
    return _git(root, "rev-parse", "HEAD")


@pytest.fixture
def places(tmp_path, monkeypatch):
    """An origin that moved on after it was cloned, and the clone, on its own branch."""
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    origin, clone = tmp_path / "origin", tmp_path / "proj"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "trunk")
    _commit(origin, "one")
    _git(tmp_path, "clone", "-q", str(origin), str(clone))
    _git(clone, "checkout", "-q", "-b", "work")
    yield origin, clone
    # Git writes its objects read-only, which Windows will not delete.
    for folder, _dirs, names in os.walk(tmp_path):
        for name in names:
            os.chmod(os.path.join(folder, name), stat.S_IWRITE | stat.S_IREAD)


def test_a_new_branch_starts_from_what_origin_has_now(places):
    origin, clone = places
    newest = _commit(origin, "two")
    base, note = app.worktree_start(str(clone), "fix", True)
    assert note == "fix starts from origin/trunk, just updated."
    path, why = app.create_worktree(str(clone), "fix", base)
    assert why == "" and _git(path, "rev-parse", "HEAD") == newest
    # Pushing it must never go to trunk.
    assert _git(path, "for-each-ref", "--format=%(upstream)", "refs/heads/fix") == ""


def test_the_branch_checked_out_now_can_be_chosen(places):
    origin, clone = places
    here = _commit(clone, "mine")
    base, note = app.worktree_start(str(clone), "fix", False)
    assert (base, note) == ("", "fix starts from work.")
    path, _why = app.create_worktree(str(clone), "fix", base)
    assert _git(path, "rev-parse", "HEAD") == here


def test_a_failed_fetch_or_no_origin_falls_back_and_says_why(places):
    _origin, clone = places
    _git(clone, "remote", "set-url", "origin", str(clone.parent / "gone"))
    assert app.worktree_start(str(clone), "fix", True) == (
        "",
        "fix starts from work, because origin/trunk could not be updated.",
    )
    _git(clone, "remote", "remove", "origin")
    assert app.worktree_start(str(clone), "fix", True) == (
        "",
        "fix starts from work, because origin has no main branch here.",
    )


def test_a_branch_that_exists_has_no_start(places):
    _origin, clone = places
    assert app.local_branches(str(clone)) == {"trunk", "work"}
    assert app.worktree_start(str(clone), "trunk", True) == ("", "")


def test_the_dialog_offers_a_start_only_for_a_new_branch(places, wx_app, monkeypatch):
    _origin, clone = places
    wx = app.wx
    monkeypatch.setattr(app, "_recent_folders", list)
    frame = wx.Frame(None)
    dlg = app.NewSessionDialog(frame, default_dir=str(clone))
    try:
        dlg.folder_box.SetValue(str(clone))
        assert not dlg.start_choice.IsEnabled()
        dlg.worktree_box.SetValue(True)
        dlg._read_branches(wx.FocusEvent(wx.wxEVT_SET_FOCUS))
        deadline = time.monotonic() + 10
        while not dlg._branches and time.monotonic() < deadline:
            wx_app.ProcessPendingEvents()
            time.sleep(0.01)
        dlg.branch_box.SetValue("trunk")
        dlg._offer_start()
        assert not dlg.start_choice.IsEnabled()
        dlg.branch_box.SetValue("fix")
        dlg._offer_start()
        assert dlg.start_choice.IsEnabled()
        dlg._accept_folder(str(clone), True)
        assert dlg.worktree == (str(clone), "fix") and dlg.worktree_updated
        dlg.start_choice.SetSelection(1)
        dlg._accept_folder(str(clone), True)
        assert not dlg.worktree_updated
    finally:
        dlg.Destroy()
        frame.Destroy()
