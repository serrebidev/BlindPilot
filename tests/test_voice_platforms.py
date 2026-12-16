"""Voice input and the desktop portals on macOS and Linux, with stand-ins.

Driven live: the Linux engine downloaded its model through `download_model`
and turned the model's sample recording into the right sentence under WSL.
The macOS engine and shortcuts were driven in a built BlindPilot.app.
"""

import threading
from queue import Queue
from types import SimpleNamespace

import pytest

import portal
import voice_input as voice


def _engine():
    heard, status, keys = [], [], []
    posted = Queue()
    engine = voice.VoiceInput(
        lambda *args: heard.append(args),
        status.append,
        keys.append,
        post=lambda callback, *args: posted.put((callback, args)),
    )
    return engine, status, keys, posted


@pytest.mark.parametrize(
    "platform, chord, count",
    [("win32", "Ctrl+Alt+V", 4), ("darwin", "Ctrl+Command+V", 4), ("linux", "Ctrl+Alt+V", 2)],
)
def test_each_platform_offers_the_shortcuts_it_can_honour(monkeypatch, platform, chord, count):
    monkeypatch.setattr(voice, "sys", SimpleNamespace(platform=platform))
    choices = voice.shortcut_choices()
    assert len(choices) == count
    assert choices[0] == ("", "Off") and choices[-1] == ("chord", chord)


def test_linux_explains_that_double_taps_need_another_system(monkeypatch):
    monkeypatch.setattr(voice, "sys", SimpleNamespace(platform="linux"))
    engine, status, keys, posted = _engine()
    engine.set_hotkeys(True, "control")
    callback, args = posted.get(timeout=5)
    callback(*args)
    assert "Choose Ctrl+Alt+V" in status[0] and not keys


def test_linux_chord_comes_from_the_portal_and_stops_with_the_window(monkeypatch):
    monkeypatch.setattr(voice, "sys", SimpleNamespace(platform="linux"))
    stopped = threading.Event()

    def watch(cancel, shortcuts, notify):
        assert set(shortcuts) == {"once", "locked"}
        notify("locked", "")
        cancel.wait(5)
        stopped.set()

    monkeypatch.setattr(portal, "watch_shortcuts", watch)
    engine, status, keys, posted = _engine()
    engine.set_hotkeys(True, "chord")
    callback, args = posted.get(timeout=5)
    callback(*args)
    assert keys == ["locked"] and not status
    engine.close()
    assert stopped.wait(5)


def test_the_speech_model_is_needed_only_on_linux_until_its_files_exist(monkeypatch, tmp_path):
    monkeypatch.setattr(voice, "model_dir", lambda: tmp_path)
    monkeypatch.setattr(voice, "sys", SimpleNamespace(platform="darwin"))
    assert not voice.needs_model()
    monkeypatch.setattr(voice, "sys", SimpleNamespace(platform="linux"))
    assert voice.needs_model()
    for name in voice._MODEL_FILES:
        (tmp_path / name).write_text("x")
    assert not voice.needs_model()


def test_the_first_installed_recorder_is_used(monkeypatch):
    monkeypatch.setattr(voice.shutil, "which", lambda name: name if name != "pw-record" else None)
    assert voice._recorder()[0] == "parec"
    monkeypatch.setattr(voice.shutil, "which", lambda name: None)
    assert voice._recorder() == []


def test_capitals_from_the_model_read_as_a_sentence():
    assert voice._sentence(SimpleNamespace(text="HEY BLIND PILOT")) == "Hey blind pilot"
    assert voice._sentence("Already Mixed") == "Already Mixed"


def test_stopping_an_engine_ends_its_lines_and_its_thread():
    finished = threading.Event()

    class Waiting(voice._Engine):
        def run(self):
            self.stdout.put("ready")
            self.cancel.wait(5)
            finished.set()

    engine = Waiting(continuous=True)
    lines = iter(engine.stdout)
    assert next(lines) == "ready"
    engine.kill()
    assert list(lines) == []
    assert finished.wait(5)


