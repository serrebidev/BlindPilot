"""The new dialogs, built for real: New Session's recent folders and worktree,
and Send Response to Another Session.

Built rather than stubbed because the installed build raises wx asserts the
test environment otherwise hides, and a dialog that asserts never opens.
"""

from __future__ import annotations

import threading
import time

import pytest

wx = pytest.importorskip("wx")

import blindpilot_app  # noqa: E402
from blindpilot_app import NewSessionDialog, SendToTabDialog  # noqa: E402


def _until(done, seconds=10):
    """Deliver what the folder checks post back from their workers."""
    deadline = time.monotonic() + seconds
    while not done() and time.monotonic() < deadline:
        wx.GetApp().ProcessPendingEvents()
        time.sleep(0.01)
    assert done()


@pytest.fixture
def frame():
    owns_app = wx.GetApp() is None
    app = wx.GetApp() or wx.App(False)
    previous = app.GetAssertMode()
    app.SetAssertMode(wx.APP_ASSERT_EXCEPTION)
    top = wx.Frame(None)
    yield top
    top.Destroy()
    app.SetAssertMode(previous)
    if owns_app:
        app.Destroy()


@pytest.fixture
def refusals(monkeypatch):
    collected: list[str] = []
    monkeypatch.setattr(
        NewSessionDialog, "_reject", lambda _self, message: collected.append(message)
    )
    return collected


def _ok(dlg):
    dlg._on_ok(wx.CommandEvent(wx.wxEVT_BUTTON, wx.ID_OK))
    _until(lambda: dlg._folder_check is None)
    return bool(dlg.path)


def test_the_newest_recent_folder_is_filled_in(frame, tmp_path, monkeypatch):
    older, newer = tmp_path / "older", tmp_path / "newer"
    older.mkdir()
    newer.mkdir()
    monkeypatch.setattr(
        blindpilot_app, "_recent_folders", lambda: [str(newer), str(tmp_path / "gone"), str(older)]
    )

    dlg = NewSessionDialog(frame, default_dir=str(tmp_path))
    try:
        assert dlg.folder_box.GetValue() == str(newer)
        # A folder that no longer exists is not offered.
        _until(lambda: dlg.folder_box.GetCount() == 2)
        assert dlg.folder_box.GetValue() == str(newer)
        assert dlg.folder_box.GetStrings() == [str(newer), str(older)]
    finally:
        dlg.Destroy()


def test_a_worktree_needs_a_branch_name(frame, tmp_path, monkeypatch, refusals):
    monkeypatch.setattr(blindpilot_app, "_recent_folders", list)
    dlg = NewSessionDialog(frame, default_dir=str(tmp_path))
    try:
        dlg.folder_box.SetValue(str(tmp_path))
        dlg.worktree_box.SetValue(True)

        assert not _ok(dlg)
        assert refusals == ["Type a branch name for the worktree."]
    finally:
        dlg.Destroy()


def test_a_worktree_is_left_for_the_caller_to_make(frame, tmp_path, monkeypatch, refusals):
    monkeypatch.setattr(blindpilot_app, "_recent_folders", list)
    made: list[tuple[str, str]] = []

    def fake_worktree(folder, branch, base=""):
        made.append((folder, branch))
        return str(tmp_path / "proj-fix"), ""

    monkeypatch.setattr(blindpilot_app, "create_worktree", fake_worktree)
    dlg = NewSessionDialog(frame, default_dir=str(tmp_path))
    try:
        dlg.folder_box.SetValue(str(tmp_path))
        dlg.worktree_box.SetValue(True)
        dlg.branch_box.SetValue("fix")

        assert _ok(dlg)
        # The dialog closes without waiting for git; the caller does that work.
        assert made == []
        assert dlg.worktree == (str(tmp_path), "fix")
        assert dlg.path == str(tmp_path)
        assert refusals == []
    finally:
        dlg.Destroy()


def test_a_finished_worktree_opens_the_session_and_says_so(monkeypatch):
    added: list = []
    spoken: list[str] = []
    status: list[str] = []
    set_up: list = []
    stub = type("FrameStub", (), {})()
    stub._add_session = lambda cwd, session_title="": added.append((cwd, session_title))
    stub._set_status_text = status.append
    monkeypatch.setattr(blindpilot_app, "announce", lambda text, *a, **k: spoken.append(text))
    monkeypatch.setattr(blindpilot_app, "_remember_folder", lambda path: None)

    stub._set_up_new_session = lambda panel, model: set_up.append((panel, model))
    blindpilot_app.MainFrame._worktree_ready(stub, "C:/proj-fix", "", "fix", "Fix it")

    assert added == [("C:/proj-fix", "Fix it")]
    assert spoken == ["New session: Fix it"]
    # Reachable again with the review cursor, the same as any other announcement.
    assert status == spoken


def test_a_worktree_that_failed_says_why_and_opens_nothing(monkeypatch):
    added: list = []
    spoken: list[str] = []
    status: list[str] = []
    stub = type("FrameStub", (), {})()
    stub._add_session = lambda cwd, session_title="": added.append(cwd)
    stub._set_status_text = status.append
    monkeypatch.setattr(blindpilot_app, "announce", lambda text, *a, **k: spoken.append(text))

    blindpilot_app.MainFrame._worktree_ready(
        stub, "", "git could not make the worktree: boom", "fix", ""
    )

    assert added == []
    assert spoken == ["git could not make the worktree: boom"]
    assert status == spoken


