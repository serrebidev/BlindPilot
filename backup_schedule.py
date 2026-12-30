"""Backups made by themselves, every day or every week, while BlindPilot is open.

Each one is an ordinary BlindPilot backup, read back and checked before any
older one is deleted. Only backups this module made on this computer are ever
deleted, told by their name.
"""

from __future__ import annotations

import platform
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import history_backup
from localization import tr

DAY = 24 * 60 * 60
EVERY = {"": 0, "day": DAY, "week": 7 * DAY}
KEEP_DEFAULT, KEEP_MOST = 5, 100
FIRST_CHECK_MS, CHECK_MS = 2 * 60 * 1000, 60 * 60 * 1000


@dataclass(frozen=True)
class Schedule:
    every: str = ""
    folder: str = ""
    keep: int = KEEP_DEFAULT
    transcripts: bool = False


def read(cfg: dict) -> Schedule:
    saved = cfg.get("backup_schedule")
    saved = saved if isinstance(saved, dict) else {}
    every, folder, keep = saved.get("every"), saved.get("folder"), saved.get("keep")
    return Schedule(
        every if isinstance(every, str) and every in EVERY else "",
        folder if isinstance(folder, str) else "",
        min(KEEP_MOST, max(1, keep)) if type(keep) is int else KEEP_DEFAULT,
        saved.get("transcripts") is True,
    )


def due(cfg: dict, now: float) -> bool:
    plan = read(cfg)
    if not plan.every or not plan.folder:
        return False
    last = cfg.get("backup_last")
    last = float(last) if isinstance(last, (int, float)) else 0.0
    # A clock set back must not hold backups off until it catches up.
    return last > now or now - last >= EVERY[plan.every]


def _computer() -> str:
    return re.sub(r"[^A-Za-z0-9-]+", "-", platform.node()).strip("-") or "computer"


def inside(folder: Path, parent: Path) -> bool:
    try:
        folder.resolve().relative_to(parent.resolve())
    except ValueError:
        return False
    return True


def make(plan: Schedule, database: Path, settings: Path, kept: Path, now: float) -> Path:
    """Make one backup, check it, then delete the oldest past `plan.keep`."""
    folder = Path(plan.folder)
    if not folder.is_dir():
        raise history_backup.HistoryBackupError(tr("The backup folder cannot be reached."))
    prefix = f"blindpilot-auto-{_computer()}-"
    target = folder / f"{prefix}{time.strftime('%Y%m%d-%H%M%S', time.localtime(now))}.zip"
    history_backup.create_backup(target, database, settings, kept, plan.transcripts)
    try:
        history_backup.preview_backup(target)
    except Exception:
        target.unlink(missing_ok=True)
        raise
    ours = re.compile(re.escape(prefix) + r"\d{8}-\d{6}\.zip")
    made = sorted(path for path in folder.iterdir() if ours.fullmatch(path.name))
    for old in [path for path in made if path != target][: max(0, len(made) - plan.keep)]:
        old.unlink(missing_ok=True)
    return target


class Runner:
    """Runs a due backup on a thread of its own, one at a time."""

    def __init__(
        self,
        load: Callable[[], dict],
        save: Callable[[dict], bool],
        report: Callable[[str], None],
    ) -> None:
        self._load, self._save, self._report = load, save, report
        self._busy = threading.Lock()
        self._said_failure = 0.0

    def check(self) -> None:
        threading.Thread(target=self.run, name="scheduled-backup", daemon=True).start()

    def run(self) -> None:
        if not self._busy.acquire(blocking=False):
            return
        try:
            cfg, now = self._load(), time.time()
            if due(cfg, now):
                self._back_up(read(cfg), now)
        finally:
            self._busy.release()

    def _back_up(self, plan: Schedule, now: float) -> None:
        import history_dialogs as places

        try:
            from chat_integration import ensure_legacy_import

            ensure_legacy_import()
            made = make(
                plan, places.database_path(), places._config_path(), places._kept_dir(), now
            )
        except Exception as exc:
            self._save({"backup_problem": f"{time.strftime('%Y-%m-%d %H:%M')}: {exc}"})
            # Tried again every hour; said once a day.
            if now - self._said_failure >= DAY:
                self._said_failure = now
                self._report(tr("The scheduled backup failed: {error}", error=exc))
            return
        self._said_failure = 0.0
        self._save({"backup_last": now, "backup_problem": ""})
        self._report(tr("Scheduled backup saved as {name}.", name=made.name))


