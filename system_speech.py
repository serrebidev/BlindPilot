"""Independent system speech: a voice separate from the screen reader.

``SAPI5`` speaks through module-level SAPI directly on Windows. On Linux
the speech goes through Linda when Linda is there (``linda say``, with
Linda's own voice and settings) and through Speech Dispatcher directly
when it is not, so nothing here changes NVDA/JAWS/Orca/Linda navigation
speech. Settings persist per user (voice, rate, volume,
enabled, speak-responses); a per-conversation override (inherit/on/off)
lives in the preferences config keyed by session id.
"""

from __future__ import annotations

import atexit
import logging
import os
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("blindpilot.system_speech")

DEFAULT_RATE = 0
DEFAULT_VOLUME = 100
OVERRIDE_INHERIT = "inherit"
OVERRIDE_ON = "on"
OVERRIDE_OFF = "off"


@dataclass
class SpeechSettings:
    enabled: bool = False
    voice: str = ""
    rate: int = DEFAULT_RATE
    volume: int = DEFAULT_VOLUME
    speak_responses: bool = True


# ----- Linux: Speech Dispatcher, beside Orca -----
#
# On Linux the counterpart of SAPI5 is Speech Dispatcher, spoken to
# directly through the ``speechd`` module (python3-speechd), so the voice,
# rate and volume here are BlindPilot's own and Orca's are untouched. The
# module is imported lazily and only on Linux: absent, it means no voices
# and no speech, never a crash.


def primary_language(tag: str) -> str:
    """``en`` from ``en_US.UTF-8`` or ``en-US``; ``""`` for the C locale."""
    primary = str(tag or "").split(":", 1)[0]
    for separator in ("-", "_", ".", "@"):
        primary = primary.split(separator, 1)[0]
    primary = primary.strip().lower()
    return "" if primary in ("c", "posix") else primary


def user_language(env: Any | None = None) -> str:
    """The user's language, from the locale environment, else English."""
    source = os.environ if env is None else env
    for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        value = source.get(name) if hasattr(source, "get") else None
        language = primary_language(str(value or ""))
        if language:
            return language
    return "en"


def speechd_voice_label(name: str, module: str, language: str) -> str:
    """``Name (module, language)`` -- the module is part of the label
    because the same voice name repeats across output modules."""
    return f"{name} ({module}, {language})" if language else f"{name} ({module})"


def parse_speechd_voice_label(label: str) -> tuple[str, str] | None:
    """(name, module) out of a label, or None when it is not one."""
    if not label or not label.endswith(")"):
        return None
    open_at = label.rfind(" (")
    if open_at <= 0:
        return None
    inside = label[open_at + 2 : -1]
    module = inside.split(", ", 1)[0]
    if not module:
        return None
    return label[:open_at], module


def speechd_rate(rate: int) -> int:
    """BlindPilot's rate (-10..10, 0 normal) on Speech Dispatcher's
    -100..100, where 0 is also normal."""
    return max(-100, min(100, int(rate) * 10))


def speechd_volume(volume: int) -> int:
    """Volume 0..100 on Speech Dispatcher's -100..100."""
    return max(-100, min(100, max(0, min(100, int(volume))) * 2 - 100))


def _voice_fields(entry: Any) -> tuple[str, str, str]:
    """(name, language, variant) from one synthesis-voice entry, which
    the real client gives as a triplet and a fake may give as a dict or
    an object with those attributes."""
    if isinstance(entry, dict):
        return (
            str(entry.get("name") or ""),
            str(entry.get("language") or ""),
            str(entry.get("variant") or ""),
        )
    if isinstance(entry, (tuple, list)):
        values = [str(value or "") for value in entry[:3]]
        return tuple(values + [""] * (3 - len(values)))  # type: ignore[return-value]
    return (
        str(getattr(entry, "name", "") or ""),
        str(getattr(entry, "language", "") or ""),
        str(getattr(entry, "variant", "") or ""),
    )


