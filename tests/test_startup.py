"""Regression tests for non-interactive startup checks."""

from __future__ import annotations

import pytest
import os


@pytest.fixture(autouse=True)
def _startup_state_does_not_leak(monkeypatch):
    """Keep process-wide startup flags and language local to each test."""
    import blindpilot_app
    import localization

    monkeypatch.setattr(blindpilot_app, "_STARTUP_CHECK", False)
    monkeypatch.setattr(localization, "_catalog", {})
    monkeypatch.setenv("BLINDPILOT_LANGUAGE", "en")


def test_linux_announcements_are_sent_to_orca_without_moving_focus(monkeypatch):
    import blindpilot_app

    spoken: list[str] = []
    monkeypatch.setattr(blindpilot_app.platform, "system", lambda: "Linux")
    monkeypatch.setattr(blindpilot_app, "_SPEAKER", None)
    monkeypatch.setattr(blindpilot_app, "_linux_announce", lambda text: spoken.append(text) is None)

    blindpilot_app.announce("Agent response received")

    assert spoken == ["Agent response received"]


def test_linux_announcement_from_worker_is_queued_on_the_gui_thread(monkeypatch):
    import blindpilot_app

    queued: list[tuple] = []
    monkeypatch.setattr(blindpilot_app.wx, "GetApp", lambda: object())
    monkeypatch.setattr(blindpilot_app.wx, "IsMainThread", lambda: False)
    monkeypatch.setattr(blindpilot_app.wx, "CallAfter", lambda *args: queued.append(args))
    monkeypatch.setattr(
        blindpilot_app,
        "_linux_native_announce",
        lambda _text: (_ for _ in ()).throw(AssertionError("called off the GUI thread")),
    )

    assert blindpilot_app._linux_announce("Finished") is True
    assert queued == [(blindpilot_app._linux_announce, "Finished")]


def test_a_second_linux_announcement_waits_for_the_first(monkeypatch):
    """Orca drops announcements that arrive while it is taking in the last
    one. Heard live in WSL: the answer to "Looking for the last
    conversation." never reached Orca because it followed milliseconds
    later. The second announcement is held for its turn, then sent."""
    import blindpilot_app

    spoken: list[str] = []
    scheduled: list[tuple] = []
    monkeypatch.setattr(blindpilot_app.wx, "GetApp", lambda: object())
    monkeypatch.setattr(blindpilot_app.wx, "IsMainThread", lambda: True)
    monkeypatch.setattr(blindpilot_app.wx, "CallLater", lambda *args: scheduled.append(args))
    monkeypatch.setattr(
        blindpilot_app, "_linux_native_announce", lambda text: spoken.append(text) or True
    )
    monkeypatch.setattr(
        blindpilot_app, "_linux_announce_next", blindpilot_app.time.monotonic() + 60
    )

    assert blindpilot_app._linux_announce("No conversation to continue.") is True
    assert spoken == []
    [(delay, due, text)] = scheduled
    assert 59_000 < delay <= 60_000
    assert due is blindpilot_app._linux_announce_due
    assert text == "No conversation to continue."

    due(text)
    assert spoken == ["No conversation to continue."]


def test_gui_startup_smoke_skips_first_run_wizard(monkeypatch):
    import blindpilot_app

    events: list[object] = []

    class FakeApp:
        def MainLoop(self) -> None:
            events.append("main-loop")

        def SetAppName(self, name: str) -> None:
            events.append(("app-name", name))

        def SetAppDisplayName(self, name: str) -> None:
            events.append(("app-display-name", name))

    class FakeFrame:
        def __init__(self, *, initial_cwd: str) -> None:
            events.append(("frame", initial_cwd))

        def Show(self) -> None:
            events.append("show")

        def Layout(self) -> None:
            events.append("layout")

        def Raise(self) -> None:
            events.append("raise")

        def Close(self) -> None:
            events.append("close")

    def fail_if_wizard_opens(*_args, **_kwargs):
        raise AssertionError("the first-run wizard opened during a GUI smoke test")

    saved: list[dict] = []
    monkeypatch.setattr(blindpilot_app.sys, "argv", ["blind_pilot.py", "--startup-gui-smoke"])
    monkeypatch.setattr(blindpilot_app, "_load_config", dict)
    # Startup moves an old config onto full auto, and that writes. Without this
    # the test would write to the config of whoever ran it.
    monkeypatch.setattr(blindpilot_app, "_save_config", lambda cfg: saved.append(dict(cfg)))
    monkeypatch.setattr(blindpilot_app, "SetupWizard", fail_if_wizard_opens)
    monkeypatch.setattr(blindpilot_app, "MainFrame", FakeFrame)
    monkeypatch.setattr(blindpilot_app, "_bring_to_front", lambda: events.append("front"))
    monkeypatch.setattr(blindpilot_app.wx, "App", lambda _redirect: FakeApp())

    def call_later(delay: int, callback) -> None:
        events.append(("later", delay))
        callback()

    monkeypatch.setattr(blindpilot_app.wx, "CallLater", call_later)

    assert blindpilot_app.main() == 0
    assert ("later", 1500) in events
    assert "close" in events
    assert "main-loop" in events
    # Every backend starts fully automatic, including on an upgrade.
    assert saved and saved[0]["permission_mode"] == "bypassPermissions"