class FakePortal:
    """Session handle, one bind, then two activations: one for another app's session."""

    def __init__(self):
        self.calls = []
        self.closed = False
        messages = [
            SimpleNamespace(body=("/other", "once", 1, {})),
            SimpleNamespace(body=("/mine", "once", 2, {})),
        ]

        class Conn:
            def filter(self, rule, bufsize=1):
                class Handle:
                    def __enter__(self):
                        return "queue"

                    def __exit__(self, *exc):
                        return False

                return Handle()

            def recv_until_filtered(self, queue, timeout=None):
                if messages:
                    return messages.pop(0)
                raise TimeoutError

        self.conn = Conn()

    def request(self, interface, method, signature, body, timeout=120):
        self.calls.append(method)
        return {"session_handle": "/mine"} if method == "CreateSession" else {}

    def _match(self, **rule):
        return rule

    def close(self):
        self.closed = True


def test_portal_reports_only_its_own_session_and_closes_it(monkeypatch):
    fake = FakePortal()
    closed = []
    monkeypatch.setattr(portal, "_Portal", lambda: fake)
    monkeypatch.setattr(portal, "_close_session", lambda _portal, handle: closed.append(handle))
    cancel = threading.Event()
    seen = []

    def notify(key, message):
        seen.append((key, message))
        cancel.set()

    portal.watch_shortcuts(cancel, {"once": ("Dictate", "CTRL+ALT+v")}, notify)
    assert fake.calls == ["CreateSession", "BindShortcuts"]
    assert seen == [("once", "")]
    assert closed == ["/mine"] and fake.closed


def test_portal_failure_is_reported_once_in_words(monkeypatch):
    def missing():
        raise portal.PortalError("The desktop session bus is not running.")

    monkeypatch.setattr(portal, "_Portal", missing)
    seen = []
    portal.watch_shortcuts(
        threading.Event(), {"once": ("Dictate", "CTRL+ALT+v")}, lambda *a: seen.append(a)
    )
    assert seen == [(None, "The desktop session bus is not running.")]


@pytest.mark.parametrize(
    "platform, name", [("win32", "Windows"), ("darwin", "macOS"), ("linux", "Sherpa-onnx")]
)
def test_the_settings_name_the_recognizer_this_platform_uses(monkeypatch, platform, name):
    monkeypatch.setattr(voice, "sys", SimpleNamespace(platform=platform))
    assert voice.recognizer_name() == name


def test_mac_chord_is_ctrl_command_v_because_voiceover_keeps_ctrl_option(monkeypatch):
    import sys as real_sys

    import computer_use_mac

    handlers = []

    class Event:
        def __init__(self, flags, key="v"):
            self.flags, self.key = flags, key

        def type(self):
            return voice._MAC_KEY_DOWN

        def isARepeat(self):
            return False

        def modifierFlags(self):
            return self.flags

        def charactersIgnoringModifiers(self):
            return self.key

    class NSEvent:
        @staticmethod
        def addGlobalMonitorForEventsMatchingMask_handler_(mask, handler):
            handlers.append(handler)
            return handler

        addLocalMonitorForEventsMatchingMask_handler_ = (
            addGlobalMonitorForEventsMatchingMask_handler_
        )

        @staticmethod
        def removeMonitor_(monitor):
            handlers.remove(monitor)

    monkeypatch.setitem(real_sys.modules, "AppKit", SimpleNamespace(NSEvent=NSEvent))
    monkeypatch.setattr(computer_use_mac, "_trusted", lambda: True)
    heard = []
    remove = voice._mac_monitors("chord", lambda mode, message: heard.append(mode))
    control, command = voice._MAC_CONTROL, voice._MAC_COMMAND
    handlers[0](Event(control | voice._MAC_OPTION))
    handlers[0](Event(control | command, "c"))
    handlers[0](Event(control | command))
    handlers[1](Event(control | command | voice._MAC_SHIFT))
    assert heard == ["once", "locked"]
    remove()
    assert handlers == []


def test_linux_without_the_portal_says_the_shortcut_is_unavailable(monkeypatch):
    monkeypatch.setattr(voice, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(
        portal,
        "watch_shortcuts",
        lambda cancel, shortcuts, notify: notify(
            None, "The desktop has no GlobalShortcuts portal."
        ),
    )
    engine, status, keys, posted = _engine()
    engine.set_hotkeys(True, "chord")
    callback, args = posted.get(timeout=5)
    callback(*args)
    assert status == [
        "Ctrl+Alt+V is unavailable. The desktop has no GlobalShortcuts portal. "
        "Open Voice Input to start listening."
    ]
    engine.close()
