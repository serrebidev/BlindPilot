"""The announcement worker has to initialize COM before it builds a speaker.

BlindPilot's Windows announcements are delivered by one worker thread, and
the speaker (accessible_output2's Auto) is built lazily on that thread. The
outputs that speak through COM (JAWS, SAPI, Window-Eyes) can only be created
on a COM-initialized thread; win32com papers over the omission only for
whichever thread creates a dispatch object first in the process. So Auto's
scan quietly dropped every COM output, and a JAWS user heard no live
announcements at all, while an NVDA user heard everything: NVDA's controller
client is a plain DLL and never needed COM. Measured on a real Windows box
with SAPI5 as the canary: it constructs on the main thread and on a
COM-initialized worker thread, and fails with OutputError on a bare one.

The worker therefore initializes COM first, on its own thread, before the
first line is spoken. A failure to initialize (pywin32 missing, COM already
initialized another way) must not stop the queue, because the DLL-based
outputs do not need COM.
"""

from __future__ import annotations

import queue
import sys
import threading
import types

import blindpilot_app as app


class _StopWorker(Exception):
    """Ends the worker loop in a test, the way process exit ends it live."""


class _OneLineQueue:
    """A queue stand-in: one message, then the worker is told to stop."""

    def __init__(self, text: str):
        self._items: queue.Queue[str] = queue.Queue()
        self._items.put(text)

    def get(self) -> str:
        if self._items.empty():
            raise _StopWorker
        return self._items.get()

    def task_done(self) -> None:
        pass


def test_the_worker_initializes_com_before_the_first_line(monkeypatch):
    order: list[str] = []
    monkeypatch.setattr(app, "_initialize_announcement_com", lambda: order.append("com"))
    monkeypatch.setattr(
        app,
        "_speak_windows_announcement",
        lambda text: order.append(f"speak:{text}"),
    )
    swallowed: list[threading.ExceptHookArgs] = []
    monkeypatch.setattr(threading, "excepthook", swallowed.append)

    worker = threading.Thread(target=app._announcement_worker, args=(_OneLineQueue("first line"),))
    worker.start()
    worker.join(timeout=10)

    assert not worker.is_alive()
    assert order == ["com", "speak:first line"]


def test_com_initialization_uses_pythoncom(monkeypatch):
    calls: list[int] = []
    fake = types.ModuleType("pythoncom")
    fake.CoInitialize = lambda: calls.append(1)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pythoncom", fake)

    app._initialize_announcement_com()

    assert calls == [1]


def test_a_com_failure_does_not_stop_announcements(monkeypatch):
    """pywin32 missing or COM already initialized: the queue keeps moving."""

    def broken() -> None:
        raise RuntimeError("COM is not available on this thread")

    fake = types.ModuleType("pythoncom")
    fake.CoInitialize = broken  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pythoncom", fake)

    app._initialize_announcement_com()  # must not raise
