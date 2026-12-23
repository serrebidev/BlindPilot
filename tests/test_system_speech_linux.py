"""Linux system speech: Speech Dispatcher voices, beside Orca.

BlindPilot speaks on Linux through Speech Dispatcher directly, with a
voice, rate and volume of its own. The live list is only read when a
server answers -- CI has no Speech Dispatcher, so that test skips --
while the label, filtering and mapping logic is unit-tested here with
a fake client that stands in for the server.
"""

from __future__ import annotations

import logging
import threading

import pytest

import system_speech
from system_speech import (
    LindaFirstOutput,
    LindaNotHeard,
    LindaOutput,
    SpeechdOutput,
    SystemSpeech,
    collect_speechd_voices,
    linda_timeout,
    parse_speechd_voice_label,
    primary_language,
    speechd_rate,
    speechd_voice_label,
    speechd_volume,
    user_language,
)


class FakeSpeechdClient:
    """One Speech Dispatcher client, with two modules' voices in memory."""

    def __init__(self):
        self.module = "espeak-ng"
        self.modules = ["espeak-ng", "rhvoice"]
        self.voices = {
            "espeak-ng": [
                ("English (America)", "en-US", "none"),
                ("English (America)+Max", "en-US", "Max"),
                ("Deutsch+Max", "de-DE", "Max"),
                ("Deutsch", "de-DE", "none"),
            ],
            "rhvoice": [("Alan", "en-GB", "none"), ("Aleksandr", "ru-RU", "none")],
        }
        self.priority = None
        self.spoken = []
        self.cancelled = 0
        self.rate = None
        self.volume = None
        self.synthesis_voice = None

    def get_output_module(self):
        return self.module

    def set_output_module(self, name):
        assert name in self.modules
        self.module = name

    def list_output_modules(self):
        return tuple(self.modules)

    def list_synthesis_voices(self):
        return tuple(self.voices[self.module])

    def set_synthesis_voice(self, name):
        self.synthesis_voice = name

    def set_priority(self, priority):
        self.priority = priority

    def speak(self, text):
        self.spoken.append(text)

    def cancel(self):
        self.cancelled += 1

    def set_rate(self, value):
        self.rate = value

    def set_volume(self, value):
        self.volume = value


def test_voice_labels_name_the_module_and_language():
    """Names repeat across modules, so a label is ``Name (module,
    language)`` -- and it parses back into the name and the module."""
    label = speechd_voice_label("Alan", "rhvoice", "en-GB")
    assert label == "Alan (rhvoice, en-GB)"
    assert parse_speechd_voice_label(label) == ("Alan", "rhvoice")
    assert parse_speechd_voice_label("Alan") is None
    assert speechd_voice_label("Alan", "rhvoice", "") == "Alan (rhvoice)"


def test_collect_voices_puts_the_users_language_first_and_filters_variants():
    """Every module's voices, the user's language first: espeak-ng's
    variant combinations are kept only for that language, or the list
    would run to thousands, while plain voices are kept for all."""
    client = FakeSpeechdClient()
    labels = collect_speechd_voices(client, language="en")
    assert labels == [
        "Alan (rhvoice, en-GB)",
        "English (America) (espeak-ng, en-US)",
        "English (America)+Max (espeak-ng, en-US)",
        "Aleksandr (rhvoice, ru-RU)",
        "Deutsch (espeak-ng, de-DE)",
    ]
    assert "Deutsch+Max (espeak-ng, de-DE)" not in labels
    assert client.module == "espeak-ng"  # The starting module is restored.


def test_user_language_comes_from_the_locale_environment():
    """The language that sorts first is read from the locale variables,
    in order, reduced to its primary code."""
    assert user_language({"LANG": "en_US.UTF-8"}) == "en"
    assert user_language({"LC_MESSAGES": "fr-FR", "LANG": "en_US"}) == "fr"
    assert user_language({"LANG": "C"}) == "en"
    assert primary_language("de_DE@euro") == "de"


