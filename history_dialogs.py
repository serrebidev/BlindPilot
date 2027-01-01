"""Dialogs for backing up, restoring, importing and keeping history."""

from __future__ import annotations


from localization import tr
import json
import time
from pathlib import Path
from threading import Event
from typing import Callable

from accessible_ai.storage.database import Database
from accessible_ai.storage.paths import app_data_dir, database_path

import history_backup as backup
from history_backup import KeptTranscripts


def _kept_dir() -> Path:
    return app_data_dir() / "kept_transcripts"


def _config_path() -> Path:
    from agent_backends import blindpilot_config_dir

    return blindpilot_config_dir() / "config.json"


def _keeping_enabled() -> bool:
    try:
        from accessible_ai.storage import preferences

        cfg = preferences.load_config([_config_path()])
        return bool(cfg.get("keep_transcripts", True))
    except Exception:
        return True


def maybe_keep_transcript(path: str, speak: Callable[[str], None] | None = None) -> None:
    """Keep one opened transcript in the background, when keeping is on.

    Never raises into the GUI: a failed first copy is announced rather than
    claimed as protection, and any failure to even start copying is skipped.
    """
    if not _keeping_enabled() or not path:
        return
    source = Path(path)
    if not source.is_file():
        return
    kept = KeptTranscripts(_kept_dir())

    def run() -> None:
        try:
            ok, error = kept.keep(source), ""
        except Exception as exc:
            ok, error = False, str(exc)
        if speak is not None and (not ok or error):
            import wx

            wx.CallAfter(speak, tr("That conversation could not be kept as a protected copy."))

    import threading

    threading.Thread(target=run, daemon=True).start()


def maybe_keep_current_session(
    backend: str,
    session_id: str,
    cwd: str,
    speak: Callable[[str], None] | None = None,
) -> None:
    """Keep the current session's transcript after a local turn.

    Resolves its transcript path on the background thread (listing is the
    same scan the Recent Conversations picker does), then keeps it when
    keeping is on. Never raises into the GUI.
    """
    if not _keeping_enabled() or not session_id:
        return

    def run() -> None:
        try:
            from session_history import list_history

            path = ""
            for entry in list_history(backend=backend or None, cwd=cwd or None):
                if entry.session_id == session_id:
                    path = entry.path
                    break
            if not path:
                return
            ok = KeptTranscripts(_kept_dir()).keep(Path(path))
        except Exception:
            ok = False
        if speak is not None and not ok:
            import wx

            wx.CallAfter(speak, tr("That conversation could not be kept as a protected copy."))

    import threading

    threading.Thread(target=run, daemon=True).start()


