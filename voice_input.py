"""Opt-in dictation. Audio stays on this computer.

Windows uses its desktop speech engine, macOS uses Apple's Speech framework
on the device, and Linux uses sherpa-onnx with a small English model that is
downloaded once, after the user agrees. Each engine reports the same lines:
"ready", "text:<words>" and "error:<reason>".
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import os
import queue
import re
import shutil
import tarfile
import tempfile
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import agent_backends
import owned_process
import process_utils
from localization import tr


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
    if sys.platform == "darwin":
        return _AppleSpeech(continuous)
    if sys.platform.startswith("linux"):
        return _Sherpa(continuous)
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


class _Lines:
    """Recognized lines handed from an engine thread to the listening thread."""

    def __init__(self) -> None:
        self._queue: queue.Queue[str | None] = queue.Queue()

    def put(self, line: str) -> None:
        self._queue.put(line)

    def close(self) -> None:
        self._queue.put(None)

    def __iter__(self):
        while (line := self._queue.get()) is not None:
            yield line


class _Engine:
    """An in-process recognizer that looks like the Windows process to its reader."""

    def __init__(self, continuous: bool) -> None:
        self.stdout = _Lines()
        self.continuous = continuous
        self.cancel = threading.Event()
        threading.Thread(target=self._guarded, daemon=True, name="voice-engine").start()

    def kill(self) -> None:
        self.cancel.set()
        self.stdout.close()

    def _guarded(self) -> None:
        try:
            self.run()
        except Exception:
            if not self.cancel.is_set():
                self.stdout.put("error:" + self.failed)
        finally:
            self.stdout.close()

    failed = "Speech recognition stopped."

    def run(self) -> None:
        raise NotImplementedError


# Apple's status values: 0 not determined, 3 authorized (Speech and AVFoundation agree).
_AUTHORIZED = 3


def _apple_permission(status, request) -> bool:
    """Ask once when undecided, then wait for the answer the user gives."""
    if status == 0:
        answered = threading.Event()
        result: list[int] = []

        def done(value):
            result.append(int(value))
            answered.set()

        request(done)
        answered.wait(120)
        status = result[0] if result else 0
    return status == _AUTHORIZED


class _AppleSpeech(_Engine):
    """Apple's Speech framework on the device, fed from the default microphone.

    One recognition request is one utterance: a pause of PAUSE seconds after
    words, or Apple's own final result, ends it and a new request starts.
    """

    failed = "Voice input stopped. Check the microphone and Speech Recognition in System Settings."
    PAUSE = 1.2

    def run(self) -> None:
        import AVFoundation
        import Foundation
        import Speech

        if not _apple_permission(
            Speech.SFSpeechRecognizer.authorizationStatus(),
            Speech.SFSpeechRecognizer.requestAuthorization_,
        ):
            self.stdout.put(
                "error:Allow BlindPilot under System Settings, Privacy and Security, "
                "Speech Recognition."
            )
            return
        audio = AVFoundation.AVMediaTypeAudio
        if not _apple_permission(
            AVFoundation.AVCaptureDevice.authorizationStatusForMediaType_(audio),
            lambda done: AVFoundation.AVCaptureDevice.requestAccessForMediaType_completionHandler_(
                audio, lambda granted: done(_AUTHORIZED if granted else 1)
            ),
        ):
            self.stdout.put(
                "error:Allow BlindPilot under System Settings, Privacy and Security, Microphone."
            )
            return
        recognizer = Speech.SFSpeechRecognizer.alloc().init()
        if recognizer is None or not recognizer.isAvailable():
            self.stdout.put("error:Speech recognition is not available for your language.")
            return
        # Results arrive on this queue, never on the GUI thread's run loop.
        recognizer.setQueue_(Foundation.NSOperationQueue.alloc().init())
        engine = AVFoundation.AVAudioEngine.alloc().init()
        node = engine.inputNode()
        current: list = [None]

        def tap(buffer, _when):
            request = current[0]
            if request is not None:
                request.appendAudioPCMBuffer_(buffer)

        node.installTapOnBus_bufferSize_format_block_(0, 1024, node.outputFormatForBus_(0), tap)
        engine.prepare()
        started, _error = engine.startAndReturnError_(None)
        if not started:
            node.removeTapOnBus_(0)
            self.stdout.put("error:Check your microphone in System Settings, Sound.")
            return
        self.stdout.put("ready")
        deadline = time.monotonic() + 12
        failures = 0
        try:
            while not self.cancel.is_set():
                text, quick = self._utterance(Speech, recognizer, current, deadline)
                if text:
                    self.stdout.put("text:" + text)
                    if not self.continuous:
                        return
                    failures = 0
                elif not self.continuous and time.monotonic() >= deadline:
                    return
                elif quick:
                    failures += 1
                    if failures >= 3:
                        self.stdout.put(
                            "error:Speech recognition failed. Check the language under "
                            "System Settings, Keyboard, Dictation."
                        )
                        return
                    time.sleep(0.5)
        finally:
            current[0] = None
            engine.stop()
            node.removeTapOnBus_(0)

    def _utterance(self, Speech, recognizer, current, deadline) -> tuple[str, bool]:
        """Words of one utterance, and whether the request ended at once with none."""
        request = Speech.SFSpeechAudioBufferRecognitionRequest.alloc().init()
        request.setShouldReportPartialResults_(True)
        if recognizer.supportsOnDeviceRecognition():
            request.setRequiresOnDeviceRecognition_(True)
        state: dict[str, Any] = {"text": "", "at": 0.0, "done": False}

        def handler(result, error):
            if result is not None:
                state["text"] = str(result.bestTranscription().formattedString() or "")
                state["at"] = time.monotonic()
                state["done"] = state["done"] or bool(result.isFinal())
            if error is not None:
                state["done"] = True

        began = time.monotonic()
        task = recognizer.recognitionTaskWithRequest_resultHandler_(request, handler)
        current[0] = request
        try:
            while not self.cancel.wait(0.1):
                now = time.monotonic()
                text = str(state["text"]).strip()
                if text and (state["done"] or now - float(state["at"]) >= self.PAUSE):
                    return text, False
                if state["done"]:
                    return "", now - began < 1
                if not text and (now - began > 50 or (not self.continuous and now >= deadline)):
                    return "", False
            return "", False
        finally:
            current[0] = None
            request.endAudio()
            task.cancel()


SPEECH_MODEL = "sherpa-onnx-streaming-zipformer-en-kroko-2025-08-06"
SPEECH_MODEL_URL = (
    f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{SPEECH_MODEL}.tar.bz2"
)
SPEECH_MODEL_SIZE = "57 MB"
_MODEL_FILES = ("tokens.txt", "encoder.onnx", "decoder.onnx", "joiner.onnx")
# Raw 16 kHz mono 16-bit audio on stdout, from PipeWire, PulseAudio or ALSA.
_RECORDERS = (
    ("pw-record", "--rate", "16000", "--channels", "1", "--format", "s16", "-"),
    ("parec", "--rate=16000", "--channels=1", "--format=s16le", "--raw"),
    ("arecord", "-q", "-t", "raw", "-f", "S16_LE", "-r", "16000", "-c", "1"),
)


def model_dir() -> Path:
    return agent_backends.blindpilot_data_dir() / "speech" / SPEECH_MODEL


def needs_model() -> bool:
    """True on Linux until the speech model has been downloaded."""
    if not sys.platform.startswith("linux"):
        return False
    return not all((model_dir() / name).is_file() for name in _MODEL_FILES)


def download_model() -> str:
    """Fetch and unpack the speech model. Runs on a worker. Returns an error or ""."""
    import httpx

    import certificates

    target = model_dir()
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(dir=target.parent) as folder:
            archive = Path(folder) / "model.tar.bz2"
            with httpx.stream(
                "GET",
                SPEECH_MODEL_URL,
                follow_redirects=True,
                timeout=60,
                verify=certificates.certificate_context(),
            ) as response:
                response.raise_for_status()
                with archive.open("wb") as handle:
                    for chunk in response.iter_bytes():
                        handle.write(chunk)
            unpacked = Path(folder) / "unpacked"
            with tarfile.open(archive, "r:bz2") as bundle:
                wanted = [
                    member
                    for member in bundle.getmembers()
                    if member.isfile() and Path(member.name).name in _MODEL_FILES
                ]
                bundle.extractall(unpacked, members=wanted, filter="data")
            unpacked.joinpath(SPEECH_MODEL).replace(target)
    except (OSError, tarfile.TarError, httpx.HTTPError) as exc:
        return tr("The speech model could not be downloaded. {exc}", exc=exc)
    if needs_model():
        return tr("The speech model download was incomplete.")
    return ""


def _recorder() -> list[str]:
    for command in _RECORDERS:
        if shutil.which(command[0]):
            return list(command)
    return []


class _Sherpa(_Engine):
    """sherpa-onnx streaming recognition; its endpoint rules end each utterance."""

    failed = "Voice input stopped. Check your microphone and sound settings."

    def run(self) -> None:
        if needs_model():
            self.stdout.put("error:Download the speech model in Voice Input first.")
            return
        command = _recorder()
        if not command:
            self.stdout.put("error:Install PipeWire, PulseAudio or ALSA tools to record audio.")
            return
        try:
            import numpy
            import sherpa_onnx
        except ImportError:
            self.stdout.put("error:This build lacks the sherpa-onnx speech engine.")
            return
        folder = model_dir()
        recognizer = sherpa_onnx.OnlineRecognizer.from_transducer(
            tokens=str(folder / "tokens.txt"),
            encoder=str(folder / "encoder.onnx"),
            decoder=str(folder / "decoder.onnx"),
            joiner=str(folder / "joiner.onnx"),
            num_threads=2,
            enable_endpoint_detection=True,
            rule2_min_trailing_silence=1.0,
        )
        proc = owned_process.owned_popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            **process_utils.no_window_kwargs(),
        )
        self.proc = proc
        stream = recognizer.create_stream()
        self.stdout.put("ready")
        deadline = time.monotonic() + 12
        try:
            while not self.cancel.is_set():
                data = proc.stdout.read(3200)
                if not data:
                    if not self.cancel.is_set():
                        self.stdout.put("error:" + self.failed)
                    return
                samples = numpy.frombuffer(data, dtype=numpy.int16).astype(numpy.float32)
                stream.accept_waveform(16000, samples / 32768)
                while recognizer.is_ready(stream):
                    recognizer.decode_stream(stream)
                if recognizer.is_endpoint(stream):
                    text = _sentence(recognizer.get_result(stream))
                    recognizer.reset(stream)
                    if text:
                        self.stdout.put("text:" + text)
                        if not self.continuous:
                            return
                if not self.continuous and time.monotonic() >= deadline:
                    return
        finally:
            process_utils.end_process_group(proc)
            proc.stdout.close()

    def kill(self) -> None:
        super().kill()
        proc = getattr(self, "proc", None)
        if proc is not None:
            _kill(proc)


def _sentence(result) -> str:
    """The model spells in capitals; speak it back as an ordinary sentence."""
    text = str(getattr(result, "text", result) or "").strip()
    if not text.isupper():
        return text
    text = text.lower()
    return text[:1].upper() + text[1:]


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


# NSEvent types and modifier flags.
_MAC_KEY_DOWN, _MAC_FLAGS = 10, 12
_MAC_SHIFT, _MAC_CONTROL, _MAC_OPTION, _MAC_COMMAND = 1 << 17, 1 << 18, 1 << 19, 1 << 20


def _mac_monitors(key: str, notify) -> Callable[[], None]:
    """Watch taps or Ctrl+Command+V in every app. Returns the remover. GUI thread only."""
    import AppKit

    import computer_use_mac

    if not computer_use_mac._trusted():
        notify(
            None,
            "Global shortcuts need Accessibility permission. Allow BlindPilot under "
            "System Settings, Privacy and Security, Accessibility.",
        )
    primary, other = (_MAC_CONTROL, _MAC_SHIFT) if key == "control" else (_MAC_SHIFT, _MAC_CONTROL)
    taps = _Taps()
    seen = {"stamp": 0, "flags": 0}

    def handle(event) -> None:
        kind = event.type()
        seen["stamp"] += 1
        if kind == _MAC_FLAGS:
            seen["flags"] = int(event.modifierFlags())
        flags = seen["flags"]
        if key == "chord":
            if kind != _MAC_KEY_DOWN or event.isARepeat():
                return
            flags = int(event.modifierFlags())
            # Not Ctrl+Option: that is VoiceOver's key, and VoiceOver keeps it.
            wanted = flags & _MAC_CONTROL and flags & _MAC_COMMAND and not flags & _MAC_OPTION
            if wanted and str(event.charactersIgnoringModifiers() or "").lower() == "v":
                notify("locked" if flags & _MAC_SHIFT else "once", "")
            return
        mode = taps.update(
            time.monotonic(), bool(flags & primary), bool(flags & other), seen["stamp"]
        )
        if mode:
            notify(mode, "")

    def local(event):
        handle(event)
        return event

    # Key down, flags changed, and both mouse buttons: any other input cancels a tap.
    mask = (1 << _MAC_KEY_DOWN) | (1 << _MAC_FLAGS) | (1 << 1) | (1 << 3)
    monitors = [
        AppKit.NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(mask, handle),
        AppKit.NSEvent.addLocalMonitorForEventsMatchingMask_handler_(mask, local),
    ]

    def remove() -> None:
        for monitor in monitors:
            if monitor is not None:
                AppKit.NSEvent.removeMonitor_(monitor)
        monitors.clear()

    return remove


# The Linux portal binds chords only; it has no double tap.
PORTAL_SHORTCUTS = {
    "once": ("Dictate one message", "CTRL+ALT+v"),
    "locked": ("Dictate until you say stop listening", "CTRL+ALT+SHIFT+v"),
}


def recognizer_name() -> str:
    """Who turns speech into text on this platform, for the settings notice."""
    if sys.platform == "darwin":
        return "macOS"
    if sys.platform.startswith("linux"):
        return "Sherpa-onnx"
    return "Windows"


def shortcut_choices() -> tuple[tuple[str, str], ...]:
    """(saved value, label) for each global shortcut this platform offers."""
    if sys.platform.startswith("linux"):
        return (("", tr("Off")), ("chord", "Ctrl+Alt+V"))
    chord = "Ctrl+Command+V" if sys.platform == "darwin" else "Ctrl+Alt+V"
    return (
        ("", tr("Off")),
        ("control", tr("Double tap Control")),
        ("shift", tr("Double tap Shift")),
        ("chord", chord),
    )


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
        self._unhook: Callable[[], None] | None = None
        self.mode = ""

    def set_hotkeys(self, enabled: bool, key: str = "control") -> None:
        self._keys.set()
        if self._unhook is not None:
            self._unhook()
            self._unhook = None
        if not enabled or self._closed:
            return
        self._keys = cancel = threading.Event()

        def deliver(mode, message=""):
            if not cancel.is_set():
                if mode:
                    self._on_hotkey(mode)
                else:
                    self._on_status(
                        tr(message)
                        or tr(
                            "Ctrl+Alt+V or Ctrl+Alt+Shift+V is unavailable. Choose another global shortcut in Voice Input."
                        )
                    )

        def notify(mode, message=""):
            if not cancel.is_set():
                self._post(deliver, mode, message)

        if sys.platform == "darwin":
            self._unhook = _mac_monitors(key, notify)
            return
        if sys.platform != "win32" and key != "chord":
            notify(None, "Double taps need Windows or macOS. Choose Ctrl+Alt+V in Voice Input.")
            return

        def watch():
            # Reapplying settings must let the old thread unregister first.
            with self._key_lock:
                if cancel.is_set():
                    return
                if sys.platform != "win32":
                    import portal

                    def unavailable(mode, message=""):
                        if message:
                            message = tr(
                                "Ctrl+Alt+V is unavailable. {message} Open Voice Input to start listening.",
                                message=tr(message),
                            )
                        notify(mode, message)

                    shortcuts = {
                        name: (tr(text), keys) for name, (text, keys) in PORTAL_SHORTCUTS.items()
                    }
                    portal.watch_shortcuts(cancel, shortcuts, unavailable)
                elif key == "chord":
                    _watch_chord(cancel, notify)
                else:
                    _watch_taps(cancel, key, notify)

        threading.Thread(target=watch, daemon=True).start()

    def start(self, mode: str) -> None:
        if self._closed:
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
        self.set_hotkeys(False)
        self.stop()

    def _listen(self, token, mode):
        failed = "Voice input stopped. Check Windows PowerShell and your speech settings."
        if sys.platform != "win32":
            failed = "Voice input stopped. Check your microphone and speech settings."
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
                if isinstance(proc, _Engine):
                    proc.kill()
                else:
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
                    "wake": tr("Listening for Hey BlindPilot."),
                    "once": tr("Listening."),
                    "locked": tr("Listen lock on. Say stop listening to finish."),
                }[mode]
            )
            return
        kind, _, text = line.partition(":")
        if kind == "error":
            self.stop()
            # Engines, one of them a PowerShell script, report in English.
            self._on_status(tr(text))
            return
        if kind != "text" or not text:
            return
        if mode == "wake":
            match = _WAKE.match(text)
            if match:
                text = text[match.end() :]
                if not text:
                    self._awake_until = time.monotonic() + 10
                    self._on_status(tr("Listening."))
                    return
            elif time.monotonic() > self._awake_until and not _is_stop(text):
                return
            self._awake_until = 0.0
        if _is_stop(text):
            self.stop()
            self._on_status(tr("Voice input off."))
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
