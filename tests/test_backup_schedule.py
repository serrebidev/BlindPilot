"""Backups made by themselves: when, where, and which old ones go."""

from __future__ import annotations

import time

import pytest

import backup_schedule as bs
import history_backup

NOW = 1_800_000_000.0


def _cfg(tmp_path, **more):
    plan = {"every": "day", "folder": str(tmp_path), "keep": 2}
    return {"backup_schedule": plan, **more}


def test_when_one_is_due(tmp_path):
    assert not bs.due({}, NOW)
    assert not bs.due({"backup_schedule": {"every": "day", "folder": ""}}, NOW)
    assert bs.due(_cfg(tmp_path), NOW)
    assert not bs.due(_cfg(tmp_path, backup_last=NOW - bs.DAY + 1), NOW)
    assert bs.due(_cfg(tmp_path, backup_last=NOW - bs.DAY), NOW)
    assert bs.due(_cfg(tmp_path, backup_last=NOW + 99), NOW)


def test_a_settings_file_edited_by_hand_is_read_safely():
    assert bs.read({"backup_schedule": "yes"}) == bs.Schedule()
    odd = {"every": [], "folder": 3, "keep": -4, "transcripts": "yes"}
    assert bs.read({"backup_schedule": odd}) == bs.Schedule(keep=1)


def test_only_its_own_old_backups_are_deleted_and_only_after_a_good_one(tmp_path, monkeypatch):
    folder = tmp_path / "backups"
    folder.mkdir()
    theirs = [
        folder / "blindpilot-backup-20200101-000000.zip",
        folder / "blindpilot-auto-OtherPC-20200101-000000.zip",
        folder / "notes.zip",
    ]
    for path in theirs:
        path.write_text("keep me")
    monkeypatch.setattr(bs.platform, "node", lambda: "My PC")
    plan = bs.Schedule("day", str(folder), 2)

    def make(now):
        return bs.make(
            plan, tmp_path / "chat.sqlite3", tmp_path / "none.json", tmp_path / "kept", now
        )

    made = [make(NOW + n * bs.DAY) for n in range(3)]
    assert not made[0].exists() and made[1].exists() and made[2].exists()
    assert all(path.exists() for path in theirs)

    def damaged(_path):
        raise history_backup.HistoryBackupError("damaged")

    monkeypatch.setattr(history_backup, "preview_backup", damaged)
    with pytest.raises(history_backup.HistoryBackupError):
        make(NOW + 9 * bs.DAY)
    assert made[1].exists() and made[2].exists()
    assert len(list(folder.iterdir())) == 5


def test_a_failure_is_said_once_and_kept(tmp_path, monkeypatch):
    saved: dict = {}
    said: list[str] = []
    cfg = _cfg(tmp_path / "unplugged")
    monkeypatch.setattr("chat_integration.ensure_legacy_import", lambda: None)
    runner = bs.Runner(lambda: cfg, lambda patch: saved.update(patch) or True, said.append)
    runner.run()
    runner.run()
    assert said == ["The scheduled backup failed: The backup folder cannot be reached."]
    assert "cannot be reached" in saved["backup_problem"] and "backup_last" not in saved


def test_saving_the_schedule(wx_app, monkeypatch, tmp_path):
    import wx

    saved, said = [], []

    def drive(dialog):
        monkeypatch.setattr(dialog, "EndModal", lambda _code: None)
        dialog.every.SetSelection(1)
        dialog._save()
        dialog.folder.SetValue(str(tmp_path / "data" / "in"))
        dialog._save()
        assert not saved
        dialog.folder.SetValue(str(tmp_path / "usb"))
        dialog._save()
        return wx.ID_OK

    monkeypatch.setattr(wx.Dialog, "ShowModal", drive)
    cfg = {"backup_last": time.time()}
    assert bs.show_schedule_dialog(
        None, cfg, lambda patch: saved.append(patch) or True, said.append, tmp_path / "data"
    )
    assert saved == [
        {
            "backup_schedule": {
                "every": "day",
                "folder": str(tmp_path / "usb"),
                "keep": 5,
                "transcripts": False,
            }
        }
    ]
    assert len(said) == 3 and said[-1] == "Backup schedule saved."
