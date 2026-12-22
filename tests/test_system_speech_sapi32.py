# SPDX-License-Identifier: MIT
"""32-bit SAPI voices through BlindPilotSapi32: protocol, routing, picker labels.

The helper is a separate 32-bit process speaking one command per line; the
fake below plays that process from a script, so these tests pin the wire
format and the routing without needing a built helper or a sound card.
"""

from __future__ import annotations

import io

import pytest

import system_speech
from system_speech import (
    SAPI32_SUFFIX,
    Sapi32Output,
    WindowsSpeechOutput,
    sapi32_escape,
    sapi32_helper_path,
    sapi32_unescape,
)


def test_escaping_round_trips_tabs_newlines_and_backslashes():
    for text in ("plain", "tab\there", "line\nbreak", "back\\slash", "ends with\\"):
        assert sapi32_unescape(sapi32_escape(text)) == text
    assert sapi32_escape("a\tb\nc\\d\re") == "a\\tb\\nc\\\\de"
    assert sapi32_unescape("trailing\\") == "trailing\\"


def test_helper_path_honours_the_environment_override(monkeypatch):
    monkeypatch.setenv("BLINDPILOT_SAPI32_HELPER", "/somewhere/helper.exe")
    assert sapi32_helper_path() == "/somewhere/helper.exe"


class FakeStdin(io.StringIO):
    pass


class FakeProc:
    """A scripted helper: canned stdout, recorded stdin, never exits."""

    def __init__(self, replies: str) -> None:
        self.stdin = FakeStdin()
        self.stdout = io.StringIO(replies)
        self.killed = False

    def poll(self):
        return None

    def kill(self):
        self.killed = True


def _output(replies: str):
    proc = FakeProc(replies)
    started = {}

    def popen(argv, **kwargs):
        started["argv"] = argv
        started["kwargs"] = kwargs
        return proc

    return Sapi32Output(helper_path="helper.exe", popen=popen), proc, started


def test_list_voices_reads_until_end_and_unescapes():
    output, proc, started = _output("voice\tAlpha\nvoice\tBeta\\tGamma\nend\n")
    assert output.list_voices() == ["Alpha", "Beta\tGamma"]
    assert started["argv"] == ["helper.exe"]
    assert proc.stdin.getvalue() == "voices\n"


def test_set_voice_sends_escaped_name_and_reads_ok():
    output, proc, _started = _output("ok\n")
    output.set_voice("A\\B")
    assert proc.stdin.getvalue() == "voice\tA\\\\B\n"


def test_set_voice_error_becomes_a_value_error():
    output, _proc, _started = _output("error\tThere is no 32-bit voice called X.\n")
    with pytest.raises(ValueError, match="no 32-bit voice"):
        output.set_voice("X")


def test_dead_helper_is_dropped_and_restarted_next_time():
    procs = [FakeProc(""), FakeProc("voice\tBack\nend\n")]
    starts = []

    def popen(argv, **kwargs):
        starts.append(argv)
        return procs[len(starts) - 1]

    output = Sapi32Output(helper_path="helper.exe", popen=popen)
    assert output.list_voices() == []
    assert procs[0].killed
    assert output.list_voices() == ["Back"]
    assert len(starts) == 2


def test_speak_rate_volume_and_stop_are_tell_commands():
    output, proc, _started = _output("")
    output.set_rate(99)
    output.set_volume(-3)
    output.speak("hi\tthere", interrupt=True)
    output.silence()
    assert proc.stdin.getvalue().splitlines() == [
        "rate\t10",
        "volume\t0",
        "speak\t1\thi\\tthere",
        "stop",
    ]


class FakeNative:
    def __init__(self) -> None:
        self.voices = ["Native One"]
        self.voice = ""
        self.spoken: list[str] = []
        self.rates: list[int] = []
        self.silenced = 0

    def list_voices(self):
        return list(self.voices)

    def set_voice(self, name):
        self.voice = name

    def set_rate(self, rate):
        self.rates.append(rate)

    def set_volume(self, volume):
        pass

    def speak(self, text, interrupt=False):
        self.spoken.append(text)

    def silence(self):
        self.silenced += 1


class FakeSapi32:
    def __init__(self) -> None:
        self.voices = ["Old IBM"]
        self.voice = ""
        self.spoken: list[str] = []
        self.rates: list[int] = []

    def list_voices(self):
        return list(self.voices)

    def set_voice(self, name):
        self.voice = name

    def set_rate(self, rate):
        self.rates.append(rate)

    def set_volume(self, volume):
        pass

    def speak(self, text, interrupt=False):
        self.spoken.append(text)

    def silence(self):
        pass


def test_combined_picker_list_labels_only_the_32_bit_voices(monkeypatch):
    # A dev machine may have a real prism.dll in packaging/; these labels
    # are the sapi32 ones pinned here, so Prism stays out of this test.
    import prism_speech

    monkeypatch.setattr(prism_speech, "prism_library_path", lambda: None)
    output = WindowsSpeechOutput(native=FakeNative(), sapi32=FakeSapi32())
    assert output.list_voices() == ["Native One", "Old IBM" + SAPI32_SUFFIX]


def test_speech_routes_to_the_chosen_voices_engine():
    native, sapi32 = FakeNative(), FakeSapi32()
    output = WindowsSpeechOutput(native=native, sapi32=sapi32)
    output.set_voice("Native One")
    output.speak("native words")
    output.set_voice("Old IBM" + SAPI32_SUFFIX)
    output.speak("old words")
    assert native.spoken == ["native words"]
    assert sapi32.spoken == ["old words"]
    assert sapi32.voice == "Old IBM"


def test_rate_reaches_both_engines():
    native, sapi32 = FakeNative(), FakeSapi32()
    output = WindowsSpeechOutput(native=native, sapi32=sapi32)
    output.set_rate(3)
    assert native.rates == [3]
    assert sapi32.rates == [3]


def test_suffix_voice_without_helper_is_a_clear_error(monkeypatch):
    output = WindowsSpeechOutput(native=FakeNative(), sapi32=None)
    monkeypatch.setattr(system_speech, "sapi32_helper_path", lambda: None)
    with pytest.raises(ValueError, match="not available"):
        output.set_voice("Old IBM" + SAPI32_SUFFIX)
