"""The real backup, restore and kept-copies dialogs, driven without a screen."""

from __future__ import annotations

import re
import time
from pathlib import Path

import pytest

import dialog_tasks
import history_dialogs
from accessible_ai.models import Conversation
from accessible_ai.storage.database import Database

wx = pytest.importorskip("wx")


@pytest.fixture()
def drive(wx_app, tmp_path, monkeypatch):
    """Run a dialog with `steps(dialog)` in place of the person using it."""
    monkeypatch.setattr(history_dialogs, "database_path", lambda: tmp_path / "chat.sqlite3")
    monkeypatch.setattr(history_dialogs, "_config_path", lambda: tmp_path / "config.json")
    monkeypatch.setattr(history_dialogs, "_kept_dir", lambda: tmp_path / "kept")
    monkeypatch.setattr("chat_integration.ensure_legacy_import", lambda: None)
    monkeypatch.setattr(wx.FileDialog, "ShowModal", lambda _self: wx.ID_OK)
    monkeypatch.setattr(wx.FileDialog, "GetPath", lambda _self: str(tmp_path / "b.zip"))
    monkeypatch.setattr(wx.Dialog, "EndModal", lambda *_a: None)
    spoken: list[str] = []
    frame = wx.Frame(None)

    def run(show, steps):
        monkeypatch.setattr(wx.Dialog, "ShowModal", lambda dialog: steps(dialog))
        return show(frame, spoken.append)

    yield run, spoken
    frame.Destroy()


def _press(button) -> None:
    button.GetEventHandler().ProcessEvent(wx.CommandEvent(wx.wxEVT_BUTTON, button.GetId()))


def _wait(done) -> None:
    deadline = time.monotonic() + 20
    while not done():
        assert time.monotonic() < deadline, "the dialog's work never finished"
        wx.Yield()
        time.sleep(0.01)


def test_backup_then_restore_through_the_dialogs(drive, tmp_path):
    run, spoken = drive

    def back_up(dialog):
        _press(dialog.save)
        _wait(lambda: spoken)
        dialog.Destroy()

    run(history_dialogs.show_backup_dialog, back_up)
    assert spoken == ["Backup saved as b.zip."]
    Database(tmp_path / "chat.sqlite3").create_conversation(Conversation(title="Later"))
    spoken.clear()

    def restore(dialog):
        assert not dialog.path.IsEditable()
        _press(dialog.choose)
        _wait(lambda: dialog.restore.IsEnabled())
        assert "0 conversations" in spoken[-1]
        _press(dialog.restore)
        dialog._close(None)
        assert spoken[-1] == "Wait for the restore to finish."
        _wait(lambda: dialog.restored)
        assert "Restart BlindPilot" in spoken[-1]

    assert run(history_dialogs.show_restore_dialog, restore) is True
    assert Database(tmp_path / "chat.sqlite3").list_conversations() == []


def test_a_cancelled_backup_is_not_called_a_failure(drive, monkeypatch):
    run, spoken = drive

    def start(self, work, done):
        self_cancel.set()
        try:
            done(work(), "")
        except Exception as exc:
            done(None, str(exc))

    monkeypatch.setattr(dialog_tasks.TaskSlot, "start", start)

    def back_up(dialog):
        nonlocal self_cancel
        self_cancel = dialog._cancel
        _press(dialog.save)
        dialog.Destroy()

    self_cancel = None
    run(history_dialogs.show_backup_dialog, back_up)
    assert spoken == ["Backup cancelled."]


def test_kept_copies_are_listed_and_deleted(drive, tmp_path, monkeypatch):
    run, spoken = drive
    source = tmp_path / "s.jsonl"
    source.write_text("x", encoding="utf-8")
    assert history_dialogs.KeptTranscripts(tmp_path / "kept").keep(source)
    monkeypatch.setattr(wx, "MessageBox", lambda *_a, **_k: wx.YES)

    def delete(dialog):
        _wait(lambda: dialog.list.GetCount() == 1)
        dialog.list.SetSelection(0)
        _press(dialog.delete)
        _wait(lambda: spoken)
        assert dialog.list.GetCount() == 0
        dialog.Destroy()

    run(history_dialogs.show_kept_dialog, delete)
    assert spoken == ["Deleted 1 kept copies."]
    assert source.exists()


@pytest.mark.parametrize("show", ["show_backup_dialog", "show_import_dialog", "show_kept_dialog"])
def test_close_ends_the_modal_loop(drive, monkeypatch, show):
    """Destroying a modal window instead left macOS modal: Quit stayed greyed out."""
    run, _spoken = drive
    ended: list[int] = []
    monkeypatch.setattr(wx.Dialog, "EndModal", lambda _self, code: ended.append(code))
    run(getattr(history_dialogs, show), lambda dialog: _press(dialog.FindWindow(wx.ID_CANCEL)))
    assert ended == [wx.ID_CLOSE]


def test_no_modal_window_is_left_to_destroy_itself():
    root = Path(history_dialogs.__file__).parent
    sources = [*root.glob("*.py"), *(root / "accessible_ai").rglob("*.py")]
    unowned = re.compile(r"\w+Dialog\([^()]*\)\.ShowModal\(\)")
    assert [p.name for p in sources if unowned.search(p.read_text(encoding="utf-8"))] == []