def test_rate_and_volume_map_onto_speech_dispatchers_range():
    """BlindPilot's rate is -10..10 with 0 normal and its volume is
    0..100; Speech Dispatcher takes -100..100 for both, 0 normal rate
    and full volume at the top. Out-of-range values clamp."""
    assert speechd_rate(-10) == -100
    assert speechd_rate(0) == 0
    assert speechd_rate(10) == 100
    assert speechd_rate(99) == 100
    assert speechd_volume(0) == -100
    assert speechd_volume(50) == 0
    assert speechd_volume(100) == 100
    assert speechd_volume(999) == 100


def test_the_output_adapter_applies_voice_rate_and_volume():
    """Choosing a labelled voice checks it against its module, sets the
    module and the voice, and rate and volume arrive mapped."""
    client = FakeSpeechdClient()
    output = SpeechdOutput(client)
    assert "Alan (rhvoice, en-GB)" in output.list_voices()
    output.set_voice("Alan (rhvoice, en-GB)")
    assert client.module == "rhvoice"
    assert client.synthesis_voice == "Alan"
    output.set_rate(5)
    output.set_volume(75)
    assert client.rate == 50
    assert client.volume == 50
    with pytest.raises(ValueError):
        output.set_voice("Nobody (rhvoice, en-GB)")


def test_speak_uses_message_priority_and_cancel_is_ours_only():
    """Speech goes at message priority, so sentences queue and Orca does
    not cut them off; cancelling cancels this client, and no other."""
    client = FakeSpeechdClient()
    output = SpeechdOutput(client)
    output.speak("A sentence.")
    assert client.priority == "message"
    assert client.spoken == ["A sentence."]
    output.silence()
    assert client.cancelled == 1


def test_system_speech_on_linux_goes_through_speech_dispatcher(monkeypatch):
    """With the platform read as Linux, SystemSpeech's output is the
    Speech Dispatcher adapter, not SAPI."""
    monkeypatch.setattr(system_speech.sys, "platform", "linux")
    client = FakeSpeechdClient()
    monkeypatch.setattr(system_speech, "SpeechdOutput", lambda: SpeechdOutput(client))
    # The layered Linux output also layers Prism and (on a Windows dev
    # box) finds the 32-bit helper; keep both out of this test.
    monkeypatch.setattr(system_speech, "sapi32_helper_path", lambda: None)
    prim = pytest.importorskip("prism_speech", reason="prism_speech not importable")
    monkeypatch.setattr(prim, "prism_library_path", lambda: None)
    speech = SystemSpeech()
    assert "Alan (rhvoice, en-GB)" in speech.voices()
    speech.speak("Hello.", threading.Event())
    assert client.spoken == ["Hello."]


class FakeLindaProc:
    """One scripted ``linda say`` process."""

    def __init__(self, code=0, err=b""):
        self.returncode = None
        self._code = code
        self._err = err
        self.argv = None
        self.terminated = False

    def communicate(self, timeout=None):
        self.returncode = self._code
        return b"", self._err

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = -15

    def kill(self):
        self.returncode = -9


class FakeLindaPopen:
    def __init__(self, code=0, err=b""):
        self._code = code
        self._err = err
        self.calls = []

    def __call__(self, argv, **kwargs):
        proc = FakeLindaProc(self._code, self._err)
        proc.argv = argv
        self.calls.append(argv)
        return proc


class FakeLinda:
    """A Linda output that speaks, or reports it could not."""

    def __init__(self, error=None):
        self.spoken = []
        self.error = error
        self.silenced = 0

    def speak(self, text, interrupt=False):
        if self.error is not None:
            raise self.error
        self.spoken.append(text)

    def silence(self):
        self.silenced += 1


def test_linda_speaks_with_lindas_own_voice_and_settings():
    """``linda say`` is handed the text and a timeout, nothing else:
    no voice, rate or volume of BlindPilot's, because speaking through
    Linda means Linda's own configuration rules what is heard."""
    popen = FakeLindaPopen()
    output = LindaOutput(path="/usr/local/bin/linda", popen=popen)
    output.speak("Hello there.")
    assert popen.calls == [
        ["/usr/local/bin/linda", "say", "--timeout", "30", "--", "Hello there."]
    ]
    assert linda_timeout("x" * 10) == 30.0
    assert linda_timeout("x" * 1000) == 200.0
    assert linda_timeout("x" * 100000) == 900.0