def test_nothing_started_inherits_a_path_into_the_install_folder(monkeypatch, tmp_path):
    """A child that can find our libraries will hold them open past our exit.

    PyInstaller's pywin32 hook puts the packaged DLL folder on PATH, and every
    process BlindPilot starts inherits it. Those processes go on loading the
    Visual C++ runtime and pythoncom out of the install folder long after
    BlindPilot has closed, and the installer then refuses to replace files that
    are in use — the update that reported nothing but "code 5".
    """
    import blindpilot_app
    import install_path

    bundle = tmp_path / "BlindPilot" / "_internal"
    (bundle / "pywin32_system32").mkdir(parents=True)
    unrelated = tmp_path / "elsewhere"
    unrelated.mkdir()
    polluted = os.pathsep.join(
        [
            str(bundle / "pywin32_system32"),
            str(unrelated),
            str(bundle),
        ]
    )

    monkeypatch.setattr(blindpilot_app.sys, "frozen", True, raising=False)
    monkeypatch.setattr(blindpilot_app.sys, "_MEIPASS", str(bundle), raising=False)
    monkeypatch.setenv("PATH", polluted)

    install_path.keep_bundle_off_child_path()

    assert os.environ["PATH"] == str(unrelated)


def test_a_path_outside_the_install_folder_is_left_alone(monkeypatch, tmp_path):
    import blindpilot_app
    import install_path

    bundle = tmp_path / "BlindPilot" / "_internal"
    bundle.mkdir(parents=True)
    # A sibling whose name merely starts with the bundle's is a different
    # folder, and stripping it would break whatever put it there.
    neighbour = tmp_path / "BlindPilot" / "_internal-tools"
    neighbour.mkdir()
    kept = os.pathsep.join([str(neighbour), str(tmp_path)])

    monkeypatch.setattr(blindpilot_app.sys, "frozen", True, raising=False)
    monkeypatch.setattr(blindpilot_app.sys, "_MEIPASS", str(bundle), raising=False)
    monkeypatch.setenv("PATH", kept)

    install_path.keep_bundle_off_child_path()

    assert os.environ["PATH"] == kept


def test_running_from_source_never_touches_the_path(monkeypatch):
    import blindpilot_app
    import install_path

    monkeypatch.delattr(blindpilot_app.sys, "frozen", raising=False)
    monkeypatch.setenv("PATH", "/one/place")

    install_path.keep_bundle_off_child_path()

    assert os.environ["PATH"] == "/one/place"


def test_a_startup_check_does_not_take_focus_from_whoever_is_working(monkeypatch):
    """An automated check must not pull a screen reader off what it was reading.

    The smoke test ran the whole show-and-raise path a real launch runs, then
    closed a second and a half later. `Show` is the point of the check: it is
    what forces the native controls and the layout to be built. `Raise` and
    `_bring_to_front` only ask the window manager for attention, which verifies
    nothing and, on the machine of somebody running the checks, moves them out
    of whatever they were doing.
    """
    import blindpilot_app

    events: list[object] = []

    class FakeApp:
        def MainLoop(self) -> None:
            events.append("main-loop")

        def SetAppName(self, name: str) -> None:
            events.append(("app-name", name))

        def SetAppDisplayName(self, name: str) -> None:
            events.append(("app-display-name", name))

    class FakeFrame:
        def __init__(self, *, initial_cwd: str) -> None:
            pass

        def Show(self) -> None:
            events.append("show")

        def Layout(self) -> None:
            events.append("layout")

        def Raise(self) -> None:
            events.append("raise")

        def Close(self) -> None:
            events.append("close")

    monkeypatch.setattr(blindpilot_app.sys, "argv", ["blind_pilot.py", "--startup-gui-smoke"])
    monkeypatch.setattr(blindpilot_app, "_load_config", dict)
    monkeypatch.setattr(blindpilot_app, "_save_config", lambda _cfg: None)
    monkeypatch.setattr(blindpilot_app, "MainFrame", FakeFrame)
    monkeypatch.setattr(blindpilot_app, "_bring_to_front", lambda: events.append("front"))
    monkeypatch.setattr(blindpilot_app.wx, "App", lambda _redirect: FakeApp())
    monkeypatch.setattr(blindpilot_app.wx, "CallLater", lambda _delay, callback: callback())

    assert blindpilot_app.main() == 0

    # Built and laid out, which is what the check is for, and never displayed.
    assert "layout" in events
    assert "show" not in events, "a startup check put a window on screen"
    assert "raise" not in events, "a startup check asked for the foreground"
    assert "front" not in events, "a startup check pulled itself in front"


