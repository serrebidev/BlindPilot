# SPDX-License-Identifier: MIT
"""Prism system speech: ctypes binding behavior and layered picker routing.

The fake library below plays prism.dll from a script: two backends, one
with voices and output support, one screen-reader style with neither.
"""

from __future__ import annotations

import ctypes

import pytest

import prism_speech
import system_speech
from prism_speech import PrismOutput
from system_speech import LayeredSpeechOutput, parse_prism_voice_label, prism_voice_label

OUTPUT = 1 << 5
STOP = 1 << 7
SET_VOLUME = 1 << 10
SET_RATE = 1 << 12
COUNT_VOICES = 1 << 17
SET_VOICE = 1 << 21


class FakeLib:
    def __init__(self) -> None:
        self.names = {10: b"SAPI", 11: b"NVDA"}
        self.features = {
            510: OUTPUT | STOP | SET_VOLUME | SET_RATE | COUNT_VOICES | SET_VOICE,
            511: OUTPUT | STOP,
        }
        self.voice_lists = {510: [b"Alpha", b"Beta"], 511: []}
        self.calls: list[tuple] = []

    # context
    def prism_config_init(self):
        return prism_speech._PrismConfig()

    def prism_init(self, _cfg):
        self.calls.append(("init",))
        return 111

    def prism_shutdown(self, _ctx):
        self.calls.append(("shutdown",))

    # registry
    def prism_registry_count(self, _ctx):
        return 2

    def prism_registry_id_at(self, _ctx, index):
        return 10 + index

    def prism_registry_name(self, _ctx, backend_id):
        return self.names[backend_id]

    def prism_registry_id(self, _ctx, raw_name):
        for backend_id, name in self.names.items():
            if name == raw_name:
                return backend_id
        return 0

    def prism_registry_create(self, _ctx, backend_id):
        self.calls.append(("create", backend_id))
        return 500 + backend_id

    def prism_registry_create_best(self, _ctx):
        self.calls.append(("create_best",))
        return 511  # the NVDA-style backend, already initialized

    def prism_backend_free(self, backend):
        self.calls.append(("free", backend))

    def prism_backend_name(self, backend):
        return self.names[backend - 500] if backend >= 500 else b"NVDA"

    def prism_backend_get_features(self, backend):
        return self.features[backend]

    def prism_backend_initialize(self, backend):
        self.calls.append(("initialize", backend))
        return 0

    def prism_backend_speak(self, backend, text, interrupt):
        self.calls.append(("speak", backend, text, interrupt))
        return 0

    def prism_backend_output(self, backend, text, interrupt):
        self.calls.append(("output", backend, text, interrupt))
        return 0

    def prism_backend_stop(self, backend):
        self.calls.append(("stop", backend))
        return 0

    def prism_backend_set_volume(self, backend, volume):
        self.calls.append(("set_volume", backend, volume))
        return 0

    def prism_backend_set_rate(self, backend, rate):
        self.calls.append(("set_rate", backend, rate))
        return 0

    def prism_backend_count_voices(self, backend, out):
        ctypes.cast(out, ctypes.POINTER(ctypes.c_size_t)).contents.value = len(
            self.voice_lists[backend]
        )
        return 0

    def prism_backend_get_voice_name(self, backend, index, out):
        ctypes.cast(out, ctypes.POINTER(ctypes.c_char_p)).contents.value = self.voice_lists[
            backend
        ][index]
        return 0

    def prism_backend_set_voice(self, backend, index):
        self.calls.append(("set_voice", backend, index))
        return 0


def _prism() -> tuple[PrismOutput, FakeLib]:
    lib = FakeLib()
    return PrismOutput(library=lib), lib


def test_backend_names_come_from_the_registry():
    output, _lib = _prism()
    assert output.backend_names() == ["SAPI", "NVDA"]


def test_voices_list_only_backends_that_have_them():
    output, _lib = _prism()
    assert output.voices() == [("SAPI", "Alpha"), ("SAPI", "Beta")]
    # Cached: a second ask does not recreate backends.
    assert output.voices() == [("SAPI", "Alpha"), ("SAPI", "Beta")]


def test_speak_uses_output_where_supported_and_best_by_default():
    output, lib = _prism()
    output.speak("hello")
    assert ("speak", 511, b"hello", False) in lib.calls or (
        "output",
        511,
        b"hello",
        False,
    ) in lib.calls


