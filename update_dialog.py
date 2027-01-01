"""Accessible, single-window BlindPilot software update flow."""

from __future__ import annotations

import re
import threading
import sys
from pathlib import Path
from typing import Callable, Optional

import wx

from localization import tr

import app_updater
from app_updater import (
    ReleaseInfo,
    UpdateCancelled,
    UpdateError,
    fetch_latest_release,
)


ANNOUNCE_EVERY_PERCENT = 10

# What the primary button can do.
OPEN_PAGE, INSTALL, RESTART = "open_page", "install", "restart"

# Sizer borders in device independent pixels. Every one goes through FromDIP.
PAD = 8
PAD_DIALOG = 12

# The dialog's size when it has release notes to show, and the least it
# shrinks to when it does not.
FULL_SIZE = wx.Size(640, 470)
MIN_SIZE = wx.Size(480, 160)
STATUS_WRAP = 590

_HEADING_MARK = re.compile(r"^#{1,6}[ \t]+")


def plain_notes(notes: str) -> str:
    """Release notes as plain text.

    Forgejo release bodies are markdown, and the first line is usually a
    heading. A text box shows the hashes as they are, so they come off.
    """
    return "\n".join(_HEADING_MARK.sub("", line) for line in notes.splitlines())


def _call_after(callback, *args) -> None:
    """wx.CallAfter, unless the application has already gone.

    The workers below run under a 20 second HTTP timeout. Close the dialog and
    quit inside it and the thread finishes after wx.App is destroyed, where
    wx.CallAfter asserts and the thread hook logs a critical line for a
    message nobody is left to read.
    """
    if wx.GetApp() is None:
        return
    wx.CallAfter(callback, *args)