@pytest.mark.parametrize("code", [2, 3, 4])
def test_linda_codes_that_mean_nothing_was_heard_raise(code):
    """A mistake in the request, a synthesizer that did not load and
    audio that could not be set up all mean the text was not heard, so
    the caller can fall back to Speech Dispatcher for that utterance."""
    popen = FakeLindaPopen(code=code, err=b"linda say: it failed\n")
    output = LindaOutput(path="/usr/local/bin/linda", popen=popen)
    with pytest.raises(LindaNotHeard):
        output.speak("Hello there.")


@pytest.mark.parametrize("code", [1, 5, 6])
def test_linda_codes_after_speech_started_do_not_raise(code, caplog):
    """An error after speech started, a timeout and an interruption
    mean the text may have been heard in part: falling back would say
    it twice, so these are logged and left spoken."""
    popen = FakeLindaPopen(code=code, err=b"linda say: stopped\n")
    output = LindaOutput(path="/usr/local/bin/linda", popen=popen)
    with caplog.at_level(logging.WARNING, logger="blindpilot.system_speech"):
        output.speak("Hello there.")
    assert any(f"exited {code}" in record.getMessage() for record in caplog.records)


def test_linda_missing_from_the_path_raises_not_heard(monkeypatch):
    """No linda on the path is the ordinary case on most machines, and
    it is a fallback like any other, not an error."""
    monkeypatch.setattr(system_speech.shutil, "which", lambda _name: None)
    output = LindaOutput(popen=FakeLindaPopen())
    with pytest.raises(LindaNotHeard):
        output.speak("Hello there.")


def test_linux_speech_prefers_linda_and_falls_back_per_utterance():
    """Linda speaks while it can; the utterance it reports unheard,
    and only that one, goes to Speech Dispatcher instead."""
    linda = FakeLinda()
    client = FakeSpeechdClient()
    output = LindaFirstOutput(linda=linda, speechd=SpeechdOutput(client))
    output.speak("One.")
    assert linda.spoken == ["One."]
    assert client.spoken == []
    linda.error = LindaNotHeard("linda say exited 3: no synthesizer")
    output.speak("Two.")
    assert linda.spoken == ["One."]
    assert client.spoken == ["Two."]
    output.silence()
    assert linda.silenced == 1
    assert client.cancelled == 1


def test_a_chosen_voice_chooses_speech_dispatcher():
    """The voices BlindPilot offers on Linux are Speech Dispatcher
    labels, so picking one is picking Speech Dispatcher; Linda speaks
    only while no voice has been chosen."""
    linda = FakeLinda()
    client = FakeSpeechdClient()
    output = LindaFirstOutput(linda=linda, speechd=SpeechdOutput(client))
    assert "Alan (rhvoice, en-GB)" in output.list_voices()
    output.set_voice("Alan (rhvoice, en-GB)")
    output.speak("Three.")
    assert client.spoken == ["Three."]
    assert linda.spoken == []


def test_system_speech_on_linux_speaks_through_linda_first(monkeypatch):
    """End to end through SystemSpeech on Linux: with Linda there, it
    speaks, and Speech Dispatcher is not asked to."""
    monkeypatch.setattr(system_speech.sys, "platform", "linux")
    linda = FakeLinda()
    monkeypatch.setattr(system_speech, "LindaOutput", lambda: linda)
    client = FakeSpeechdClient()
    monkeypatch.setattr(system_speech, "SpeechdOutput", lambda: SpeechdOutput(client))
    monkeypatch.setattr(system_speech, "sapi32_helper_path", lambda: None)
    prim = pytest.importorskip("prism_speech", reason="prism_speech not importable")
    monkeypatch.setattr(prim, "prism_library_path", lambda: None)
    speech = SystemSpeech()
    speech.speak("Hello.", threading.Event())
    assert linda.spoken == ["Hello."]
    assert client.spoken == []


def test_live_voices_skip_when_no_server_is_reachable():
    """The real list, when Speech Dispatcher answers; skipped, not
    failed, where no server can be reached (as in CI)."""
    try:
        import speechd
    except ImportError:
        pytest.skip("python3-speechd is not installed")
    try:
        client = speechd.SSIPClient("BlindPilot-test")
    except Exception:
        pytest.skip("no Speech Dispatcher server is reachable")
    try:
        labels = collect_speechd_voices(client)
    finally:
        client.close()
    assert isinstance(labels, list)