def show_schedule_dialog(
    parent,
    cfg: dict,
    save: Callable[[dict], bool],
    speak: Callable[[str], None],
    data_folder: Path,
) -> bool:
    """Backup Schedule. True when it was saved."""
    import wx

    plan = read(cfg)
    choices = list(EVERY)

    class ScheduleDialog(wx.Dialog):
        def __init__(self) -> None:
            super().__init__(parent, title=tr("Backup Schedule"))
            pad = self.FromDIP(12)
            sizer = wx.BoxSizer(wx.VERTICAL)

            def label(text: str) -> None:
                sizer.Add(wx.StaticText(self, label=text), 0, wx.LEFT | wx.RIGHT | wx.TOP, pad)

            label(tr("&Back up automatically:"))
            self.every = wx.Choice(self, choices=[tr("Never"), tr("Every day"), tr("Every week")])
            self.every.SetName(tr("Back up automatically"))
            self.every.SetSelection(choices.index(plan.every))
            sizer.Add(self.every, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
            label(tr("&Folder. Another drive or a cloud folder survives losing this computer:"))
            row = wx.BoxSizer(wx.HORIZONTAL)
            self.folder = wx.TextCtrl(self, value=plan.folder, name=tr("Folder for the backups"))
            browse = wx.Button(self, label=tr("B&rowse…"))
            row.Add(self.folder, 1, wx.RIGHT, pad)
            row.Add(browse)
            sizer.Add(row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
            label(tr("Backups to &keep. Older ones made this way are deleted:"))
            self.keep = wx.SpinCtrl(self, min=1, max=KEEP_MOST, initial=plan.keep)
            self.keep.SetName(tr("Backups to keep"))
            sizer.Add(self.keep, 0, wx.LEFT | wx.RIGHT, pad)
            self.transcripts = wx.CheckBox(
                self, label=tr("&Include kept transcript copies (they can be sensitive)")
            )
            self.transcripts.SetValue(plan.transcripts)
            sizer.Add(self.transcripts, 0, wx.ALL, pad)
            last, problem = cfg.get("backup_last"), str(cfg.get("backup_problem") or "")
            when = (
                time.strftime("%Y-%m-%d %H:%M", time.localtime(last))
                if isinstance(last, (int, float))
                else tr("never")
            )
            lines = [tr("Last scheduled backup: {when}", when=when)]
            if problem:
                lines.append(tr("Last problem, {problem}", problem=problem))
            label(tr("&Status:"))
            status = wx.TextCtrl(
                self,
                value="\n".join(lines),
                style=wx.TE_READONLY | wx.TE_MULTILINE,
                name=tr("Status"),
            )
            status.SetMinSize(self.FromDIP(wx.Size(480, 60)))
            sizer.Add(status, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
            buttons = wx.BoxSizer(wx.HORIZONTAL)
            ok = wx.Button(self, wx.ID_OK, tr("&Save"))
            ok.SetDefault()
            buttons.Add(ok, 0, wx.RIGHT, pad)
            buttons.Add(wx.Button(self, wx.ID_CANCEL, tr("Cancel")))
            sizer.Add(buttons, 0, wx.ALL, pad)
            self.SetSizerAndFit(sizer)
            browse.Bind(wx.EVT_BUTTON, lambda _e: self._browse())
            ok.Bind(wx.EVT_BUTTON, lambda _e: self._save())
            self.every.SetFocus()
            self.CentreOnParent()

        def _browse(self) -> None:
            with wx.DirDialog(self, tr("Folder for the backups"), self.folder.GetValue()) as dialog:
                if dialog.ShowModal() == wx.ID_OK:
                    self.folder.SetValue(dialog.GetPath())
            self.folder.SetFocus()

        def _save(self) -> None:
            every, folder = choices[self.every.GetSelection()], self.folder.GetValue().strip()
            why = ""
            if every and not Path(folder).is_absolute():
                why = tr("Choose a folder for the backups first.")
            elif every and inside(Path(folder), data_folder):
                why = tr("BlindPilot's own folder cannot hold its backups. Choose another.")
            if why:
                speak(why)
                self.folder.SetFocus()
                return
            saved = save(
                {
                    "backup_schedule": {
                        "every": every,
                        "folder": folder,
                        "keep": self.keep.GetValue(),
                        "transcripts": self.transcripts.GetValue(),
                    }
                }
            )
            speak(tr("Backup schedule saved.") if saved else tr("It could not be saved."))
            if saved:
                self.EndModal(wx.ID_OK)

    with ScheduleDialog() as dialog:
        return bool(dialog.ShowModal() == wx.ID_OK)