def test_the_configured_appearance_is_applied_before_any_window_exists(monkeypatch):
    """Dark or light is decided once, on the App, before the frame is built.

    wxWidgets only honours SetAppearance before the first window exists, so
    it has to run between wx.App() and MainFrame(). A wxPython too old to
    have it is skipped, not crashed on.
    """
    import blindpilot_app

    events: list[object] = []
    if not hasattr(blindpilot_app.wx.App, "Appearance"):
        pytest.skip("this wxPython has no appearance API")
    appearance_enum = blindpilot_app.wx.App.Appearance
    result_enum = blindpilot_app.wx.App.AppearanceResult

    class FakeApp:
        # main() reads the enums off wx.App, which this stands in for.
        Appearance = appearance_enum
        AppearanceResult = result_enum

        def __init__(self, _redirect: bool) -> None:
            pass

        def MainLoop(self) -> None:
            events.append("main-loop")

        def SetAppName(self, name: str) -> None:
            pass

        def SetAppDisplayName(self, name: str) -> None:
            pass

        def SetAppearance(self, appearance) -> object:
            events.append(("appearance", appearance))
            return result_enum.Ok

    class FakeFrame:
        def __init__(self, *, initial_cwd: str) -> None:
            events.append("frame")

        def Show(self) -> None:
            pass

        def Layout(self) -> None:
            pass

        def Raise(self) -> None:
            pass

        def Close(self) -> None:
            pass

    monkeypatch.setattr(blindpilot_app.sys, "argv", ["blind_pilot.py", "--startup-gui-smoke"])
    monkeypatch.setattr(blindpilot_app, "_load_config", lambda: {"appearance": "dark"})
    monkeypatch.setattr(blindpilot_app, "_save_config", lambda cfg: None)
    monkeypatch.setattr(blindpilot_app, "MainFrame", FakeFrame)
    monkeypatch.setattr(blindpilot_app, "_bring_to_front", lambda: None)
    monkeypatch.setattr(blindpilot_app.wx, "App", FakeApp)
    monkeypatch.setattr(blindpilot_app.wx, "CallLater", lambda _delay, callback: callback())

    assert blindpilot_app.main() == 0
    assert ("appearance", appearance_enum.Dark) in events
    assert events.index(("appearance", appearance_enum.Dark)) < events.index("frame")


def test_windows_reports_denied_foreground_request(monkeypatch):
    import ctypes
    from types import SimpleNamespace

    import blindpilot_app as app

    user32 = SimpleNamespace(
        FindWindowW=lambda *_: 123,
        IsIconic=lambda hwnd: False,
        SetForegroundWindow=lambda hwnd: 0,
    )
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)
    monkeypatch.setattr(app.platform, "system", lambda: "Windows")
    assert not app._raise_running_copy()
    user32.SetForegroundWindow = lambda hwnd: 1
    assert app._raise_running_copy()


def test_background_launch_cue_only_for_a_live_inactive_app(monkeypatch):
    import blindpilot_app as app

    heard = []
    monkeypatch.setattr(app, "announce", heard.append)
    monkeypatch.setattr(app.wx, "GetActiveWindow", lambda: active)
    active = object()
    app._announce_background_launch(active)
    active = None
    app._announce_background_launch(None)
    assert not heard
    app._announce_background_launch(object())
    assert len(heard) == 1 and "Alt+Tab" in heard[0]
