"""Sound-pack import, Earcons resolution, and speech overrides."""

from __future__ import annotations

import json
import zipfile

import pytest

import soundpacks
from earcons import Earcons
from system_speech import SpeechSettings, resolve_override


def _write_pack(path, files):
    with zipfile.ZipFile(path, "w") as bundle:
        for name, data in files.items():
            bundle.writestr(name, data)


def test_pack_import_installs_known_cues(tmp_path, monkeypatch):
    monkeypatch.setattr("earcons.platform.system", lambda: "Linux")
    pack = tmp_path / "pack.zip"
    _write_pack(pack, {"send.wav": b"send", "received.ogg": b"recv", "bonus.txt": b"?"})
    result = soundpacks.import_sound_pack(pack, tmp_path / "packs")
    assert result.folder.name == "pack"
    assert sorted(p.name for p in result.folder.iterdir()) == ["received.ogg", "send.wav"]
    assert "bonus.txt" in result.unknown


def test_pack_import_works_when_temp_is_another_filesystem(tmp_path, monkeypatch):
    """Linux /tmp is often tmpfs, so renaming the staged pack into place fails
    with EXDEV; the import must copy instead."""
    import errno
    import os

    def no_cross_device_rename(src, dst, *args, **kwargs):
        raise OSError(errno.EXDEV, "Invalid cross-device link", str(src))

    monkeypatch.setattr(os, "rename", no_cross_device_rename)
    monkeypatch.setattr(os, "replace", no_cross_device_rename)
    pack = tmp_path / "pack.zip"
    _write_pack(pack, {"send.wav": b"send"})
    result = soundpacks.import_sound_pack(pack, tmp_path / "packs")
    assert sorted(p.name for p in result.folder.iterdir()) == ["send.wav"]


def test_pack_import_rejects_traversal(tmp_path):
    pack = tmp_path / "evil.zip"
    _write_pack(pack, {"../escape.wav": b"x", "send.wav": b"s"})
    with pytest.raises(ValueError, match="safe name"):
        soundpacks.import_sound_pack(pack, tmp_path / "packs")


def test_pack_import_rejects_non_zip(tmp_path):
    bad = tmp_path / "bad.zip"
    bad.write_bytes(b"no")
    with pytest.raises(ValueError, match="not a sound-pack"):
        soundpacks.import_sound_pack(bad, tmp_path / "packs")


def test_pack_import_rejects_duplicate_name(tmp_path):
    pack = tmp_path / "pack.zip"
    _write_pack(pack, {"send.wav": b"s"})
    soundpacks.import_sound_pack(pack, tmp_path / "packs")
    with pytest.raises(ValueError, match="already exists"):
        soundpacks.import_sound_pack(pack, tmp_path / "packs")


def test_earcons_pack_and_override_resolution(tmp_path):
    builtin = tmp_path / "builtin"
    builtin.mkdir()
    (builtin / "send.wav").write_bytes(b"builtin-send")
    (builtin / "received.wav").write_bytes(b"builtin-recv")
    pack_folder = tmp_path / "pack"
    pack_folder.mkdir()
    (pack_folder / "send.wav").write_bytes(b"pack-send")
    player = Earcons(str(builtin), enabled=False)
    player.set_pack(str(pack_folder))
    assert player.send == str(pack_folder / "send.wav")
    assert player.received == str(builtin / "received.wav")  # fallback
    custom = tmp_path / "custom.wav"
    custom.write_bytes(b"custom")
    player.set_override("send", str(custom))
    assert player.send == str(custom)
    player.set_override("send", None)
    assert player.send == str(pack_folder / "send.wav")


def test_speech_override_resolution():
    settings = SpeechSettings(enabled=True, speak_responses=True)
    assert resolve_override("inherit", settings) is True
    assert resolve_override("on", SpeechSettings(enabled=False)) is True
    assert resolve_override("off", settings) is False
    assert resolve_override("inherit", SpeechSettings(enabled=False)) is False
    assert resolve_override("inherit", SpeechSettings(enabled=True, speak_responses=False)) is False


def test_speech_settings_round_trip(monkeypatch, tmp_path):
    from accessible_ai.storage import preferences

    path = tmp_path / "config.json"
    settings = SpeechSettings(enabled=True, voice="Voice A", rate=3, volume=80)
    preferences.save_config(
        path,
        {
            "system_speech": {
                "enabled": settings.enabled,
                "voice": settings.voice,
                "rate": settings.rate,
                "volume": settings.volume,
                "speak_responses": True,
            }
        },
    )
    loaded = json.loads(path.read_text(encoding="utf-8"))
    assert loaded["system_speech"]["voice"] == "Voice A"
    assert loaded["system_speech"]["rate"] == 3


def test_a_custom_error_sound_is_played(tmp_path):
    player = Earcons(str(tmp_path))
    played = []
    player._play_once = played.append
    custom = tmp_path / "mine.wav"
    custom.write_bytes(b"x")
    player.set_override("error", str(custom))
    player.play_error()
    assert played == [str(custom)]


def test_a_new_send_sound_also_replaces_the_per_backend_ones(tmp_path):
    (tmp_path / "send.wav").write_bytes(b"not a real wav")
    player = Earcons(str(tmp_path), enabled=False)
    assert player._send_for("codex") == player.send
    custom = tmp_path / "mine.wav"
    custom.write_bytes(b"x")
    player.set_override("send", str(custom))
    assert player._send_for("codex") == str(custom)


def test_windows_only_takes_the_sounds_it_can_play(tmp_path, monkeypatch):
    (tmp_path / "send.wav").write_bytes(b"x")
    monkeypatch.setattr("earcons.platform.system", lambda: "Windows")
    player = Earcons(str(tmp_path), enabled=False)
    custom = tmp_path / "mine.mp3"
    custom.write_bytes(b"x")
    player.set_override("send", str(custom))
    assert player.send == str(tmp_path / "send.wav")
    pack = tmp_path / "pack.zip"
    _write_pack(pack, {"send.mp3": b"s", "received.wav": b"r"})
    assert soundpacks.import_sound_pack(pack, tmp_path / "packs").unknown == ("send.mp3",)


def test_a_damaged_pack_says_so(tmp_path):
    pack = tmp_path / "pack.zip"
    _write_pack(pack, {"send.wav": b"sound sound sound"})
    data = pack.read_bytes()
    pack.write_bytes(data.replace(b"sound sound", b"sOund sound", 1))
    with pytest.raises(ValueError, match="damaged"):
        soundpacks.import_sound_pack(pack, tmp_path / "packs")


def test_the_chosen_voice_is_used_while_the_general_switch_is_off():
    from types import SimpleNamespace

    from system_speech import SystemSpeech

    seen = []
    speech = SystemSpeech()
    speech._output = SimpleNamespace(
        set_voice=lambda value: seen.append(value),
        set_rate=lambda value: seen.append(value),
        set_volume=lambda value: seen.append(value),
    )
    speech.apply(SpeechSettings(enabled=False, voice="Voice A", rate=3, volume=80))
    assert seen == ["Voice A", 3, 80]