def collect_speechd_voices(client: Any, language: str | None = None) -> list[str]:
    """Every output module's voices as labels, the user's language first.

    espeak-ng lists each voice with each of its variants (some fifteen
    thousand combinations): a name carrying a ``+variant`` is kept only
    for the user's own language. Each group is sorted and de-duplicated,
    and the module the client started on is restored afterwards.
    """
    own = language or user_language()
    mine: list[str] = []
    others: list[str] = []
    saved_module = None
    try:
        saved_module = client.get_output_module()
    except Exception:
        saved_module = None
    try:
        modules = client.list_output_modules() or []
    except Exception:
        return []
    for module in modules:
        module_name = str(module or "")
        if not module_name or module_name == "dummy":
            continue
        try:
            client.set_output_module(module_name)
            entries = client.list_synthesis_voices() or []
        except Exception:
            continue
        for entry in entries:
            name, voice_language, variant = _voice_fields(entry)
            if not name:
                continue
            is_mine = primary_language(voice_language) == own
            is_combination = bool(variant) and variant != "none" and "+" in name
            if is_combination and not is_mine:
                continue
            label = speechd_voice_label(name, module_name, voice_language)
            (mine if is_mine else others).append(label)
    if saved_module:
        try:
            client.set_output_module(saved_module)
        except Exception:
            pass
    return sorted(set(mine)) + sorted(set(others))


class SpeechdOutput:
    """The SAPI-shaped adapter over one Speech Dispatcher connection.

    One client of BlindPilot's own: cancelling it (``silence``) cancels
    only this connection's speech, so Orca is never silenced with it.
    Sentences are spoken at message priority, so they queue instead of
    replacing each other and other clients' text does not cut them off.
    """

    def __init__(self, client: Any | None = None) -> None:
        if client is None:
            import speechd

            client = speechd.SSIPClient("BlindPilot")
        self._client = client
        self._known: dict[str, set[str]] = {}

    def list_voices(self) -> list[str]:
        # Remember each module's plain names while listing, so choosing a
        # voice later does not have to ask every module again.
        labels = collect_speechd_voices(self._client)
        for label in labels:
            parsed = parse_speechd_voice_label(label)
            if parsed is not None:
                name, module = parsed
                self._known.setdefault(module, set()).add(name)
        return labels

    def _module_voice_names(self, module: str) -> set[str]:
        if module in self._known:
            return self._known[module]
        names: set[str] = set()
        saved_module = None
        try:
            saved_module = self._client.get_output_module()
        except Exception:
            saved_module = None
        try:
            self._client.set_output_module(module)
            for entry in self._client.list_synthesis_voices() or []:
                name, _language, _variant = _voice_fields(entry)
                if name:
                    names.add(name)
        except Exception:
            names = set()
        if saved_module:
            try:
                self._client.set_output_module(saved_module)
            except Exception:
                pass
        self._known[module] = names
        return names

    def set_voice(self, label: str) -> None:
        """Choose a labelled voice, checked against its module's list:
        Speech Dispatcher accepts any name and silently falls back."""
        parsed = parse_speechd_voice_label(label)
        if parsed is None:
            raise ValueError(f"Not a Speech Dispatcher voice label: {label!r}")
        name, module = parsed
        if name not in self._module_voice_names(module):
            raise ValueError(f"Module {module!r} has no voice {name!r}")
        self._client.set_output_module(module)
        self._client.set_synthesis_voice(name)

    def set_rate(self, rate: int) -> None:
        self._client.set_rate(speechd_rate(rate))

    def set_volume(self, volume: int) -> None:
        self._client.set_volume(speechd_volume(volume))

    def speak(self, text: str, interrupt: bool = False) -> None:
        # Speech Dispatcher here has no interrupt knob: sentences queue at
        # message priority, which is the layered output's contract too.
        try:
            # Priority.MESSAGE is the string "message"; setting it before
            # speaking queues this client's sentences at that priority.
            self._client.set_priority("message")
        except Exception:
            pass
        self._client.speak(text)

    def silence(self) -> None:
        # Default scope is this client only: Orca keeps speaking.
        self._client.cancel()


