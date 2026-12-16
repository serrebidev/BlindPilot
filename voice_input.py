"""Opt-in Windows dictation. Audio stays in the Windows desktop speech engine."""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import owned_process
import process_utils


# Windows PowerShell includes System.Speech. The fixed script takes no user
# text as code. Only recognized text and microphone state cross the pipe.
_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
try {
    Add-Type -AssemblyName System.Speech
    $engine = [System.Speech.Recognition.SpeechRecognitionEngine]::new()
    $engine.LoadGrammar([System.Speech.Recognition.DictationGrammar]::new())
    foreach ($phrase in @('stop listening', 'new conversation', 'talk to the assistant', 'hey blind pilot')) {
        $builder = [System.Speech.Recognition.GrammarBuilder]::new()
        $builder.Culture = $engine.RecognizerInfo.Culture
        $builder.Append($phrase)
        $engine.LoadGrammar([System.Speech.Recognition.Grammar]::new($builder))
    }
    $builder.AppendDictation()
    $engine.LoadGrammar([System.Speech.Recognition.Grammar]::new($builder))
} catch {
    [Console]::WriteLine('error:Install a speech recognition language in Windows Settings and try again.')
    exit 1
}
try {
    $engine.SetInputToDefaultAudioDevice()
    [Console]::WriteLine('ready')
    do {
        $result = $engine.Recognize([TimeSpan]::FromSeconds(12))
        if ($result -and $result.Text) {
            [Console]::WriteLine('text:' + $result.Text)
        }
    } while ($continuous)
} catch {
    [Console]::WriteLine('error:Check your default microphone and microphone privacy settings in Windows.')
} finally {
    $engine.Dispose()
}
"""

_WAKE = re.compile(r"^hey[ ,]+blind\s*pilot\b[ ,.!?:-]*", re.I)


def _recognizer(continuous: bool):
    shell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell"
    script = f"$continuous = ${continuous}\n" + _SCRIPT
    return owned_process.owned_popen(
        [
            str(shell / "v1.0" / "powershell.exe"),
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            script,
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        encoding="utf-8",
        errors="replace",
        **process_utils.no_window_kwargs(),
    )


class _Taps:
    """Accept two short, matching taps without intervening keyboard or mouse input."""

    def __init__(self):
        self.down = False
        self.started = 0.0
        self.last = 0.0
        self.mode = ""
        self.stamp = 0

    def update(self, now: float, down: bool, other: bool, stamp: int) -> str:
        mode = "locked" if other else "once"
        if self.down == down:
            if stamp != self.stamp:
                self.last = self.started = 0.0
            return ""
        self.down = down
        self.stamp = stamp
        if down:
            self.started = now
            if mode != self.mode:
                self.last = 0.0
            self.mode = mode
        elif self.started and now - self.started <= 0.35 and mode == self.mode:
            if self.last and now - self.last <= 0.5:
                self.last = 0.0
                return mode
            self.last = now
        else:
            self.last = 0.0
        return ""


def _watch_taps(cancel: threading.Event, key: str, notify) -> None:
    # Poll only the two modifiers. GetLastInputInfo supplies an event time,
    # so ordinary shortcuts cancel a tap without reading what the user typed.
    user = ctypes.windll.user32
    info = (ctypes.c_uint * 2)(8, 0)
    primary, other = (17, 16) if key == "control" else (16, 17)
    taps = _Taps()
    while not cancel.wait(0.012):
        if user.GetLastInputInfo(info):
            down = bool(user.GetAsyncKeyState(primary) & 0x8000)
            held = bool(user.GetAsyncKeyState(other) & 0x8000)
            mode = taps.update(time.monotonic(), down, held, info[1])
            if mode:
                notify(mode)


def _watch_chord(cancel: threading.Event, notify) -> None:
    user = ctypes.windll.user32
    registered = []
    try:
        for hotkey, shift in ((1, 0), (2, 4)):
            # MOD_NOREPEAT | MOD_CONTROL | MOD_ALT, optionally MOD_SHIFT.
            if not user.RegisterHotKey(None, hotkey, 0x4003 | shift, ord("V")):
                notify(None)
                return
            registered.append(hotkey)
        message = ctypes.wintypes.MSG()
        while not cancel.wait(0.03):
            # WM_HOTKEY, PM_REMOVE. Only this thread's two registered keys.
            if user.PeekMessageW(ctypes.byref(message), None, 0x312, 0x312, 1):
                if message.wParam in registered:
                    notify("once" if message.wParam == 1 else "locked")
    finally:
        for hotkey in registered:
            user.UnregisterHotKey(None, hotkey)


@dataclass
class _Session:
    proc: subprocess.Popen[str] | None = None


class VoiceInput:
    """GUI-thread controls. A session token rejects queued speech after Stop or Close."""

    def __init__(self, on_text, on_status, on_hotkey, post) -> None:
        self._on_text = on_text
        self._on_status = on_status
        self._on_hotkey = on_hotkey
        self._post = post
        self._closed = False
        self._keys = threading.Event()
        self._key_lock = threading.Lock()
        self._session: _Session | None = None
        self._awake_until = 0.0
        self.mode = ""

    def set_hotkeys(self, enabled: bool, key: str = "control") -> None:
        self._keys.set()
        if enabled and not self._closed and sys.platform == "win32":
            self._keys = cancel = threading.Event()

            def deliver(mode):
                if not cancel.is_set():
                    if mode:
                        self._on_hotkey(mode)
                    else:
                        self._on_status(
                            "Ctrl+Alt+V or Ctrl+Alt+Shift+V is unavailable. "
                            "Choose another global shortcut in Voice Input."
                        )

            def notify(mode):
                if not cancel.is_set():
                    self._post(deliver, mode)

            def watch():
                # Reapplying settings must let the old thread unregister first.
                with self._key_lock:
                    if cancel.is_set():
                        return
                    if key == "chord":
                        _watch_chord(cancel, notify)
                    else:
                        _watch_taps(cancel, key, notify)

            threading.Thread(target=watch, daemon=True).start()

    def start(self, mode: str) -> None:
        if self._closed:
            return
        if sys.platform != "win32":
            self._on_status("Voice input requires Windows.")
            return
        if mode not in ("once", "locked", "wake"):
            raise ValueError("Unknown voice input mode")
        self.stop()
        self._session = token = _Session()
        self.mode = mode
        self._awake_until = 0.0
        threading.Thread(target=self._listen, args=(token, mode), daemon=True).start()

    def stop(self) -> None:
        token = self._session
        self._session = None
        self.mode = ""
        if token and token.proc is not None:
            threading.Thread(target=_kill, args=(token.proc,), daemon=True).start()

    def close(self) -> None:
        self._closed = True
        self._keys.set()
        self.stop()

    def _listen(self, token, mode):
        failed = "Voice input stopped. Check Windows PowerShell and your speech settings."
        try:
            token.proc = proc = _recognizer(mode != "once")
            try:
                if self._session is not token:
                    return
                for line in proc.stdout:
                    if self._session is not token:
                        return
                    self._post(self._receive, token, line.strip())
                    if mode == "once" and line.strip() == "ready":
                        failed = "No speech recognized."
            finally:
                process_utils.end_process_group(proc)
                proc.stdout.close()
        except (OSError, subprocess.SubprocessError):
            pass
        if self._session is token:
            self._post(self._receive, token, "error:" + failed)

    def _receive(self, token, line: str) -> None:
        if token is not self._session:
            return
        mode = self.mode
        if line == "ready":
            self._on_status(
                {
                    "wake": "Listening for Hey BlindPilot.",
                    "once": "Listening.",
                    "locked": "Listen lock on. Say stop listening to finish.",
                }[mode]
            )
            return
        kind, _, text = line.partition(":")
        if kind == "error":
            self.stop()
            self._on_status(text)
            return
        if kind != "text" or not text:
            return
        if mode == "wake":
            match = _WAKE.match(text)
            if match:
                text = text[match.end() :]
                if not text:
                    self._awake_until = time.monotonic() + 10
                    self._on_status("Listening.")
                    return
            elif time.monotonic() > self._awake_until and not _is_stop(text):
                return
            self._awake_until = 0.0
        if _is_stop(text):
            self.stop()
            self._on_status("Voice input off.")
            return
        if mode == "once":
            self.stop()
        self._on_text(text, mode)


def _is_stop(text: str) -> bool:
    return text.rstrip(" .!?").casefold() == "stop listening"


def _kill(proc):
    try:
        proc.kill()
    except OSError:
        pass