def test_creating_a_worktree_speaks_first_and_off_the_window_thread(frame, monkeypatch):
    """The stall this fixed was git running where the window could not paint."""
    import threading

    events: list = []
    workers: list = []
    finished = threading.Event()

    def fake_worktree(folder, branch, base=""):
        events.append("checkout")
        workers.append(threading.current_thread())
        finished.set()
        return "C:/proj-fix", ""

    monkeypatch.setattr(blindpilot_app, "create_worktree", fake_worktree)
    monkeypatch.setattr(blindpilot_app, "announce", lambda text, *a, **k: events.append(text))

    stub = type("FrameStub", (), {})()
    stub._worktree_ready = lambda *a: None
    blindpilot_app.MainFrame._open_worktree_session(stub, "C:/proj", "fix", "Fix it")

    assert finished.wait(timeout=5)
    workers[0].join(timeout=5)
    assert not workers[0].is_alive()

    # The sentence is spoken before the thread starts, so it always comes first.
    assert events[0] == "Creating a worktree for fix."
    assert events[1:] == ["checkout"]
    assert workers[0] is not threading.current_thread()


def test_the_send_dialog_offers_the_other_sessions_and_an_editable_message(frame):
    dlg = SendToTabDialog(frame, ["Codex (api)", "Claude Code (web)"], "Claude replied:\n\nHi")
    try:
        assert dlg.target.GetStrings() == ["Codex (api)", "Claude Code (web)"]
        assert dlg.target.GetSelection() == 0
        assert dlg.message.GetValue() == "Claude replied:\n\nHi"
        assert not dlg.relay.IsChecked()
        assert dlg.turns.GetValue() == 6
        assert dlg.third.GetStrings() == ["None", "Codex (api)", "Claude Code (web)"]
    finally:
        dlg.Destroy()


def test_a_kind_of_conversation_fills_in_the_roles_and_turns_the_relay_on(frame):
    dlg = SendToTabDialog(frame, ["Codex (api)"], "Hi")
    try:
        dlg.kind.SetSelection(1)  # Builder and reviewer
        dlg._on_kind()
        assert dlg.first_role.GetValue().startswith("Build what the person asked for")
        assert "DONE" in dlg.second_role.GetValue()
        assert dlg.relay.IsChecked()
    finally:
        dlg.Destroy()


def test_a_model_picked_for_a_worktree_session_is_used(monkeypatch):
    set_up: list = []
    panel = object()
    stub = type("FrameStub", (), {})()
    stub._add_session = lambda cwd, session_title="": panel
    stub._set_status_text = lambda text: None
    monkeypatch.setattr(blindpilot_app, "announce", lambda *a, **k: None)
    monkeypatch.setattr(blindpilot_app, "_remember_folder", lambda path: None)

    stub._set_up_new_session = lambda panel, model: set_up.append((panel, model))
    blindpilot_app.MainFrame._worktree_ready(stub, "C:/proj-fix", "", "fix", "", "opus")

    assert set_up == [(panel, "opus")]


def test_a_newest_folder_that_is_gone_makes_way_for_the_next(frame, tmp_path, monkeypatch):
    monkeypatch.setattr(
        blindpilot_app, "_recent_folders", lambda: [str(tmp_path / "gone"), str(tmp_path)]
    )
    dlg = NewSessionDialog(frame)
    try:
        _until(lambda: dlg.folder_box.GetValue() == str(tmp_path))
        assert dlg.folder_box.GetStrings() == [str(tmp_path)]
    finally:
        dlg.Destroy()


@pytest.fixture
def stalled_drive(monkeypatch):
    """A drive that answers only when told to."""
    answer = threading.Event()
    real = blindpilot_app.os.path.isdir

    def isdir(path):
        if "stalled" not in str(path):
            return real(path)
        assert threading.current_thread() is not threading.main_thread(), "asked on the GUI thread"
        return answer.wait(10)

    monkeypatch.setattr(blindpilot_app.os.path, "isdir", isdir)
    yield answer
    answer.set()


def test_a_stalled_drive_does_not_hold_up_new_session(frame, monkeypatch, refusals, stalled_drive):
    monkeypatch.setattr(blindpilot_app, "_recent_folders", lambda: ["Z:/stalled"])
    dlg = NewSessionDialog(frame)
    try:
        dlg._on_ok(wx.CommandEvent(wx.wxEVT_BUTTON, wx.ID_OK))
        assert dlg.path == "" and refusals == []
        stalled_drive.set()
        _until(lambda: dlg.path)
    finally:
        dlg.Destroy()


def test_a_folder_edited_during_the_check_is_not_accepted(
    frame, tmp_path, monkeypatch, refusals, stalled_drive
):
    monkeypatch.setattr(blindpilot_app, "_recent_folders", list)
    dlg = NewSessionDialog(frame)
    try:
        dlg.folder_box.SetValue("Z:/stalled")
        dlg._on_ok(wx.CommandEvent(wx.wxEVT_BUTTON, wx.ID_OK))
        dlg.folder_box.SetValue(str(tmp_path))
        stalled_drive.set()
        _until(lambda: dlg._folder_check is None)
        assert dlg.path == "" and refusals == []
    finally:
        dlg.Destroy()


def test_ok_closes_the_open_dialog_once_the_folder_is_checked(frame, tmp_path, monkeypatch):
    monkeypatch.setattr(blindpilot_app, "_recent_folders", list)
    dlg = NewSessionDialog(frame)
    try:
        dlg.folder_box.SetValue(str(tmp_path))
        press = wx.CommandEvent(wx.wxEVT_BUTTON, wx.ID_OK)
        wx.CallAfter(lambda: dlg.FindWindow(wx.ID_OK).ProcessWindowEvent(press))
        giving_up = wx.CallLater(10_000, lambda: dlg.EndModal(wx.ID_CANCEL))
        assert dlg.ShowModal() == wx.ID_OK
        giving_up.Stop()
        assert dlg.path == str(tmp_path)
    finally:
        dlg.Destroy()
