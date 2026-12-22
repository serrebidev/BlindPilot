"""System speech through the Prism library (https://github.com/ethindp/prism).

Prism speaks through whichever screen reader or synthesizer is running --
NVDA, JAWS, SAPI, OneCore, Orca, Speech Dispatcher, VoiceOver on macOS --
behind one small C API. BlindPilot ships the library beside the app
(``packaging/prism.dll`` / ``libprism.dylib`` / ``libprism.so``, built from
the pinned source in tools/prism) and offers its backends in the System
Speech voice picker beside the platform's own output, so a voice choice
remembers its engine the way the 32-bit SAPI voices do.

Everything here is optional by construction: no library file, no context,
a backend that will not initialize -- each falls back to "no Prism voices"
rather than failing speech that works today. Calls are serialized on one
lock; Prism contexts are not documented thread-safe, and system speech is
short utterances, so serializing costs nothing a listener would notice.

Copyright (c) 2026 BlindPilot contributors.
Based on the Prism C API by Ethan Dividend (MPL-2.0); see prism.h there for
the exact signatures this file binds.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import ctypes
import os
import sys
import threading
from pathlib import Path
from typing import Any, Optional

PRISM_OK = 0
_PRISM_ALREADY_INITIALIZED = 15
_PRISM_BACKEND_INVALID = 0

_FEATURE_OUTPUT = 1 << 5
_FEATURE_STOP = 1 << 7
_FEATURE_SET_VOLUME = 1 << 10
_FEATURE_SET_RATE = 1 << 12
_FEATURE_COUNT_VOICES = 1 << 17
_FEATURE_SET_VOICE = 1 << 21

_LIBRARY_BY_PLATFORM = {
    "win32": "prism.dll",
    "darwin": "libprism.dylib",
}


def library_filename() -> str:
    if sys.platform.startswith("linux"):
        return "libprism.so"
    return _LIBRARY_BY_PLATFORM.get(sys.platform, "prism.dll")


def prism_library_path() -> Optional[str]:
    """Where libprism lives, or None when this build does not ship it.

    BLINDPILOT_PRISM_LIB overrides everything (tests and a hand-built
    library both use it). A packaged build finds it in PyInstaller's data
    folder or beside the executable; a source run finds the freshly built
    copy under packaging/.
    """
    override = os.environ.get("BLINDPILOT_PRISM_LIB")
    if override:
        return override
    filename = library_filename()
    candidates = [Path(__file__).resolve().parent / "packaging" / filename]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / filename)
    candidates.append(Path(sys.executable).resolve().parent / filename)
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


class _PrismConfig(ctypes.Structure):
    # Layout from prism.h: a version byte, then pointers at their natural
    # alignment, three u32 knobs, one bool, and the baseline callback.
    _fields_ = [
        ("version", ctypes.c_uint8),
        ("registry", ctypes.c_void_p),
        ("availability_callback", ctypes.c_void_p),
        ("availability_userdata", ctypes.c_void_p),
        ("availability_poll_interval_ms", ctypes.c_uint32),
        ("availability_debounce_samples", ctypes.c_uint32),
        ("availability_backoff_max_ms", ctypes.c_uint32),
        ("availability_auto_power_manage", ctypes.c_bool),
        ("availability_baseline_callback", ctypes.c_void_p),
    ]


def _bind(lib: Any) -> None:
    """Restype/argtype for every function used below, in one place."""
    void_p = ctypes.c_void_p
    lib.prism_config_init.restype = _PrismConfig
    lib.prism_config_init.argtypes = []
    lib.prism_init.restype = void_p
    lib.prism_init.argtypes = [ctypes.POINTER(_PrismConfig)]
    lib.prism_shutdown.restype = None
    lib.prism_shutdown.argtypes = [void_p]
    lib.prism_registry_count.restype = ctypes.c_size_t
    lib.prism_registry_count.argtypes = [void_p]
    lib.prism_registry_id_at.restype = ctypes.c_uint64
    lib.prism_registry_id_at.argtypes = [void_p, ctypes.c_size_t]
    lib.prism_registry_id.restype = ctypes.c_uint64
    lib.prism_registry_id.argtypes = [void_p, ctypes.c_char_p]
    lib.prism_registry_name.restype = ctypes.c_char_p
    lib.prism_registry_name.argtypes = [void_p, ctypes.c_uint64]
    lib.prism_registry_create.restype = void_p
    lib.prism_registry_create.argtypes = [void_p, ctypes.c_uint64]
    lib.prism_registry_create_best.restype = void_p
    lib.prism_registry_create_best.argtypes = [void_p]
    lib.prism_backend_free.restype = None
    lib.prism_backend_free.argtypes = [void_p]
    lib.prism_backend_name.restype = ctypes.c_char_p
    lib.prism_backend_name.argtypes = [void_p]
    lib.prism_backend_get_features.restype = ctypes.c_uint64
    lib.prism_backend_get_features.argtypes = [void_p]
    lib.prism_backend_initialize.restype = ctypes.c_int
    lib.prism_backend_initialize.argtypes = [void_p]
    for name in ("prism_backend_speak", "prism_backend_output"):
        fn = getattr(lib, name)
        fn.restype = ctypes.c_int
        fn.argtypes = [void_p, ctypes.c_char_p, ctypes.c_bool]
    lib.prism_backend_stop.restype = ctypes.c_int
    lib.prism_backend_stop.argtypes = [void_p]
    for name in ("prism_backend_set_volume", "prism_backend_set_rate"):
        fn = getattr(lib, name)
        fn.restype = ctypes.c_int
        fn.argtypes = [void_p, ctypes.c_float]
    lib.prism_backend_count_voices.restype = ctypes.c_int
    lib.prism_backend_count_voices.argtypes = [void_p, ctypes.POINTER(ctypes.c_size_t)]
    lib.prism_backend_get_voice_name.restype = ctypes.c_int
    lib.prism_backend_get_voice_name.argtypes = [
        void_p,
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_char_p),
    ]
    lib.prism_backend_set_voice.restype = ctypes.c_int
    lib.prism_backend_set_voice.argtypes = [void_p, ctypes.c_size_t]


class PrismOutput:
    """The SAPI-shaped adapter over one Prism context.

    Backends are created on first use and kept: creating one is the
    expensive part, and a screen-reader backend is a connection, not a
    per-utterance resource. The best backend (Prism's own choice) serves
    until a voice from a named backend is picked.
    """

    def __init__(self, library: Any = None, path: Optional[str] = None) -> None:
        self._library = library
        self._path = path if path is not None else prism_library_path()
        self._ctx: Any = None
        self._backends: dict[str, Any] = {}
        self._best: Any = None
        self._selected: Optional[str] = None
        self._rate = 0
        self._volume = 100
        self._voices_cache: Optional[list[tuple[str, str]]] = None
        # RLock: voices() holds it while calling backend_names(), which
        # takes it again.
        self._lock = threading.RLock()

    # -- lifecycle ------------------------------------------------------------

    def _lib(self) -> Any:
        if self._library is None:
            if not self._path:
                raise RuntimeError("Prism is not part of this build.")
            self._library = ctypes.CDLL(self._path)
            _bind(self._library)
        return self._library

    def _context(self) -> Any:
        if self._ctx is None:
            lib = self._lib()
            config = lib.prism_config_init()
            ctx = lib.prism_init(ctypes.byref(config))
            if not ctx:
                raise RuntimeError("Prism did not start.")
            self._ctx = ctx
        return self._ctx

    def close(self) -> None:
        with self._lock:
            lib = self._library
            if lib is not None:
                for backend in list(self._backends.values()):
                    lib.prism_backend_free(backend)
                if self._best is not None:
                    lib.prism_backend_free(self._best)
            self._backends = {}
            self._best = None
            if self._ctx is not None and lib is not None:
                lib.prism_shutdown(self._ctx)
            self._ctx = None
            self._selected = None
            self._voices_cache = None

    def _backend(self, name: str) -> Any:
        """The named backend, created and initialized on first use."""
        if name in self._backends:
            return self._backends[name]
        lib = self._lib()
        ctx = self._context()
        backend_id = lib.prism_registry_id(ctx, name.encode("utf-8"))
        if backend_id == _PRISM_BACKEND_INVALID:
            raise ValueError(f"No Prism backend called {name!r}.")
        backend = lib.prism_registry_create(ctx, backend_id)
        if not backend:
            raise RuntimeError(f"Prism backend {name} is not available.")
        if lib.prism_backend_initialize(backend) != PRISM_OK:
            lib.prism_backend_free(backend)
            raise RuntimeError(f"Prism backend {name} did not start.")
        self._backends[name] = backend
        self._apply_rate_volume(backend)
        return backend

    def _best_backend(self) -> Any:
        if self._best is None:
            lib = self._lib()
            # create_best returns an initialized backend (FastChat relies on
            # the same), so no initialize call here.
            self._best = lib.prism_registry_create_best(self._context())
            if not self._best:
                raise RuntimeError("No Prism backend is available.")
            self._apply_rate_volume(self._best)
        return self._best

    def _apply_rate_volume(self, backend: Any) -> None:
        lib = self._lib()
        features = lib.prism_backend_get_features(backend)
        if features & _FEATURE_SET_RATE:
            lib.prism_backend_set_rate(backend, ctypes.c_float(1.0 + self._rate / 10.0))
        if features & _FEATURE_SET_VOLUME:
            lib.prism_backend_set_volume(backend, ctypes.c_float(self._volume / 100.0))

    def _features(self, backend: Any) -> int:
        return int(self._lib().prism_backend_get_features(backend))

    # -- picker data ------------------------------------------------------------

    def backend_names(self) -> list[str]:
        with self._lock:
            try:
                lib = self._lib()
                ctx = self._context()
                names: list[str] = []
                for index in range(lib.prism_registry_count(ctx)):
                    backend_id = lib.prism_registry_id_at(ctx, index)
                    raw = lib.prism_registry_name(ctx, backend_id)
                    if raw:
                        names.append(raw.decode("utf-8", "replace"))
                return names
            except Exception:
                return []

    def voices(self) -> list[tuple[str, str]]:
        """(backend, voice) for every backend that starts and lists voices.

        Screen-reader backends (NVDA, JAWS) delegate voicing to the reader
        itself and report no voices; synthesizer backends (SAPI, OneCore)
        list theirs. A backend that costs a long start (a COM launch) is
        created once here and kept for speaking.
        """
        with self._lock:
            if self._voices_cache is not None:
                return list(self._voices_cache)
            found: list[tuple[str, str]] = []
            for name in self.backend_names():
                try:
                    backend = self._backend(name)
                except Exception:
                    continue
                found += [(name, voice) for voice in self._voice_names(backend)]
            self._voices_cache = found
            return list(found)

    def _voice_names(self, backend: Any) -> list[str]:
        features = self._features(backend)
        if not features & _FEATURE_COUNT_VOICES:
            return []
        lib = self._lib()
        count = ctypes.c_size_t(0)
        if lib.prism_backend_count_voices(backend, ctypes.byref(count)) != PRISM_OK:
            return []
        names: list[str] = []
        for index in range(count.value):
            raw = ctypes.c_char_p()
            if (
                lib.prism_backend_get_voice_name(backend, index, ctypes.byref(raw)) == PRISM_OK
                and raw.value
            ):
                names.append(raw.value.decode("utf-8", "replace"))
        return names

    # -- the SAPI-shaped surface --------------------------------------------------

    def set_voice(self, backend_name: str, voice_name: str) -> None:
        with self._lock:
            backend = self._backend(backend_name)
            self._selected = backend_name
            if not voice_name or not self._features(backend) & _FEATURE_SET_VOICE:
                return
            names = self._voice_names(backend)
            if voice_name not in names:
                raise ValueError(f"Prism backend {backend_name} has no voice {voice_name!r}.")
            self._lib().prism_backend_set_voice(backend, names.index(voice_name))

    def set_rate(self, rate: int) -> None:
        with self._lock:
            self._rate = max(-10, min(10, int(rate)))
            for backend in self._known_backends():
                if self._features(backend) & _FEATURE_SET_RATE:
                    self._lib().prism_backend_set_rate(
                        backend, ctypes.c_float(1.0 + self._rate / 10.0)
                    )

    def set_volume(self, volume: int) -> None:
        with self._lock:
            self._volume = max(0, min(100, int(volume)))
            for backend in self._known_backends():
                if self._features(backend) & _FEATURE_SET_VOLUME:
                    self._lib().prism_backend_set_volume(
                        backend, ctypes.c_float(self._volume / 100.0)
                    )

    def _known_backends(self) -> list[Any]:
        known = list(self._backends.values())
        if self._best is not None:
            known.append(self._best)
        return known

    def speak(self, text: str, interrupt: bool = False) -> None:
        if not text:
            return
        with self._lock:
            backend = self._backend(self._selected) if self._selected else self._best_backend()
            lib = self._lib()
            raw = text.encode("utf-8")
            if self._features(backend) & _FEATURE_OUTPUT:
                result = lib.prism_backend_output(backend, raw, interrupt)
            else:
                result = lib.prism_backend_speak(backend, raw, interrupt)
            if result != PRISM_OK:
                raise RuntimeError(f"Prism could not speak ({result}).")

    def silence(self) -> None:
        with self._lock:
            for backend in self._known_backends():
                if self._features(backend) & _FEATURE_STOP:
                    try:
                        self._lib().prism_backend_stop(backend)
                    except Exception:
                        pass