# ----- Linux: Linda first, Speech Dispatcher behind it -----
#
# ``linda say`` is the command Linda offers other programs: it loads
# Linda's configured synthesizer with Linda's own voice, rate and volume
# and speaks the text, and its exit code says whether the text was heard
# (linda-say(1)): 2 is a mistake in what it was given, 3 the synthesizer
# did not load, 4 nothing could be heard. Those three mean the utterance
# never reached the user's ears, so the caller falls back to Speech
# Dispatcher for it. Any other failure (1, 5, 6) means speech started
# and may have been heard in part, so falling back would say it twice;
# those are logged instead. What Linda says is never overridden from
# here: its voice and rate are Linda's own settings, which is the point
# of speaking through it.

#: `linda say` exit codes that mean the text was not heard at all.
LINDA_NOT_HEARD_CODES = frozenset({2, 3, 4})


class LindaNotHeard(Exception):
    """Linda was asked to speak and reported that nothing was heard."""


def linda_timeout(text: str) -> float:
    """Seconds ``linda say`` is given to finish one utterance.

    Its own default is 30, which a long response spoken at a normal
    rate outlasts; the allowance grows with the text and is capped.
    """
    return min(900.0, max(30.0, len(text) / 5.0))


class LindaOutput:
    """Speech through Linda, one ``linda say`` process per utterance.

    Speaking waits until the utterance ends, as the system voice's
    callers expect: they speak on their own thread, and ``silence``
    ends the process, which ends the wait. Linda's own configuration
    rules the voice, so there is no voice, rate or volume to set here.
    """

    def __init__(self, path: Optional[str] = None, popen: Any = None) -> None:
        self._path = path
        self._popen = popen if popen is not None else subprocess.Popen
        self._proc: Any = None
        self._lock = threading.Lock()

    def _binary(self) -> Optional[str]:
        return self._path or shutil.which("linda")

    def speak(self, text: str, interrupt: bool = False) -> None:
        if interrupt:
            self.silence()
        binary = self._binary()
        if binary is None:
            raise LindaNotHeard("linda is not on the path")
        timeout = linda_timeout(text)
        argv = [binary, "say", "--timeout", f"{timeout:.0f}", "--", text]
        try:
            proc = self._popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except OSError as error:
            raise LindaNotHeard(f"linda say could not start: {error}") from error
        with self._lock:
            self._proc = proc
        try:
            _out, err = proc.communicate(timeout=timeout + 30.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            logger.warning("linda say did not finish a %d-character utterance; killed", len(text))
            return
        finally:
            with self._lock:
                if self._proc is proc:
                    self._proc = None
        code = proc.returncode
        if code == 0:
            return
        lines = (err or b"").decode("utf-8", "replace").strip().splitlines()
        detail = lines[0] if lines else ""
        if code in LINDA_NOT_HEARD_CODES:
            raise LindaNotHeard(f"linda say exited {code}: {detail}")
        logger.warning("linda say exited %s: %s", code, detail)

    def silence(self) -> None:
        with self._lock:
            proc = self._proc
        if proc is not None and proc.poll() is None:
            proc.terminate()

    def list_voices(self) -> list[str]:
        """The synthesizer voices Linda reports, for completeness; the
        voice itself is chosen in Linda, not here."""
        binary = self._binary()
        if binary is None:
            return []
        try:
            done = subprocess.run(
                [binary, "say", "--list-voices"],
                capture_output=True,
                text=True,
                timeout=15,
                **_no_window_kwargs(),
            )
        except (OSError, subprocess.TimeoutExpired):
            return []
        if done.returncode != 0:
            return []
        return [line.strip() for line in done.stdout.splitlines() if line.strip()]


class LindaFirstOutput:
    """Linda when it can speak, Speech Dispatcher when it cannot.

    A voice chosen in BlindPilot is a Speech Dispatcher label, so
    choosing one chooses Speech Dispatcher; with none chosen, Linda
    speaks, with its own voice and settings. Rate and volume are
    BlindPilot's own, so they belong to the Speech Dispatcher side;
    Linda keeps its own.
    """

    def __init__(
        self,
        linda: Any = None,
        speechd: Any = None,
        linda_factory: Any = None,
        speechd_factory: Any = None,
    ) -> None:
        self._linda = linda
        self._speechd = speechd
        self._linda_factory = linda_factory
        self._speechd_factory = speechd_factory
        self._chose_speechd = False

    def _ensure_linda(self) -> Any:
        if self._linda is None:
            factory = self._linda_factory or LindaOutput
            self._linda = factory()
        return self._linda

    def _ensure_speechd(self) -> Any:
        if self._speechd is None:
            factory = self._speechd_factory or SpeechdOutput
            self._speechd = factory()
        return self._speechd

    def list_voices(self) -> list[str]:
        try:
            return list(self._ensure_speechd().list_voices())
        except Exception:
            return []

    def set_voice(self, label: str) -> None:
        self._ensure_speechd().set_voice(label)
        self._chose_speechd = True

    def set_rate(self, rate: int) -> None:
        try:
            self._ensure_speechd().set_rate(rate)
        except Exception:
            pass

    def set_volume(self, volume: int) -> None:
        try:
            self._ensure_speechd().set_volume(volume)
        except Exception:
            pass

    def speak(self, text: str, interrupt: bool = False) -> None:
        if not self._chose_speechd:
            try:
                self._ensure_linda().speak(text, interrupt)
                return
            except LindaNotHeard as error:
                logger.warning("%s; speaking through Speech Dispatcher instead", error)
        self._ensure_speechd().speak(text, interrupt)

    def silence(self) -> None:
        for ensure in (self._ensure_linda, self._ensure_speechd):
            try:
                ensure().silence()
            except Exception:
                pass


# ----- Windows: 32-bit SAPI voices through the helper -----
#
# A 64-bit BlindPilot cannot load a 32-bit COM voice, so voices that exist
# only as 32-bit SAPI engines (the IBM TTS voices, for one) are reached
# through BlindPilotSapi32.exe, a small 32-bit helper (tools/sapi32) that
# speaks the same tab-separated line protocol either way. In the voice
# picker they carry a " (32-bit SAPI)" suffix, the way Speech Dispatcher
# voices carry their module, so the saved choice remembers its engine.

SAPI32_SUFFIX = " (32-bit SAPI)"
SAPI32_HELPER = "BlindPilotSapi32.exe"
_SAPI32_EXIT_REGISTERED = False


def sapi32_escape(text: str) -> str:
    """One field of a helper line: backslash, newline and tab escaped."""
    return text.replace("\\", "\\\\").replace("\n", "\\n").replace("\t", "\\t").replace("\r", "")


def sapi32_unescape(text: str) -> str:
    """The inverse of sapi32_escape, tolerant of a trailing backslash."""
    out: list[str] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char == "\\" and index + 1 < len(text):
            index += 1
            out.append({"n": "\n", "t": "\t"}.get(text[index], text[index]))
        else:
            out.append(char)
        index += 1
    return "".join(out)


def sapi32_helper_path() -> Optional[str]:
    """Where the 32-bit helper lives, or None when this build has none.

    BLINDPILOT_SAPI32_HELPER overrides everything (the test suite and a
    hand-built helper both use it). A packaged build finds it beside the
    executable or in PyInstaller's data folder; a source run finds the
    freshly built copy under packaging/.
    """
    override = os.environ.get("BLINDPILOT_SAPI32_HELPER")
    if override:
        return override
    candidates = [Path(__file__).resolve().parent / "packaging" / SAPI32_HELPER]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / SAPI32_HELPER)
    candidates.append(Path(sys.executable).resolve().parent / SAPI32_HELPER)
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def _no_window_kwargs() -> dict[str, Any]:
    # CREATE_NO_WINDOW: the helper is a console program BlindPilot drives
    # silently, and a console window over the user's screen reader is a bug.
    if sys.platform == "win32":
        return {"creationflags": 0x08000000}
    return {}


