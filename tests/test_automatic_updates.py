"""Updates that install themselves, from the checkbox to the restart."""

from __future__ import annotations

import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
import wx

import app_updater
import blindpilot_app as app
import update_dialog
from app_updater import ReleaseInfo, UpdateError
from update_dialog import UpdateDialog


def _release() -> ReleaseInfo:
    return ReleaseInfo("9.0.0", "v9.0.0", "", "Notes.", "", "a.zip", "", 1024, "0" * 64)


class _Thread:
    """Runs the work where it is started, so a test sees the finished chain."""

    def __init__(self, target, daemon=None):
        self.start = target


@pytest.fixture
def dialog(monkeypatch, tmp_path):
    wx_app = wx.GetApp() or wx.App(False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(update_dialog, "_call_after", lambda callback, *args: callback(*args))
    monkeypatch.setattr(update_dialog.threading, "Thread", _Thread)
    archive = tmp_path / "update.zip"
    archive.touch()
    monkeypatch.setattr(app_updater, "download_update", lambda *_a, **_k: archive)
    installed: list[Path] = []
    monkeypatch.setattr(app_updater, "schedule_install", installed.append)
    made = []

    def make(auto):
        saved: list[bool] = []
        made.append(
            UpdateDialog(
                None,
                "1.0.0",
                lambda _text: None,
                start_check=False,
                auto_install=auto,
                on_auto_install=saved.append,
            )
        )
        monkeypatch.setattr(made[-1], "EndModal", lambda _code: None)
        return made[-1], saved, installed

    yield make
    for window in made:
        window.Destroy()
    wx_app.ProcessPendingEvents()


def test_with_the_box_ticked_a_found_update_installs_without_a_button(dialog):
    window, _saved, installed = dialog(True)
    window._check_finished(_release())
    assert len(installed) == 1
    assert window.restart_pending


def test_without_the_box_nothing_is_downloaded_until_install_is_pressed(dialog):
    window, _saved, installed = dialog(False)
    window._check_finished(_release())
    assert not installed
    assert window.primary_button.GetLabel() == "&Install update"


def test_ticking_the_box_is_saved_and_installs_the_update_on_screen(dialog):
    window, saved, installed = dialog(False)
    window._check_finished(_release())
    window.auto_check.SetValue(True)
    window.on_auto_check(wx.CommandEvent())
    assert saved == [True]
    assert len(installed) == 1


def test_a_refused_install_is_shown_and_keeps_blindpilot_open(dialog, monkeypatch):
    window, _saved, _installed = dialog(True)

    def refuse(_archive):
        raise UpdateError("Windows did not let it run.")

    monkeypatch.setattr(app_updater, "schedule_install", refuse)
    window._check_finished(_release())
    assert not window.restart_pending
    assert window.status.GetLabel().replace("\n", " ") == "Windows did not let it run."


class _Frame:
    _install_automatically = app.MainFrame._install_automatically
    _install_when_free = app.MainFrame._install_when_free
    _automatic_update_failed = app.MainFrame._automatic_update_failed
    automatic_install_enabled = app.MainFrame.automatic_install_enabled
    automatic_update_check_enabled = app.MainFrame.automatic_update_check_enabled
    _close_for_update = app.MainFrame._close_for_update

    def __init__(self):
        self.said: list[str] = []
        self.busy = False
        self.closed = False

    def _in_use(self):
        return self.busy

    def _say_update(self, message):
        self.said.append(message)

    def Close(self, force):
        self.closed = force


@pytest.fixture
def world(monkeypatch, tmp_path):
    archive = tmp_path / "update.zip"
    archive.touch()
    config = {"install_updates_automatically": True}
    state = SimpleNamespace(config=config, archive=archive, installed=[], later=[], frame=_Frame())
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(app, "_load_config", lambda: dict(config))
    monkeypatch.setattr(app, "_save_config", lambda cfg: config.update(cfg) or True)
    monkeypatch.setattr(app, "_call_after_alive", lambda callback, *args: callback(*args))
    monkeypatch.setattr(app_updater, "download_update", lambda *_a, **_k: archive)
    monkeypatch.setattr(app_updater, "schedule_install", state.installed.append)
    monkeypatch.setattr(app.wx, "CallLater", lambda _ms, *call: state.later.append(call))
    monkeypatch.setattr(app, "threading", SimpleNamespace(Thread=_Thread, Event=threading.Event))
    return state


def test_an_update_found_at_startup_installs_itself(world):
    app.MainFrame._on_update_checked(world.frame, _release())
    assert world.installed == [world.archive]
    assert world.frame.closed is True


def test_the_same_version_is_never_tried_twice(world):
    """A failed update reopens BlindPilot, which checks again: an endless loop."""
    app.MainFrame._on_update_checked(world.frame, _release())
    app.MainFrame._on_update_checked(world.frame, _release())
    assert len(world.installed) == 1
    assert "Open Help, Check for Updates" in world.frame.said[-1]


def test_a_running_task_is_waited_for_and_said_once(world):
    world.frame.busy = True
    app.MainFrame._on_update_checked(world.frame, _release())
    callback, *args = world.later.pop()
    callback(*args)
    assert not world.installed
    assert sum("installs as soon as" in text for text in world.frame.said) == 1

    world.frame.busy = False
    callback, *args = world.later.pop()
    callback(*args)
    assert world.installed == [world.archive]


@pytest.mark.parametrize("key", ["install_updates_automatically", "check_for_updates_at_startup"])
def test_turning_the_setting_off_stops_a_waiting_update(world, key):
    world.config[key] = False
    app.MainFrame._install_when_free(world.frame, _release(), world.archive)
    assert not world.installed
    assert not world.archive.exists()


def test_a_refused_automatic_install_leaves_blindpilot_open(world, monkeypatch):
    def refuse(_archive):
        raise UpdateError("The password prompt was cancelled.")

    monkeypatch.setattr(app_updater, "schedule_install", refuse)
    app.MainFrame._on_update_checked(world.frame, _release())
    assert world.frame.closed is False
    assert "password prompt was cancelled" in world.frame.said[-1]


def _panel(worker=None, session="", text=""):
    return SimpleNamespace(
        _worker=worker, _session_id=session, prompt=SimpleNamespace(GetValue=lambda: text)
    )


@pytest.mark.parametrize(
    ("panel", "busy"),
    [
        (_panel(), False),
        (_panel(worker=object()), True),
        (_panel(session="abc"), False),
        (_panel(text="half a thought"), True),
    ],
)
def test_what_counts_as_in_use(monkeypatch, panel, busy):
    monkeypatch.setattr(app.wx, "GetTopLevelWindows", list)
    frame = SimpleNamespace(_session_panels=lambda: [panel])
    assert app.MainFrame._in_use(frame) is busy


@pytest.mark.parametrize(("ticked", "delay"), [(True, 1), (False, 5000)])
def test_with_the_box_ticked_the_startup_check_does_not_wait(world, ticked, delay):
    world.config["install_updates_automatically"] = ticked
    assert app.MainFrame.startup_update_delay(world.frame) == delay


def test_ticking_the_box_also_turns_the_startup_check_on(world):
    world.config.update(install_updates_automatically=False, check_for_updates_at_startup=False)
    checked = []
    frame = SimpleNamespace(_automatic_updates_item=SimpleNamespace(Check=checked.append))
    app.MainFrame._set_automatic_install(frame, True)
    assert world.config["install_updates_automatically"] is True
    assert world.config["check_for_updates_at_startup"] is True
    assert checked == [True]
