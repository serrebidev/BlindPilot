"""Options, Sounds and System Speech dialogs open in a usable state."""

from __future__ import annotations

import wx

import sound_dialogs


class _Speech:
    def voices(self) -> list[str]:
        return ["Voice A"]


def test_system_speech_dialog_builds_with_its_saved_rate_and_volume(wx_app, monkeypatch):
    monkeypatch.setattr(
        sound_dialogs, "_config", lambda: {"system_speech": {"rate": -3, "volume": 40}}
    )
    seen: dict[str, tuple[int, int, int]] = {}

    def show(dialog) -> int:
        for slider in (dialog.rate, dialog.volume):
            seen[slider.GetName()] = (slider.GetMin(), slider.GetValue(), slider.GetMax())
        return wx.ID_CANCEL

    monkeypatch.setattr(wx.Dialog, "ShowModal", show)
    sound_dialogs.show_speech_dialog(None, _Speech(), lambda _text: None)

    assert seen == {"Speech rate": (-10, -3, 10), "Speech volume": (0, 40, 100)}


def test_sound_pack_dialog_starts_on_built_in(wx_app, monkeypatch, tmp_path):
    """With no pack chosen the box was blank and Use this pack had nothing to use."""
    monkeypatch.setattr(sound_dialogs, "packs_dir", lambda: tmp_path / "packs")
    monkeypatch.setattr(sound_dialogs, "_config", dict)
    seen: list[str] = []

    def show(dialog) -> int:
        seen.append(dialog.choice.GetStringSelection())
        return wx.ID_CANCEL

    monkeypatch.setattr(wx.Dialog, "ShowModal", show)
    sound_dialogs.show_pack_dialog(None, object(), lambda _text: None)

    assert seen == ["Built-in"]


def test_closing_after_a_voice_test_puts_the_saved_speech_settings_back(wx_app, monkeypatch):
    """Test voice applied what was on screen, and Close left it in force."""
    saved = {"enabled": False, "voice": "Voice A", "rate": 1, "volume": 40}
    monkeypatch.setattr(sound_dialogs, "_config", lambda: {"system_speech": saved})
    applied: list = []

    class Speech(_Speech):
        def apply(self, settings) -> None:
            applied.append((settings.enabled, settings.rate))

        def speak(self, _text, _cancel) -> None:
            pass

    def show(dialog) -> int:
        dialog.enabled.SetValue(True)
        dialog.rate.SetValue(9)
        dialog._preview(None)
        dialog._close(None)
        return wx.ID_CANCEL

    monkeypatch.setattr(wx.Dialog, "ShowModal", show)
    monkeypatch.setattr(wx.Dialog, "EndModal", lambda _dialog, _code: None)
    sound_dialogs.show_speech_dialog(None, Speech(), lambda _text: None)

    assert applied == [(True, 9), (False, 1)]