class UpdateDialog(wx.Dialog):
    """Check, download, verify, and hand off an update without changing windows."""

    def __init__(
        self,
        parent: wx.Window,
        current_version: str,
        speak: Callable[[str], None],
        start_check: bool = True,
        confirm_install: Optional[Callable[[], bool]] = None,
        auto_install: bool = False,
        on_auto_install: Optional[Callable[[bool], None]] = None,
    ):
        super().__init__(
            parent,
            title=tr("BlindPilot Software Update"),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.SetMinSize(self.FromDIP(MIN_SIZE))
        self.SetSize(self.FromDIP(FULL_SIZE))
        self.current_version = current_version
        self.speak = speak
        self.release: Optional[ReleaseInfo] = None
        self.archive: Optional[Path] = None
        self.cancel_event = threading.Event()
        self.worker: Optional[threading.Thread] = None
        self.restart_pending = False
        # Asked just before installing, which closes BlindPilot: False keeps it
        # open, because a running turn or an unsent message would be lost.
        self.confirm_install = confirm_install
        self.on_auto_install = on_auto_install
        self._closing = False
        self._installing = False
        self._last_announced_percent = -1
        # What the primary button does now, whatever language its label is in.
        self._action = ""

        panel = wx.Panel(self)
        self.panel = panel
        pad = panel.FromDIP(PAD)
        pad_dialog = panel.FromDIP(PAD_DIALOG)
        outer = wx.BoxSizer(wx.VERTICAL)

        self.status = wx.StaticText(panel, label="")
        self.status.SetName(tr("Update status"))
        outer.Add(self.status, 0, wx.EXPAND | wx.ALL, pad_dialog)

        self.notes_label = wx.StaticText(panel, label=tr("What is new:"))
        self.notes_label.SetName(tr("Release notes label"))
        outer.Add(self.notes_label, 0, wx.LEFT | wx.RIGHT, pad_dialog)
        self.notes = wx.TextCtrl(
            panel,
            style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2,
        )
        self.notes.SetName(tr("Release notes"))
        outer.Add(self.notes, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, pad_dialog)

        self.progress_label = wx.StaticText(panel, label=tr("Download progress:"))
        self.progress_label.SetName(tr("Download progress label"))
        outer.Add(self.progress_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, pad_dialog)
        self.gauge = wx.Gauge(panel, range=100, style=wx.GA_HORIZONTAL)
        self.gauge.SetName(tr("Download progress"))
        outer.Add(self.gauge, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, pad_dialog)

        self.auto_check = wx.CheckBox(
            panel, label=tr("Install updates &automatically from now on, without asking")
        )
        self.auto_check.SetValue(auto_install)
        self.auto_check.Show(on_auto_install is not None)
        outer.Add(self.auto_check, 0, wx.LEFT | wx.RIGHT | wx.TOP, pad_dialog)

        buttons = wx.BoxSizer(wx.HORIZONTAL)
        self.primary_button = wx.Button(panel, wx.ID_OK, tr("&Install update"))
        self.primary_button.SetName(tr("Update action"))
        self.secondary_button = wx.Button(panel, wx.ID_CANCEL, tr("Close"))
        self.secondary_button.SetName(tr("Close update dialog"))
        buttons.Add(self.primary_button, 0, wx.RIGHT, pad)
        buttons.Add(self.secondary_button, 0)
        outer.Add(buttons, 0, wx.ALIGN_RIGHT | wx.ALL, pad_dialog)
        panel.SetSizer(outer)
        # The dialog's own sizer holds the panel, so laying out the dialog
        # reaches the controls. Without it the panel's sizer ran once, and a
        # control shown later stayed where it was created, at the top left.
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(panel, 1, wx.EXPAND)
        self.SetSizer(root)

        self.primary_button.Bind(wx.EVT_BUTTON, self.on_primary)
        self.secondary_button.Bind(wx.EVT_BUTTON, self.on_secondary)
        self.auto_check.Bind(wx.EVT_CHECKBOX, self.on_auto_check)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        self._show_checking()
        self.CentreOnParent()
        if start_check:
            self._start(self._check_worker)

    def _set_state(
        self,
        message: str,
        *,
        primary: Optional[str],
        secondary: str,
        action: str = "",
        notes: str = "",
        show_progress: bool = False,
    ) -> None:
        self._action = action
        self.status.SetLabel(message)
        self.status.Wrap(self.FromDIP(STATUS_WRAP))
        has_notes = bool(notes)
        self.notes.SetValue(plain_notes(notes))
        self.notes.SetInsertionPoint(0)
        self.notes_label.Show(has_notes)
        self.notes.Show(has_notes)
        self.progress_label.Show(show_progress)
        self.gauge.Show(show_progress)
        self.primary_button.Show(primary is not None)
        if primary is not None:
            self.primary_button.SetLabel(primary)
        self.secondary_button.SetLabel(secondary)
        self._fit_to_state(has_notes)
        target = self.primary_button if primary is not None else self.secondary_button
        target.SetDefault()
        target.SetFocus()
        self.speak(message)

    def _fit_to_state(self, has_notes: bool) -> None:
        """Size the dialog to what it shows and lay the panel out again.

        With notes to read the dialog wants its full size back, if a
        smaller state left it fitted. Without them it fits down to the
        status line, the progress bar when there is one, and the buttons.
        """
        if has_notes:
            full = self.FromDIP(FULL_SIZE)
            size = self.GetSize()
            if size.x < full.x or size.y < full.y:
                self.SetSize(wx.Size(max(size.x, full.x), max(size.y, full.y)))
        else:
            self.Fit()
        self.Layout()
        self.panel.Layout()

    def _show_checking(self) -> None:
        self._set_state(
            tr(
                "Checking for updates. BlindPilot {current_version} is installed.",
                current_version=self.current_version,
            ),
            primary=None,
            secondary=tr("Cancel"),
        )

    def _show_up_to_date(self) -> None:
        self._set_state(
            tr(
                "BlindPilot {current_version} is the latest version.",
                current_version=self.current_version,
            ),
            primary=None,
            secondary=tr("Close"),
        )

    def _show_available(self, release: ReleaseInfo) -> None:
        size = _format_size(release.asset_size)
        source_run = not getattr(sys, "frozen", False)
        if source_run:
            message = tr(
                "BlindPilot {version} is available. You have {current_version}. This copy runs from source, so it cannot replace itself.",
                version=release.version,
                current_version=self.current_version,
            )
            action = OPEN_PAGE
            primary = tr("&Open release page")
            secondary = tr("Close")
        else:
            message = tr(
                "BlindPilot {version} is available. You have {current_version}.",
                version=release.version,
                current_version=self.current_version,
            )
            if size:
                message += " " + tr("The download is {size}.", size=size)
            action = INSTALL
            primary = tr("&Install update")
            secondary = tr("&Not now")
        self._set_state(
            message,
            primary=primary,
            secondary=secondary,
            action=action,
            notes=release.notes or tr("This release published no notes."),
        )

    def _show_downloading(self, release: ReleaseInfo) -> None:
        self.gauge.SetValue(0)
        self._last_announced_percent = -1
        self._set_state(
            tr("Downloading and verifying BlindPilot {version}.", version=release.version),
            primary=None,
            secondary=tr("Cancel"),
            show_progress=True,
        )

    def _show_ready(self, release: ReleaseInfo) -> None:
        self._set_state(
            tr(
                "BlindPilot {version} is downloaded and verified. Choose Restart now to install it; BlindPilot will reopen when installation finishes.",
                version=release.version,
            ),
            primary=tr("&Restart now"),
            secondary=tr("&Later"),
            action=RESTART,
        )

    def _show_error(self, message: str) -> None:
        self._set_state(message, primary=None, secondary=tr("Close"))

    def _start(self, target) -> None:
        self.worker = threading.Thread(target=target, daemon=True)
        self.worker.start()

    def _check_worker(self) -> None:
        try:
            release = fetch_latest_release(self.current_version)
        except UpdateError as exc:
            _call_after(self._check_failed, str(exc))
            return
        except Exception as exc:
            _call_after(self._check_failed, tr("Checking for updates failed: {exc}", exc=exc))
            return
        _call_after(self._check_finished, release)

    def _check_finished(self, release: Optional[ReleaseInfo]) -> None:
        if self._closing:
            return
        if release is None or not release.is_newer_than(self.current_version):
            self._show_up_to_date()
            return
        self.release = release
        self._show_available(release)
        self._continue_automatically()

    def _check_failed(self, message: str) -> None:
        if not self._closing:
            self._show_error(message)

    def _download_worker(self, release: ReleaseInfo) -> None:
        try:
            archive = app_updater.download_update(
                release,
                self.current_version,
                progress=lambda done, total: _call_after(self._on_progress, done, total),
                cancel=self.cancel_event,
            )
        except UpdateCancelled:
            _call_after(self._download_cancelled)
            return
        except UpdateError as exc:
            _call_after(self._download_failed, str(exc))
            return
        except Exception as exc:
            _call_after(
                self._download_failed, tr("The update could not be prepared: {exc}", exc=exc)
            )
            return
        _call_after(self._download_finished, archive)

    def _on_progress(self, done: int, total: int) -> None:
        if self._closing:
            return
        if total <= 0:
            self.gauge.Pulse()
            return
        percent = min(100, int(done * 100 / total))
        self.gauge.SetValue(percent)
        step = percent - (percent % ANNOUNCE_EVERY_PERCENT)
        if step > self._last_announced_percent:
            self._last_announced_percent = step
            self.speak(tr("{step} percent", step=step))

    def _download_cancelled(self) -> None:
        if not self._closing:
            self._show_error(tr("The update was cancelled. Nothing was changed."))

    def _download_failed(self, message: str) -> None:
        if not self._closing:
            self._show_error(message)

    def _download_finished(self, archive: Path) -> None:
        if self._closing:
            archive.unlink(missing_ok=True)
            return
        self.archive = archive
        self.gauge.SetValue(100)
        if self.release is not None:
            self._show_ready(self.release)
            self._continue_automatically()

    def on_auto_check(self, event: wx.CommandEvent) -> None:
        if self.on_auto_install is not None:
            self.on_auto_install(self.auto_check.GetValue())
        self._continue_automatically()

    def _continue_automatically(self) -> None:
        """With the box ticked, press the waiting Install or Restart button."""
        if (
            self.auto_check.GetValue()
            and self.primary_button.IsShown()
            and getattr(sys, "frozen", False)
        ):
            self._primary_action()

    def on_primary(self, event: wx.CommandEvent) -> None:
        self._primary_action()

    def _primary_action(self) -> None:
        if self._action == OPEN_PAGE and self.release is not None:
            wx.LaunchDefaultBrowser(self.release.page_url)
            return
        if self._action == INSTALL and self.release is not None:
            self.cancel_event.clear()
            self._show_downloading(self.release)
            self._start(lambda: self._download_worker(self.release))
            return
        if self._action == RESTART:
            self._install_and_restart()

    def _install_and_restart(self) -> None:
        if self.archive is None:
            self._show_error(tr("The update is not ready. Check for updates again."))
            return
        if self.confirm_install is not None and not self.confirm_install():
            self.speak(tr("Update not installed yet. Choose Restart now when you are ready."))
            return
        self._installing = True
        self._set_state(
            tr("Installing the update. BlindPilot will close, and reopen shortly."),
            primary=None,
            secondary=tr("Close"),
        )
        archive = self.archive
        self._start(lambda: self._install_worker(archive))

    def _install_worker(self, archive: Path) -> None:
        # Off the GUI thread: it waits for the helper to answer, and on Linux
        # for the password prompt.
        try:
            app_updater.schedule_install(archive)
        except Exception as exc:
            _call_after(self._install_failed, str(exc))
            return
        _call_after(self._install_scheduled)

    def _install_failed(self, message: str) -> None:
        self._installing = False
        self._show_error(message)

    def _install_scheduled(self) -> None:
        self._installing = False
        self.restart_pending = True
        self.archive = None
        self.EndModal(wx.ID_OK)

    def on_secondary(self, event: wx.CommandEvent) -> None:
        self.Close()

    def on_close(self, event: wx.CloseEvent) -> None:
        if self._installing:
            # The helper already has the download, and closes BlindPilot itself.
            self.speak(tr("The update is being installed. Please wait."))
            event.Veto()
            return
        self._closing = True
        self.cancel_event.set()
        if self.archive is not None:
            self.archive.unlink(missing_ok=True)
            self.archive = None
        if self.IsModal():
            self.EndModal(wx.ID_OK if self.restart_pending else wx.ID_CANCEL)
        else:
            event.Skip()


def _format_size(size_bytes: int) -> str:
    if size_bytes <= 0:
        return ""
    megabytes = size_bytes / (1024 * 1024)
    if megabytes >= 1:
        return f"{megabytes:.1f} MB"
    return f"{max(1, size_bytes // 1024)} KB"