def test_set_voice_selects_backend_and_voice_index():
    output, lib = _prism()
    output.set_voice("SAPI", "Beta")
    output.speak("words")
    assert ("set_voice", 510, 1) in lib.calls
    assert ("output", 510, b"words", False) in lib.calls


def test_unknown_voice_is_rejected():
    output, _lib = _prism()
    with pytest.raises(ValueError, match="no voice"):
        output.set_voice("SAPI", "Nope")


def test_rate_and_volume_map_onto_prism_floats():
    output, lib = _prism()
    output.set_voice("SAPI", "Alpha")
    output.set_rate(10)
    output.set_volume(50)
    rates = [c for c in lib.calls if c[0] == "set_rate"]
    volumes = [c for c in lib.calls if c[0] == "set_volume"]

    def number(call) -> float:
        value = call[2]
        return float(value.value if hasattr(value, "value") else value)

    assert rates and abs(number(rates[-1]) - 2.0) < 1e-6
    assert volumes and abs(number(volumes[-1]) - 0.5) < 1e-6


def test_close_frees_backends_and_shuts_down_once():
    output, lib = _prism()
    output.voices()
    output.close()
    output.close()
    assert lib.calls.count(("shutdown",)) == 1
    assert ("free", 510) in lib.calls


def test_library_path_env_override(monkeypatch):
    monkeypatch.setenv("BLINDPILOT_PRISM_LIB", "/somewhere/prism.dll")
    assert prism_speech.prism_library_path() == "/somewhere/prism.dll"


def test_prism_labels_round_trip():
    label = prism_voice_label("Speech Dispatcher", "Voice (weird)")
    assert parse_prism_voice_label(label) == ("Speech Dispatcher", "Voice (weird)")
    assert parse_prism_voice_label("Plain Voice") is None
    assert parse_prism_voice_label("Voice (32-bit SAPI)") is None


class FakeNative:
    def __init__(self) -> None:
        self.spoken: list[str] = []
        self.voice = ""

    def list_voices(self):
        return ["Native One"]

    def set_voice(self, name):
        self.voice = name

    def set_rate(self, rate):
        pass

    def set_volume(self, volume):
        pass

    def speak(self, text, interrupt=False):
        self.spoken.append(text)

    def silence(self):
        pass


def test_layered_picker_includes_prism_voices_last(monkeypatch):
    monkeypatch.setattr(system_speech, "sapi32_helper_path", lambda: None)
    prism, _lib = _prism()
    output = LayeredSpeechOutput(native=FakeNative(), prism=prism)
    voices = output.list_voices()
    assert voices[0] == "Native One"
    assert "Alpha (Prism: SAPI)" in voices
    assert "Beta (Prism: SAPI)" in voices


def test_layered_speech_routes_to_prism_when_selected():
    native = FakeNative()
    prism, lib = _prism()
    output = LayeredSpeechOutput(native=native, prism=prism)
    output.set_voice("Alpha (Prism: SAPI)")
    output.speak("via prism")
    assert native.spoken == []
    assert ("output", 510, b"via prism", False) in lib.calls


def test_layered_speech_falls_back_to_native_when_prism_fails(monkeypatch):
    monkeypatch.setattr(system_speech, "sapi32_helper_path", lambda: None)
    native = FakeNative()

    class BrokenPrism:
        def voices(self):
            return [("SAPI", "Alpha")]

        def set_voice(self, backend, voice):
            pass

        def set_rate(self, rate):
            pass

        def set_volume(self, volume):
            pass

        def speak(self, text, interrupt=False):
            raise RuntimeError("nope")

        def silence(self):
            pass

    output = LayeredSpeechOutput(native=native, prism=BrokenPrism())
    output.set_voice("Alpha (Prism: SAPI)")
    output.speak("fallback words")
    assert native.spoken == ["fallback words"]


def test_no_prism_library_means_no_prism_voices(monkeypatch):
    monkeypatch.setattr(system_speech, "sapi32_helper_path", lambda: None)
    monkeypatch.setattr(prism_speech, "prism_library_path", lambda: None)
    output = LayeredSpeechOutput(native=FakeNative())
    assert output.list_voices() == ["Native One"]
