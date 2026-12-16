"""The microphone and global modifiers are opt-in and stop with the owning window."""

import io
import threading
from queue import Queue
from types import SimpleNamespace

import pytest

import voice_input as voice


@pytest.mark.parametrize("held, expected", [(False, "once"), (True, "locked")])
def test_only_two_matching_taps_trigger_dictation(held, expected):
    taps = voice._Taps()
    for index, down in enumerate((True, False, True, False)):
        result = taps.update(10 + index / 10, down, held, index)
        assert result == (expected if index == 3 else "")


def test_shortcuts_long_presses_and_mixed_modifiers_do_not_open_the_mic():
    taps = voice._Taps()
    for stamp, (when, down, other) in enumerate(
        [
            (1, True, False),
            (1.1, True, False),  # Another input event while Control is down.
            (1.2, False, False),
            (1.3, True, False),
            (1.4, False, False),
            (1.5, True, True),
            (1.6, False, True),
            (1.7, True, True),
            (2.1, False, True),
        ]
    ):
        assert not taps.update(when, down, other, stamp)


def _engine():
    heard, status = [], []
    posted = Queue()
    engine = voice.VoiceInput(
        lambda *args: heard.append(args),
        status.append,
        lambda _: pytest.fail("Unexpected hotkey"),
        post=lambda callback, *args: posted.put((callback, args)),
    )
    return engine, heard, status, posted


def test_wake_accepts_one_message_per_wake_and_never_forwards_stop(monkeypatch):
    clock = SimpleNamespace(monotonic=lambda: 1.0)
    monkeypatch.setattr(voice, "time", clock)
    engine, heard, status, _ = _engine()
    engine.mode = "wake"
    engine._session = token = voice._Session()

    def hear(text):
        engine._receive(token, "text:" + text)

    hear("Ignore this")
    hear("Hey BlindPilot, what time is it?")
    hear("Hey Blind Pilot.")
    hear("Second question")
    hear("Ignore this too")
    hear("Hey BlindPilot")
    clock.monotonic = lambda: 12.0
    hear("Too late")
    hear("Stop listening.")
    hear("Hey BlindPilot, another question")
    assert heard == [("what time is it?", "wake"), ("Second question", "wake")]
    assert status[-1] == "Voice input off."
    assert not engine.mode


def test_one_shot_posts_to_gui_thread_and_closes_before_delivery(monkeypatch):
    engine, heard, status, posted = _engine()
    monkeypatch.setattr(voice, "sys", SimpleNamespace(platform="win32"))
    proc = SimpleNamespace(stdout=io.StringIO("ready\ntext:Héllo\n"), kill=lambda: None)

    def recognize(continuous):
        assert not continuous
        assert threading.current_thread() is not threading.main_thread()
        return proc

    monkeypatch.setattr(voice, "_recognizer", recognize)
    engine.start("once")
    for _ in range(2):
        callback, args = posted.get(timeout=5)
        callback(*args)
    assert heard == [("Héllo", "once")]
    assert status == ["Listening."]
    assert not engine.mode


def test_close_discards_queued_speech_and_cancels_blocked_read(monkeypatch):
    engine, heard, status, posted = _engine()
    monkeypatch.setattr(voice, "sys", SimpleNamespace(platform="win32"))
    killed, closed = threading.Event(), threading.Event()

    class Pipe:
        def __iter__(self):
            yield "text:queued"
            assert killed.wait(5)

        def close(self):
            closed.set()

    proc = SimpleNamespace(stdout=Pipe(), kill=killed.set)
    monkeypatch.setattr(voice, "_recognizer", lambda continuous: proc)
    engine.start("locked")
    callback, args = posted.get(timeout=5)
    engine.close()
    callback(*args)
    assert closed.wait(5)
    assert not heard and not status and not engine.mode


def test_recognizer_failure_releases_the_hotkey_for_retry(monkeypatch):
    engine, heard, status, posted = _engine()
    monkeypatch.setattr(voice, "sys", SimpleNamespace(platform="win32"))

    def missing(continuous):
        raise FileNotFoundError()

    monkeypatch.setattr(voice, "_recognizer", missing)
    engine.start("once")
    callback, args = posted.get(timeout=5)
    callback(*args)
    assert not heard and not engine.mode
    assert "PowerShell" in status[0]


def test_busy_global_chord_releases_partial_registration_and_reports_conflict(monkeypatch):
    engine, heard, status, posted = _engine()
    monkeypatch.setattr(voice, "sys", SimpleNamespace(platform="win32"))
    released = threading.Event()
    user = SimpleNamespace(
        RegisterHotKey=lambda hwnd, key, flags, vk: key == 1,
        UnregisterHotKey=lambda hwnd, key: released.set() if key == 1 else None,
    )
    monkeypatch.setattr(voice, "ctypes", SimpleNamespace(windll=SimpleNamespace(user32=user)))
    engine.set_hotkeys(True, "chord")
    callback, args = posted.get(timeout=5)
    callback(*args)
    assert released.wait(5)
    assert "unavailable" in status[0]
    assert not heard and not engine.mode
    engine.close()
