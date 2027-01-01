"""Voice calls to Muse, carried by muse-cli's own call engine.

The engine runs in one muse-cli process per call and owns the microphone, the
speaker and the connection. BlindPilot only starts it, hangs up, and says what
it reports. Closing the engine's input also hangs up, so a BlindPilot that goes
away cannot leave a call running.
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
import threading
import time
from typing import Callable, Optional

import wx

from localization import menu_label, tr

import agent_backends
import diagnostics
import museai_backend
import owned_process
from process_utils import end_process_group, no_window_kwargs, own_group_kwargs

logger = logging.getLogger("blindpilot.museai_call")

_ATTEMPT = "blindpilot"
#: Where the call engine's own output goes. The engine reports its
#: troubles (its audio layer among them) on stderr, and sending that to
#: DEVNULL left a failed call with nothing anywhere saying why.
ENGINE_LOG_NAME = "muse-call.log"
# The engine allows itself about 15 seconds to close the audio and hang up.
_HANG_UP_SECONDS = 25.0
_INSTALL_SECONDS = 600.0
SHORTCUT = "Ctrl+Shift+G"
_calls = 0
_calls_lock = threading.Lock()


def _start_process(argv: list[str], **kwargs) -> subprocess.Popen:
    kwargs.setdefault("stderr", subprocess.DEVNULL)
    return owned_process.owned_popen(  # noqa: S603 - fixed argv, no shell
        argv,
        **kwargs,
        **own_group_kwargs(),
        **no_window_kwargs(),
    )


def _engine_error_stream():
    """The file the call engine's stderr is appended to, or None.

    One file per log directory, appended across calls; the engine's own
    lines carry its timestamps. None when the log directory cannot be
    opened, in which case the caller keeps the old DEVNULL behaviour:
    losing the diagnostics is bad, losing the call over them is worse.
    """
    try:
        path = diagnostics.log_dir() / ENGINE_LOG_NAME
        return open(path, "a", encoding="utf-8", errors="replace")
    except OSError:
        return None


def engine_running() -> bool:
    """Whether muse-cli is on a call; an update then would break it."""
    return _calls > 0


class MuseCall:
    """One call. ``on_state(state, message)`` arrives through ``post``.

    States are "installing", "connecting" and "active", then "ended" once.
    """

    def __init__(
        self, on_state: Callable[[str, str], None], post: Callable[..., object] = wx.CallAfter
    ) -> None:
        self._on_state = on_state
        self._post = post
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None
        self.hanging_up = False
        self.thread = threading.Thread(target=self._run, name="muse-call", daemon=True)

    def start(self) -> None:
        self.thread.start()

    def hang_up(self, closing: bool = False) -> None:
        """Ask the engine to end the call; never waits."""
        with self._lock:
            first, self.hanging_up = not self.hanging_up, True
            proc = self._proc
            if proc is None:
                return  # The worker sees the flag once the engine is up.
            if first:
                self._send(proc, "voice_call_stop")
            if closing:
                self._close_input(proc)
        if first:
            timer = threading.Timer(_HANG_UP_SECONDS, end_process_group, (proc,))
            timer.daemon = True
            timer.start()

    @staticmethod
    def _send(proc: subprocess.Popen, method: str) -> None:
        request = {"id": 1, "method": method, "params": {"attempt_id": _ATTEMPT}}
        try:
            assert proc.stdin is not None
            proc.stdin.write(json.dumps(request) + "\n")
            proc.stdin.flush()
        except (OSError, ValueError):
            pass  # The engine is gone; the reader reports it.

    @staticmethod
    def _close_input(proc: subprocess.Popen) -> None:
        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except OSError:
            pass

    def _run(self) -> None:
        global _calls
        with _calls_lock:
            _calls += 1
        try:
            message = self._talk()
        except Exception as error:  # the engine could not be started or read
            message = tr("Call failed. {error}", error=error)
        finally:
            with _calls_lock:
                _calls -= 1
        if message.startswith(tr("Call failed")):
            logger.warning("call ended: %s", message)
        else:
            logger.info("call ended: %s", message)
        try:
            self._post(self._on_state, "ended", message)
        except (AssertionError, RuntimeError):
            pass  # BlindPilot closed during the call; there is nobody to tell.

    def _talk(self) -> str:
        binary = agent_backends.find_backend_cli(agent_backends.BACKEND_MUSEAI)
        if not binary:
            return tr("Call failed. muse.ai is not installed. Choose Model, Manage Backends.")
        self._install_voice()
        if self.hanging_up:
            return tr("Call ended.")
        env = agent_backends.subprocess_env(binary)
        env["PYTHONIOENCODING"] = "utf-8"
        env["BLINDPILOT_MUSEAI_CALL"] = "1"
        if sys.platform.startswith("linux"):
            # The engine plays through aplay, and the sound server remembers one
            # volume for every use of aplay. Turned down once for anything, it
            # left Muse all but silent in every call.
            env["PULSE_PROP_OVERRIDE"] = "application.name='Muse call'"
        errors = _engine_error_stream()
        logger.info("call engine starting: %s", binary)
        try:
            proc = _start_process(
                [binary, "watch"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                stderr=errors if errors is not None else subprocess.DEVNULL,
            )
            try:
                with self._lock:
                    self._proc = proc
                    if self.hanging_up:
                        return tr("Call ended.")
                    self._send(proc, "voice_call_start")
                for line in proc.stdout or ():
                    message = self._heard(line)
                    if message:
                        return message
                if self.hanging_up:
                    return tr("Call ended.")
                return tr(
                    "Call failed. muse-cli stopped. Update muse.ai in Model, Manage Backends."
                )
            finally:
                with self._lock:
                    self._close_input(proc)
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
                end_process_group(proc)
                code = proc.poll()
                if code:
                    logger.warning(
                        "call engine exited with code %s; its output is in %s",
                        code,
                        ENGINE_LOG_NAME,
                    )
                if proc.stdout is not None:
                    proc.stdout.close()
        finally:
            if errors is not None:
                errors.close()

    def _install_voice(self) -> None:
        """Make voice support part of the uv tool, so its updates keep it.

        The engine adds a missing extra by itself, but behind uv's back: every
        `uv tool upgrade` took it out again. Only a plain install is changed;
        if this fails, the engine still tries and says what is wrong.
        """
        uv = museai_backend.find_uv()
        if not uv or not museai_backend.museai_lacks_voice(uv):
            return
        logger.info("installing voice support for muse-cli through uv")
        self._post(self._on_state, "installing", "")
        proc = _start_process(
            [uv, "tool", "install", "muse-cli[voice]"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + _INSTALL_SECONDS
        try:
            while proc.poll() is None and not self.hanging_up and time.monotonic() < deadline:
                time.sleep(0.1)
        finally:
            end_process_group(proc)

    def _heard(self, line: str) -> str:
        """The closing words once ``line`` ends the call, else ""."""
        try:
            message = json.loads(line)
        except ValueError:
            return ""
        if not isinstance(message, dict):
            return ""
        refused = message.get("error")
        if isinstance(refused, dict):
            return _failure(refused)
        data = message.get("data")
        if message.get("event") != "voice_call" or not isinstance(data, dict):
            return ""
        state = data.get("state")
        if state == "error":
            return _failure(data)
        if state == "ended":
            reason = str(data.get("reason") or "")
            return (
                tr("Call ended.")
                if reason in ("", "hung up", "ended")
                else tr("Call ended: {reason}.", reason=reason)
            )
        if state in ("installing", "connecting", "active") and not self.hanging_up:
            logger.info("call state: %s", state)
            self._post(self._on_state, state, "")
        return ""


def _failure(error: dict) -> str:
    text = str(error.get("message") or tr("The call could not be made.")).strip()
    # muse-cli expects to run in a terminal; here macOS asks about BlindPilot.
    text = text.replace("for your terminal", "for BlindPilot")
    if text[-1] not in ".!?":
        text += "."
    if error.get("kind") == "auth":
        text += tr(" Sign in to muse.ai again in Model, Manage Backends.")
    return tr("Call failed. {text}", text=text)


def in_call(frame) -> bool:
    return getattr(frame, "_muse_call", None) is not None


def toggle(frame) -> None:
    """Call Muse, or hang up."""
    call = getattr(frame, "_muse_call", None)
    if call is not None:
        frame._announce_setting(tr("Hanging up."))
        call.hang_up()
        return
    # Dictation would type both sides of the call into a prompt.
    voice = getattr(frame, "_voice_controller", None)
    listening = False
    if voice is not None and voice.engine is not None and voice.engine.mode:
        listening = True
        voice.stop()
    installed = False

    def changed(state: str, message: str) -> None:
        nonlocal installed
        if not frame or getattr(frame, "_muse_call", None) is not call:
            return
        if state == "ended":
            frame._muse_call = None
            frame._muse_call_item.SetItemLabel(menu_label(f"Call M&use\t{SHORTCUT}"))
            frame._announce_setting(message)
        elif state == "installing":
            installed = True
            frame._announce_setting(tr("Installing voice support. This can take a few minutes."))
        elif state == "active":
            keys = SHORTCUT.replace("Ctrl", "Command") if sys.platform == "darwin" else SHORTCUT
            frame._announce_setting(tr("Connected to Muse. {keys} hangs up.", keys=keys))
        elif installed:
            frame._announce_setting(tr("Voice support installed. Calling Muse."))

    call = frame._muse_call = MuseCall(changed)
    frame._muse_call_item.SetItemLabel(menu_label(f"Hang &Up Muse\t{SHORTCUT}"))
    frame._announce_setting(
        tr("Voice Input off. Calling Muse.") if listening else tr("Calling Muse.")
    )
    call.start()


def shutdown(frame) -> Optional[threading.Thread]:
    """Hang up without waiting; the thread to join, if a call was running."""
    call = getattr(frame, "_muse_call", None)
    if call is None:
        return None
    frame._muse_call = None
    call.hang_up(closing=True)
    return call.thread
