"""Hear and Change Sounds: every cue by name, played or given a file."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

wx = pytest.importorskip("wx")

import sound_dialogs  # noqa: E402


def test_hearing_changing_and_saving(wx_app, monkeypatch, tmp_path):
    own = tmp_path / "ding.wav"
    own.write_bytes(b"RIFF")
    said, played, saved, set_to = [], [], [], {}
    earcons = SimpleNamespace(
        preview=lambda cue, path="": played.append((cue, path)) or cue != "error",
        set_override=lambda cue, path: set_to.update({cue: path}),
    )
    monkeypatch.setattr(sound_dialogs, "_config", lambda: {"sound_overrides": {}})
    monkeypatch.setattr(sound_dialogs, "_save", lambda patch: saved.append(patch) or True)

    def drive(dialog):
        names = [label for _cue, label in sound_dialogs.CUE_LABELS]
        assert dialog.list.GetStrings() == names
        assert not dialog.clear.IsEnabled()
        dialog._play()
        dialog.list.SetSelection(names.index("Error"))
        dialog._play()
        dialog.list.SetSelection(names.index("Message queued"))
        dialog._set_file(str(own))
        assert dialog.list.GetStringSelection() == "Message queued: ding.wav"
        assert dialog.clear.IsEnabled()
        dialog._play()
        monkeypatch.setattr(dialog, "EndModal", lambda _code: None)
        dialog._save(None)
        return wx.ID_CLOSE

    monkeypatch.setattr(wx.Dialog, "ShowModal", drive)
    sound_dialogs.show_custom_cues_dialog(None, earcons, said.append)
    assert played == [("send", ""), ("error", ""), ("queued", str(own))]
    assert said == ["No sound", "Sounds saved."]
    assert saved == [{"sound_overrides": {"queued": str(own)}}]
    assert set_to["queued"] == str(own) and set_to["send"] is None