class Sapi32Output:
    """The SAPI-shaped adapter over one BlindPilotSapi32 helper process.

    Started lazily and restarted when it dies: a voice that crashes takes
    only the helper down, and the next call starts a fresh one. A command
    that answers gets its reply lines read here, on the caller's thread,
    the way SpeechdOutput blocks on its client.
    """

    def __init__(self, helper_path: Optional[str] = None, popen: Any = None) -> None:
        self._path = helper_path if helper_path is not None else sapi32_helper_path()
        self._popen = popen if popen is not None else subprocess.Popen
        self._proc: Any = None
        self._lock = threading.Lock()

    def _start(self) -> Any:
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        if not self._path:
            raise RuntimeError("The 32-bit SAPI helper is not installed.")
        self._proc = self._popen(
            [self._path],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            **_no_window_kwargs(),
        )
        # The helper ends when its stdin closes, but an abandoned Popen
        # warns at GC; drop it at exit so neither outlives the app.
        global _SAPI32_EXIT_REGISTERED
        if not _SAPI32_EXIT_REGISTERED:
            _SAPI32_EXIT_REGISTERED = True
            atexit.register(self._drop)
        return self._proc

    def _drop(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass

    def _ask(self, line: str) -> list[str]:
        """Send one command that replies, and read its reply lines."""
        with self._lock:
            proc = self._start()
            try:
                proc.stdin.write(line + "\n")
                proc.stdin.flush()
                if not line.startswith("voices"):
                    reply = proc.stdout.readline().rstrip("\r\n")
                    if not reply:
                        raise OSError("The 32-bit SAPI helper closed.")
                    return [reply]
                replies: list[str] = []
                while True:
                    reply = proc.stdout.readline().rstrip("\r\n")
                    if reply == "end":
                        return replies
                    if not reply:
                        raise OSError("The 32-bit SAPI helper closed.")
                    replies.append(reply)
            except (OSError, ValueError):
                self._drop()
                raise

    def _tell(self, line: str) -> None:
        """Send one command that never replies; a dead helper restarts next time."""
        with self._lock:
            try:
                proc = self._start()
                proc.stdin.write(line + "\n")
                proc.stdin.flush()
            except (OSError, ValueError, RuntimeError):
                self._drop()

    def list_voices(self) -> list[str]:
        try:
            replies = self._ask("voices")
        except Exception:
            return []
        voices: list[str] = []
        for reply in replies:
            kind, _, name = reply.partition("\t")
            if kind == "voice":
                voices.append(sapi32_unescape(name))
        return voices

    def set_voice(self, name: str) -> None:
        replies = self._ask("voice\t" + sapi32_escape(name))
        reply = replies[0] if replies else ""
        if reply.startswith("error"):
            raise ValueError(sapi32_unescape(reply.partition("\t")[-1]) or "Unknown 32-bit voice.")

    def set_rate(self, rate: int) -> None:
        self._tell(f"rate\t{max(-10, min(10, int(rate)))}")

    def set_volume(self, volume: int) -> None:
        self._tell(f"volume\t{max(0, min(100, int(volume)))}")

    def speak(self, text: str, interrupt: bool = False) -> None:
        if text:
            self._tell(f"speak\t{1 if interrupt else 0}\t{sapi32_escape(text)}")

    def silence(self) -> None:
        self._tell("stop")


PRISM_LABEL_MARKER = " (Prism: "


def prism_voice_label(backend: str, voice: str) -> str:
    """One picker label for a Prism voice: ``Voice (Prism: Backend)``."""
    return f"{voice}{PRISM_LABEL_MARKER}{backend})"


def parse_prism_voice_label(label: str) -> Optional[tuple[str, str]]:
    """(backend, voice) from a picker label, or None for any other engine."""
    marker_at = label.rfind(PRISM_LABEL_MARKER)
    if marker_at < 0 or not label.endswith(")"):
        return None
    return label[marker_at + len(PRISM_LABEL_MARKER) : -1], label[:marker_at]


class LayeredSpeechOutput:
    """The platform output, plus 32-bit SAPI and Prism voices when present.

    The picker sees one list: native voices by their plain name, 32-bit
    voices with SAPI32_SUFFIX, Prism voices with a Prism label. Rate and
    volume go to every engine so switching voices keeps the settings;
    speech goes to the engine the chosen voice belongs to, falling back to
    the native output when that engine cannot speak. With neither helper
    nor library this is exactly the platform output it wraps.
    """

    def __init__(
        self,
        native: Any = None,
        sapi32: Any = None,
        prism: Any = None,
        native_factory: Any = None,
    ) -> None:
        self._native = native
        self._sapi32 = sapi32
        self._prism = prism
        self._native_factory = native_factory
        self._engine = "native"

    def _ensure_native(self) -> Any:
        if self._native is None and self._native_factory is not None:
            self._native = self._native_factory()
        return self._native

    def _ensure_sapi32(self) -> Any:
        if self._sapi32 is None:
            if sapi32_helper_path() is None:
                return None
            self._sapi32 = Sapi32Output()
        return self._sapi32

    def _ensure_prism(self) -> Any:
        if self._prism is None:
            try:
                import prism_speech
            except Exception:
                return None
            if prism_speech.prism_library_path() is None:
                return None
            self._prism = prism_speech.PrismOutput()
        return self._prism

    def list_voices(self) -> list[str]:
        voices: list[str] = []
        native = self._ensure_native()
        if native is not None:
            voices += list(native.list_voices())
        sapi32 = self._ensure_sapi32()
        if sapi32 is not None:
            try:
                voices += [name + SAPI32_SUFFIX for name in sapi32.list_voices()]
            except Exception:
                pass
        prism = self._ensure_prism()
        if prism is not None:
            try:
                voices += [prism_voice_label(backend, voice) for backend, voice in prism.voices()]
            except Exception:
                pass
        return voices

    def set_voice(self, label: str) -> None:
        prism_label = parse_prism_voice_label(label)
        if prism_label is not None:
            backend, voice = prism_label
            prism = self._ensure_prism()
            if prism is None:
                raise ValueError(f"Prism voices are not available: {label!r}")
            prism.set_voice(backend, voice)
            self._engine = "prism"
            return
        if label.endswith(SAPI32_SUFFIX):
            sapi32 = self._ensure_sapi32()
            if sapi32 is None:
                raise ValueError(f"32-bit voices are not available: {label!r}")
            sapi32.set_voice(label[: -len(SAPI32_SUFFIX)])
            self._engine = "sapi32"
            return
        native = self._ensure_native()
        if native is None:
            raise ValueError(f"No native speech output for voice {label!r}")
        native.set_voice(label)
        self._engine = "native"

    def set_rate(self, rate: int) -> None:
        native = self._ensure_native()
        if native is not None:
            try:
                native.set_rate(rate)
            except Exception:
                pass
        sapi32 = self._ensure_sapi32()
        if sapi32 is not None:
            sapi32.set_rate(rate)
        prism = self._ensure_prism()
        if prism is not None:
            try:
                prism.set_rate(rate)
            except Exception:
                pass

    def set_volume(self, volume: int) -> None:
        native = self._ensure_native()
        if native is not None:
            try:
                native.set_volume(volume)
            except Exception:
                pass
        sapi32 = self._ensure_sapi32()
        if sapi32 is not None:
            sapi32.set_volume(volume)
        prism = self._ensure_prism()
        if prism is not None:
            try:
                prism.set_volume(volume)
            except Exception:
                pass

    def speak(self, text: str, interrupt: bool = False) -> None:
        engines = {"sapi32": self._ensure_sapi32, "prism": self._ensure_prism}
        if self._engine in engines:
            engine = engines[self._engine]()
            if engine is not None:
                try:
                    engine.speak(text, interrupt)
                    return
                except Exception:
                    pass
        native = self._ensure_native()
        if native is not None:
            native.speak(text, interrupt)

    def silence(self) -> None:
        for ensure in (self._ensure_native, self._ensure_sapi32, self._ensure_prism):
            engine = ensure()
            if engine is not None:
                try:
                    engine.silence()
                except Exception:
                    pass


class WindowsSpeechOutput(LayeredSpeechOutput):
    """Layered speech on Windows: SAPI5 natively, helpers beside it."""

    def _ensure_native(self) -> Any:
        if self._native is None:
            from accessible_output2.outputs.sapi5 import SAPI5

            self._native = SAPI5()
        return self._native


class LinuxSpeechOutput(LayeredSpeechOutput):
    """Layered speech on Linux: Linda natively, with Speech Dispatcher
    behind it, and Prism beside them."""

    def _ensure_native(self) -> Any:
        if self._native is None:
            self._native = LindaFirstOutput()
        return self._native


def resolve_override(override: str, settings: SpeechSettings) -> bool:
    """Whether this conversation should speak, honor per-conversation choice."""
    if override == OVERRIDE_ON:
        return True
    if override == OVERRIDE_OFF:
        return False
    return settings.enabled and settings.speak_responses


class SystemSpeech:
    """One independent voice for BlindPilot's own announcements."""

    def __init__(self) -> None:
        self._output = None
        self._settings = SpeechSettings()
        self._lock = threading.Lock()

    def _ensure_output(self):
        if self._output is None:
            if sys.platform.startswith("linux"):
                self._output = LinuxSpeechOutput()
            elif sys.platform == "win32":
                self._output = WindowsSpeechOutput()
            else:
                # macOS has no native adapter here; Prism (VoiceOver) is
                # the speech, and without the library there is none.
                self._output = LayeredSpeechOutput()
        return self._output

    def apply(self, settings: SpeechSettings) -> None:
        """Store settings and push voice, rate and volume to the engine.

        Whatever ``enabled`` says: a preview, a voice reply and a conversation
        set to speak all speak while the general switch is off.
        """
        with self._lock:
            self._settings = settings
            try:
                output = self._ensure_output()
                if settings.voice:
                    output.set_voice(settings.voice)
                output.set_rate(settings.rate)
                output.set_volume(settings.volume)
            except Exception:
                pass

    def silence(self) -> None:
        """Stop what this voice is saying; the engines speak in the background."""
        try:
            if self._output is not None:
                self._output.silence()
        except Exception:
            pass

    def voices(self) -> list[str]:
        """Voices SAPI reports; empty when speech is unavailable."""
        try:
            return list(self._ensure_output().list_voices())
        except Exception:
            return []

    def speak(self, text: str, cancel) -> None:
        """Start speaking, unless cancelled. ``silence`` stops it once begun."""
        if not text or cancel.is_set():
            return
        try:
            output = self._ensure_output()
            output.speak(text)
            if cancel.is_set():  # Stop came while the engine was starting.
                output.silence()
        except Exception as error:
            # A speech failure used to vanish here, and a silent voice is
            # indistinguishable from nothing to say. The log is the one
            # place it can always be said; the text itself is never logged.
            logger.warning("system speech could not speak: %s", error)