def show_backup_dialog(parent, speak: Callable[[str], None]) -> None:
    import wx
    from dialog_tasks import TaskSlot

    class BackupDialog(wx.Dialog):
        def __init__(self):
            super().__init__(parent, title=tr("Back Up BlindPilot"), style=wx.DEFAULT_DIALOG_STYLE)
            self._tasks = TaskSlot(wx.CallAfter)
            self._cancel = Event()
            outer = wx.BoxSizer(wx.VERTICAL)
            pad = self.FromDIP(8)
            self.include = wx.CheckBox(
                self, label=tr("Include kept transcript copies (they can be sensitive)")
            )
            self.include.SetName(tr("Include kept transcripts in this backup"))
            outer.Add(self.include, 0, wx.ALL, pad)
            outer.Add(
                wx.StaticText(self, label=tr("Backups never include API keys or tokens.")),
                0,
                wx.LEFT | wx.RIGHT | wx.BOTTOM,
                pad,
            )
            self.status = wx.StaticText(self, label="")
            outer.Add(self.status, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, pad)
            row = wx.BoxSizer(wx.HORIZONTAL)
            self.save = wx.Button(self, label=tr("Choose &where to save…"))
            self.cancel = wx.Button(self, label=tr("Cancel back&up"))
            close = wx.Button(self, wx.ID_CANCEL, tr("Close"))
            for button in (self.save, self.cancel, close):
                row.Add(button, 0, wx.RIGHT, pad)
            outer.Add(row, 0, wx.ALL, pad)
            self.SetSizer(outer)
            self.cancel.Disable()
            self.save.Bind(wx.EVT_BUTTON, self._save)
            self.cancel.Bind(wx.EVT_BUTTON, self._stop)
            close.Bind(wx.EVT_BUTTON, self._close)
            self.Bind(wx.EVT_CLOSE, self._close)
            self.save.SetFocus()
            self.CentreOnParent()

        def _save(self, _event) -> None:
            default = f"blindpilot-backup-{time.strftime('%Y%m%d-%H%M%S')}.zip"
            dialog = wx.FileDialog(
                self,
                tr("Save backup to"),
                defaultDir=str(Path.home()),
                defaultFile=default,
                style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT,
                wildcard=tr("Backup files (*.zip)") + "|*.zip",
            )
            try:
                if dialog.ShowModal() != wx.ID_OK or not dialog.GetPath():
                    return
                destination = Path(dialog.GetPath())
            finally:
                dialog.Destroy()
            self._cancel.clear()
            self.save.Disable()
            self.cancel.Enable()
            self.status.SetLabel(tr("Backing up to {name}…", name=destination.name))
            include = bool(self.include.GetValue())

            def work() -> str:
                from chat_integration import ensure_legacy_import

                ensure_legacy_import()
                backup.create_backup(
                    destination,
                    database_path(),
                    _config_path(),
                    _kept_dir(),
                    include,
                    cancel=self._cancel,
                )
                return destination.name

            self._tasks.start(
                work,
                lambda name, error: self._done(destination, name, error),
            )

        def _done(self, destination, name, error) -> None:
            self.save.Enable()
            self.cancel.Disable()
            if error == "Cancelled.":
                self.status.SetLabel(tr("Backup cancelled."))
                speak(tr("Backup cancelled."))
                return
            if error:
                self.status.SetLabel(tr("Backup failed: {error}", error=error))
                speak(tr("Backup failed: {error}", error=error))
                return
            self.status.SetLabel(tr("Backup saved as {name}.", name=name))
            speak(tr("Backup saved as {name}.", name=name))

        def _stop(self, _event) -> None:
            self._cancel.set()

        def _close(self, _event) -> None:
            self._cancel.set()
            self._tasks.close()
            self.EndModal(wx.ID_CLOSE)

    with BackupDialog() as dialog:
        dialog.ShowModal()


def show_restore_dialog(parent, speak: Callable[[str], None]) -> bool:
    """Show the dialog. True when a backup was restored."""
    import wx
    from dialog_tasks import TaskSlot

    class RestoreDialog(wx.Dialog):
        def __init__(self):
            super().__init__(parent, title=tr("Restore from Backup"), style=wx.DEFAULT_DIALOG_STYLE)
            self._tasks = TaskSlot(wx.CallAfter)
            self._archive: Path | None = None
            self.restored = False
            self._restoring = False
            outer = wx.BoxSizer(wx.VERTICAL)
            pad = self.FromDIP(8)
            outer.Add(wx.StaticText(self, label=tr("&Backup archive:")), 0, wx.ALL, pad)
            row = wx.BoxSizer(wx.HORIZONTAL)
            # Read-only: Choose previews the file, and only a previewed one restores.
            self.path = wx.TextCtrl(self, style=wx.TE_READONLY)
            self.path.SetName(tr("Backup archive path"))
            row.Add(self.path, 1, wx.RIGHT, pad)
            self.choose = wx.Button(self, label=tr("Choose a &file…"))
            row.Add(self.choose, 0, wx.RIGHT, pad)
            outer.Add(row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
            self.detail = wx.StaticText(self, label=tr("Choose a backup to preview it first."))
            outer.Add(self.detail, 0, wx.ALL, pad)
            buttons = wx.BoxSizer(wx.HORIZONTAL)
            self.restore = wx.Button(self, label=tr("&Restore this backup"))
            self.restore.Disable()
            close = wx.Button(self, wx.ID_CANCEL, tr("Close"))
            buttons.Add(self.restore, 0, wx.RIGHT, pad)
            buttons.Add(close, 0, wx.RIGHT, pad)
            outer.Add(buttons, 0, wx.ALL, pad)
            self.SetSizer(outer)
            self.choose.Bind(wx.EVT_BUTTON, self._choose)
            self.restore.Bind(wx.EVT_BUTTON, self._restore)
            close.Bind(wx.EVT_BUTTON, self._close)
            self.Bind(wx.EVT_CLOSE, self._close)
            self.CentreOnParent()
            self.choose.SetFocus()

        def _choose(self, _event) -> None:
            dialog = wx.FileDialog(
                self,
                tr("Choose a backup"),
                defaultDir=str(Path.home()),
                style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST,
                wildcard=tr("Backup files (*.zip)") + "|*.zip",
            )
            try:
                if dialog.ShowModal() != wx.ID_OK or not dialog.GetPath():
                    return
                archive = self._archive = Path(dialog.GetPath())
            finally:
                dialog.Destroy()
            self.path.SetValue(str(archive))
            self.restore.Disable()
            self.detail.SetLabel(tr("Reading the backup…"))
            self._tasks.start(lambda: backup.preview_backup(archive), self._previewed)

        def _previewed(self, preview, error) -> None:
            if error:
                self.detail.SetLabel(tr("Could not read that backup: {error}", error=error))
                speak(tr("Could not read that backup: {error}", error=error))
                return
            sentences = [
                tr(
                    "Created {created} by BlindPilot {version}: {accounts} accounts, "
                    "{profiles} profiles, {conversations} conversations, {messages} messages.",
                    created=preview.created_at,
                    version=preview.app_version,
                    accounts=preview.accounts,
                    profiles=preview.profiles,
                    conversations=preview.conversations,
                    messages=preview.messages,
                )
            ]
            if preview.includes_kept_transcripts:
                sentences.append(tr("Includes kept transcripts."))
            sentences.append(tr("Your current history is kept aside before restoring."))
            summary = " ".join(sentences)
            self.detail.SetLabel(summary)
            speak(summary)
            self.restore.Enable()

        def _restore(self, _event) -> None:
            if self._archive is None:
                return
            self.restore.Disable()
            self.choose.Disable()
            self._restoring = True
            archive = self._archive
            self.detail.SetLabel(tr("Restoring…"))

            def work() -> str:
                backup.restore_backup(archive, database_path(), _config_path(), _kept_dir())
                return "done"

            self._tasks.start(
                work,
                lambda _result, error: self._restored(error),
            )

        def _restored(self, error) -> None:
            self._restoring = False
            self.choose.Enable()
            if error:
                self.detail.SetLabel(tr("Restore failed: {error}", error=error))
                speak(tr("Restore failed: {error}", error=error))
                return
            self.restored = True
            done = tr(
                "Restore finished. Your previous history was kept aside. Restart BlindPilot to use the restored settings."
            )
            self.detail.SetLabel(done)
            speak(done)

        def _close(self, _event) -> None:
            if self._restoring:
                speak(tr("Wait for the restore to finish."))
                return
            self._tasks.close()
            self.EndModal(wx.ID_CLOSE)

    dialog = RestoreDialog()
    try:
        dialog.ShowModal()
        return dialog.restored
    finally:
        dialog.Destroy()


def show_import_dialog(parent, speak: Callable[[str], None]) -> None:
    import wx
    from dialog_tasks import TaskSlot

    class ImportDialog(wx.Dialog):
        def __init__(self):
            super().__init__(parent, title=tr("Import Conversation"), style=wx.DEFAULT_DIALOG_STYLE)
            self._tasks = TaskSlot(wx.CallAfter)
            outer = wx.BoxSizer(wx.VERTICAL)
            pad = self.FromDIP(8)
            outer.Add(
                wx.StaticText(
                    self,
                    label=tr(
                        "Import a Basilisk (.bskc), BlindPilot interchange (.json) "
                        "or VoLlama (.json) conversation."
                    ),
                ),
                0,
                wx.ALL,
                pad,
            )
            self.status = wx.StaticText(self, label="")
            outer.Add(self.status, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, pad)
            row = wx.BoxSizer(wx.HORIZONTAL)
            self.choose = wx.Button(self, label=tr("Choose a &file…"))
            close = wx.Button(self, wx.ID_CANCEL, tr("Close"))
            row.Add(self.choose, 0, wx.RIGHT, pad)
            row.Add(close, 0, wx.RIGHT, pad)
            outer.Add(row, 0, wx.ALL, pad)
            self.SetSizer(outer)
            self.choose.Bind(wx.EVT_BUTTON, self._choose)
            close.Bind(wx.EVT_BUTTON, self._close)
            self.Bind(wx.EVT_CLOSE, self._close)
            self.choose.SetFocus()
            self.CentreOnParent()

        def _choose(self, _event) -> None:
            dialog = wx.FileDialog(
                self,
                tr("Import conversation"),
                defaultDir=str(Path.home()),
                style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST,
                wildcard="|".join(
                    (
                        tr("Basilisk conversations (*.bskc)"),
                        "*.bskc",
                        tr("BlindPilot interchange (*.json)"),
                        "*.json",
                        tr("VoLlama saves (*.json)"),
                        "*.json",
                        tr("All files"),
                        "*.*",
                    )
                ),
            )
            try:
                if dialog.ShowModal() != wx.ID_OK or not dialog.GetPath():
                    return
                path = Path(dialog.GetPath())
            finally:
                dialog.Destroy()
            self.choose.Disable()
            self.status.SetLabel(tr("Importing {name}…", name=path.name))

            def work() -> backup.ImportReport:
                database = Database(database_path())
                if path.suffix.lower() == ".json":
                    try:
                        data = json.loads(path.read_text(encoding="utf-8"))
                    except ValueError:
                        data = None
                    if isinstance(data, dict) and data.get("format") == backup.INTERCHANGE_FORMAT:
                        return backup.import_interchange(data, database)
                    return backup.import_vollama(path, database)
                return backup.import_bskc(path, database)

            self._tasks.start(work, self._imported)

        def _imported(self, report, error) -> None:
            self.choose.Enable()
            if error:
                self.status.SetLabel(tr("Import failed: {error}", error=error))
                speak(tr("Import failed: {error}", error=error))
                return
            note = ""
            if report.unsupported:
                note = " " + tr("Not carried over: {items}.", items="; ".join(report.unsupported))
            self.status.SetLabel(
                tr(
                    "Imported {title}: {messages} messages, {attachments} attachments.{note}",
                    title=report.title,
                    messages=report.messages,
                    attachments=report.attachments,
                    note=note,
                )
            )
            speak(
                tr(
                    "Imported {title}, {messages} messages.{note}",
                    title=report.title,
                    messages=report.messages,
                    note=note,
                )
            )

        def _close(self, _event) -> None:
            self._tasks.close()
            self.EndModal(wx.ID_CLOSE)

    with ImportDialog() as dialog:
        dialog.ShowModal()


def show_kept_dialog(parent, speak: Callable[[str], None]) -> None:
    import wx
    from dialog_tasks import TaskSlot

    class KeptDialog(wx.Dialog):
        def __init__(self):
            super().__init__(
                parent,
                title=tr("Kept Transcripts"),
                style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
            )
            self.SetSize(self.FromDIP(wx.Size(700, 420)))
            self._tasks = TaskSlot(wx.CallAfter)
            self._entries: list[backup.KeptEntry] = []
            outer = wx.BoxSizer(wx.VERTICAL)
            pad = self.FromDIP(8)
            outer.Add(wx.StaticText(self, label=tr("&Kept copies:")), 0, wx.ALL, pad)
            self.list = wx.ListBox(self, style=wx.LB_EXTENDED)
            self.list.SetName(tr("Kept transcript copies"))
            outer.Add(self.list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
            self.storage = wx.StaticText(self, label=tr("Loading…"))
            outer.Add(self.storage, 0, wx.ALL, pad)
            self.keep_check = wx.CheckBox(self, label=tr("Keep opened conversations automatically"))
            self.keep_check.SetName(tr("Keep opened conversations automatically"))
            self.keep_check.SetValue(_keeping_enabled())
            outer.Add(self.keep_check, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, pad)
            row = wx.BoxSizer(wx.HORIZONTAL)
            self.delete = wx.Button(self, label=tr("&Delete selected copies…"))
            close = wx.Button(self, wx.ID_CANCEL, tr("Close"))
            row.Add(self.delete, 0, wx.RIGHT, pad)
            row.Add(close, 0, wx.RIGHT, pad)
            outer.Add(row, 0, wx.ALL, pad)
            self.SetSizer(outer)
            self.delete.Bind(wx.EVT_BUTTON, self._delete)
            self.keep_check.Bind(wx.EVT_CHECKBOX, self._toggle)
            close.Bind(wx.EVT_BUTTON, self._close)
            self.Bind(wx.EVT_CLOSE, self._close)
            self._tasks.start(self._load, self._loaded)
            self.list.SetFocus()
            self.CentreOnParent()

        @staticmethod
        def _load():
            kept = KeptTranscripts(_kept_dir())
            return kept.entries(), kept.storage_report()

        def _loaded(self, result, error) -> None:
            if error:
                self.storage.SetLabel(tr("Could not list kept copies: {error}", error=error))
                return
            self._entries, (count, total) = result
            self.list.Clear()
            for entry in self._entries:
                self.list.Append(
                    tr(
                        "{name} ({size} bytes, kept {time})",
                        name=Path(entry.source_path).name,
                        size=entry.size,
                        time=entry.kept_at,
                    )
                )
            self.storage.SetLabel(
                tr(
                    "{count} copies use {total} bytes. Copies never expire by themselves; deleting a copy never deletes the original.",
                    count=count,
                    total=total,
                )
            )

        def _toggle(self, _event) -> None:
            from accessible_ai.storage import preferences

            preferences.update_config(
                _config_path(), {"keep_transcripts": bool(self.keep_check.GetValue())}
            )
            speak(
                tr("Kept transcripts keeping is on.")
                if self.keep_check.GetValue()
                else tr("Kept transcripts keeping is off.")
            )

        def _delete(self, _event) -> None:
            selections = self.list.GetSelections()
            if not selections:
                speak(tr("Select the copies to delete first."))
                return
            names = [self._entries[index].copy_name for index in selections]
            confirm = wx.MessageBox(
                tr("Delete 1 kept copy? The original transcript is not deleted.")
                if len(names) == 1
                else tr(
                    "Delete {count} kept copies? The original transcripts are not deleted.",
                    count=len(names),
                ),
                tr("Delete kept copies"),
                wx.YES_NO | wx.ICON_QUESTION,
                self,
            )
            if confirm != wx.YES:
                return
            self.delete.Disable()

            def work():
                # In a worker: a running backup holds the kept copies until it ends.
                return KeptTranscripts(_kept_dir()).delete(names), self._load()

            self._tasks.start(work, self._deleted)

        def _deleted(self, result, error) -> None:
            self.delete.Enable()
            if error:
                speak(tr("Could not delete the kept copies: {error}", error=error))
                return
            removed, loaded = result
            speak(tr("Deleted {removed} kept copies.", removed=removed))
            self._loaded(loaded, "")

        def _close(self, _event) -> None:
            self._tasks.close()
            self.EndModal(wx.ID_CLOSE)

    with KeptDialog() as dialog:
        dialog.ShowModal()
