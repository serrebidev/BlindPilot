"""Sound packs, per-cue custom sounds, and system speech settings."""

from __future__ import annotations


from localization import tr
import zipfile
from pathlib import Path
from threading import Event
from typing import Callable

from accessible_ai.storage.paths import app_data_dir

import soundpacks
from earcons import Earcons, cue_suffixes
from system_speech import SystemSpeech

PAD = 8
PAD_DIALOG = 12

CUE_LABELS = (
    ("send", "Message sent"),
    ("received", "Response received"),
    ("in_progress", "Working (progress)"),
    ("error", "Error"),
)


def packs_dir() -> Path:
    return app_data_dir() / "soundpacks"


def _config() -> dict:
    from accessible_ai.storage import preferences

    from agent_backends import blindpilot_config_dir

    return preferences.load_config([blindpilot_config_dir() / "config.json"])


def _save(patch: dict) -> bool:
    from accessible_ai.storage import preferences

    from agent_backends import blindpilot_config_dir

    return preferences.update_config(blindpilot_config_dir() / "config.json", patch)


def show_pack_dialog(parent, earcons: Earcons, speak: Callable[[str], None]) -> None:
    import wx

    class PackDialog(wx.Dialog):
        def __init__(self):
            super().__init__(parent, title=tr("Sound Pack"), style=wx.DEFAULT_DIALOG_STYLE)
            base = packs_dir()
            base.mkdir(parents=True, exist_ok=True)
            self._packs = sorted({Path(p.name).name for p in base.glob("*") if p.is_dir()} | set())
            outer = wx.BoxSizer(wx.VERTICAL)
            pad = self.FromDIP(PAD)
            outer.Add(wx.StaticText(self, label=tr("Sound &pack:")), 0, wx.ALL, pad)
            self.choice = wx.Choice(self, choices=["Built-in"] + self._packs)
            self.choice.SetName(tr("Sound pack"))
            outer.Add(self.choice, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
            current = str(_config().get("sound_pack") or "")
            # Built-in when nothing else is chosen: unselected, the box read as
            # blank and Use this pack had no row to use.
            self.choice.SetSelection(
                1 + self._packs.index(current) if current in self._packs else 0
            )
            row = wx.BoxSizer(wx.HORIZONTAL)
            self.use = wx.Button(self, label=tr("&Use this pack"))
            self.import_button = wx.Button(self, label=tr("&Import pack…"))
            close = wx.Button(self, wx.ID_CANCEL, tr("Close"))
            for button in (self.use, self.import_button):
                row.Add(button, 0, wx.RIGHT, pad)
            row.Add(close, 0, wx.RIGHT, pad)
            outer.Add(row, 0, wx.ALL, pad)
            self.status = wx.StaticText(self, label="")
            outer.Add(self.status, 0, wx.ALL, pad)
            self.SetSizer(outer)
            self.use.Bind(wx.EVT_BUTTON, self._use)
            self.import_button.Bind(wx.EVT_BUTTON, self._import)
            close.Bind(wx.EVT_BUTTON, self._close)
            self.Bind(wx.EVT_CLOSE, self._close)
            self.choice.SetFocus()
            self.CentreOnParent()

        def _apply(self, name: str) -> None:
            if name == "Built-in":
                earcons.set_pack(None)
                saved = _save({"sound_pack": ""})
                self.status.SetLabel(tr("Built-in sounds."))
                speak(
                    tr("Built-in sounds in use.") if saved else tr("Built-in sounds (not saved).")
                )
            else:
                earcons.set_pack(str(packs_dir() / name))
                saved = _save({"sound_pack": name})
                self.status.SetLabel(f"Sound pack {name}.")
                speak(
                    f"Sound pack {name}."
                    if saved
                    else tr("Sound pack {name} (not saved).", name=name)
                )

        def _use(self, _event) -> None:
            self._apply(self.choice.GetString(self.choice.GetSelection()))

        def _import(self, _event) -> None:
            dialog = wx.FileDialog(
                self,
                tr("Import sound pack"),
                defaultDir=str(Path.home()),
                style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST,
                wildcard="Sound packs (*.zip)|*.zip",
            )
            try:
                if dialog.ShowModal() != wx.ID_OK or not dialog.GetPath():
                    return
                path = Path(dialog.GetPath())
            finally:
                dialog.Destroy()
            try:
                result = soundpacks.import_sound_pack(path, packs_dir())
            except (ValueError, OSError, zipfile.BadZipFile) as exc:
                self.status.SetLabel(str(exc))
                speak(str(exc))
                return
            note = ""
            if result.unknown:
                note = " Not installed: " + ", ".join(result.unknown) + "."
            self.status.SetLabel(
                tr("Pack {name} imported.{note}", name=result.folder.name, note=note)
            )
            speak(tr("Pack {name} imported.{note}", name=result.folder.name, note=note))
            earcons.set_pack(str(result.folder))
            _save({"sound_pack": result.folder.name})
            # Listed and chosen, or Use this pack would go back to the old one.
            self.choice.SetSelection(self.choice.Append(result.folder.name))

        def _close(self, _event) -> None:
            self.EndModal(wx.ID_CLOSE)

    with PackDialog() as dialog:
        dialog.ShowModal()


def show_custom_cues_dialog(parent, earcons: Earcons, speak: Callable[[str], None]) -> None:
    import wx

    class CuesDialog(wx.Dialog):
        def __init__(self):
            super().__init__(
                parent,
                title=tr("Custom Cue Sounds"),
                style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
            )
            outer = wx.BoxSizer(wx.VERTICAL)
            pad = self.FromDIP(PAD)
            self._rows = []
            overrides = _config().get("sound_overrides") or {}
            outer.Add(
                wx.StaticText(self, label=tr("Each cue can use its own file instead of the pack.")),
                0,
                wx.ALL,
                pad,
            )
            for cue, label in CUE_LABELS:
                row = wx.BoxSizer(wx.HORIZONTAL)
                row.Add(wx.StaticText(self, label=f"{label}:"), 0, wx.RIGHT, pad)
                field = wx.TextCtrl(self)
                field.SetName(tr("{label} sound file", label=label))
                field.SetValue(str(overrides.get(cue) or ""))
                row.Add(field, 1, wx.RIGHT, pad)
                # No Alt letters: every cue row has the same two buttons.
                choose = wx.Button(self, label=tr("Choose…"))
                choose.Bind(wx.EVT_BUTTON, lambda _e, f=field: self._choose(f))
                row.Add(choose, 0, wx.RIGHT, pad)
                clear = wx.Button(self, label=tr("Clear"))
                clear.Bind(wx.EVT_BUTTON, lambda _e, f=field: f.SetValue(""))
                row.Add(clear, 0, 0, 0)
                self._rows.append((cue, field))
                outer.Add(row, 0, wx.EXPAND | wx.ALL, pad)
            row = wx.BoxSizer(wx.HORIZONTAL)
            self.save = wx.Button(self, label=tr("&Save"))
            close = wx.Button(self, wx.ID_CANCEL, tr("Cancel"))
            row.Add(self.save, 0, wx.RIGHT, pad)
            row.Add(close, 0, wx.RIGHT, pad)
            outer.Add(row, 0, wx.ALL, pad)
            self.SetSizer(outer)
            self.save.Bind(wx.EVT_BUTTON, self._save)
            self.save.SetDefault()
            close.Bind(wx.EVT_BUTTON, self._close)
            self.Bind(wx.EVT_CLOSE, self._close)
            self._rows[0][1].SetFocus()
            self.CentreOnParent()

        def _choose(self, field) -> None:
            wanted = ";".join(f"*{suffix}" for suffix in cue_suffixes())
            dialog = wx.FileDialog(
                self,
                tr("Choose a sound file"),
                defaultDir=str(Path.home()),
                style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST,
                wildcard=f"Audio files ({wanted})|{wanted}",
            )
            try:
                if dialog.ShowModal() == wx.ID_OK and dialog.GetPath():
                    field.SetValue(dialog.GetPath())
            finally:
                dialog.Destroy()

        def _save(self, _event) -> None:
            saved = {}
            for _cue, field in self._rows:
                value = str(field.GetValue()).strip()
                if value and not value.lower().endswith(cue_suffixes()):
                    kinds = ", ".join(suffix[1:].upper() for suffix in cue_suffixes())
                    speak(f"Not saved. {field.GetName()} must be one of these kinds: {kinds}.")
                    field.SetFocus()
                    return
            for cue, field in self._rows:
                value = str(field.GetValue()).strip()
                if value:
                    saved[cue] = value
                earcons.set_override(cue, value or None)
            ok = _save({"sound_overrides": saved})
            speak(tr("Custom cue sounds saved.") if ok else tr("Custom cue sounds (not saved)."))
            self.EndModal(wx.ID_CLOSE)

        def _close(self, _event) -> None:
            self.EndModal(wx.ID_CLOSE)

    with CuesDialog() as dialog:
        dialog.ShowModal()


def show_speech_dialog(
    parent, speech: SystemSpeech, speak: Callable[[str], None], session_id: str = ""
) -> None:
    import wx
    from system_speech import SpeechSettings

    class SpeechDialog(wx.Dialog):
        def __init__(self):
            super().__init__(parent, title=tr("System Speech"), style=wx.DEFAULT_DIALOG_STYLE)
            saved = _config().get("system_speech") or {}
            self._settings = SpeechSettings(
                enabled=bool(saved.get("enabled", False)),
                voice=str(saved.get("voice") or ""),
                rate=int(saved.get("rate", 0)),
                volume=int(saved.get("volume", 100)),
                speak_responses=bool(saved.get("speak_responses", True)),
            )
            self._session_id = session_id
            outer = wx.BoxSizer(wx.VERTICAL)
            pad = self.FromDIP(PAD)
            self.enabled = wx.CheckBox(self, label=tr("Speak responses with an independent voice"))
            self.enabled.SetName(tr("Speak responses with an independent voice"))
            self.enabled.SetValue(bool(self._settings.enabled and self._settings.speak_responses))
            outer.Add(self.enabled, 0, wx.ALL, pad)
            outer.Add(wx.StaticText(self, label=tr("&Voice:")), 0, wx.LEFT | wx.RIGHT, pad)
            self.voice = wx.Choice(self, choices=speech.voices() or ["(none available)"])
            self.voice.SetName(tr("System speech voice"))
            if self._settings.voice in speech.voices():
                self.voice.SetSelection(list(speech.voices()).index(self._settings.voice))
            outer.Add(self.voice, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
            self.rate = wx.Slider(self, value=int(self._settings.rate), minValue=-10, maxValue=10)
            self.rate.SetName(tr("Speech rate"))
            outer.Add(
                wx.StaticText(self, label=tr("Rate (slow to fast):")), 0, wx.LEFT | wx.RIGHT, pad
            )
            outer.Add(self.rate, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
            self.volume = wx.Slider(
                self, value=int(self._settings.volume), minValue=0, maxValue=100
            )
            self.volume.SetName(tr("Speech volume"))
            outer.Add(wx.StaticText(self, label=tr("Volu&me:")), 0, wx.LEFT | wx.RIGHT, pad)
            outer.Add(self.volume, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, pad)
            if session_id:
                outer.Add(
                    wx.StaticText(self, label=tr("This conversation:")), 0, wx.LEFT | wx.RIGHT, pad
                )
                overrides = _config().get("speech_overrides") or {}
                current = str(overrides.get(session_id) or "inherit")
                self.override = wx.Choice(
                    self,
                    choices=[
                        tr("Follow the global setting"),
                        tr("Speak here"),
                        tr("Never speak here"),
                    ],
                )
                self.override.SetName(tr("This conversation's speech choice"))
                self.override.SetSelection({"inherit": 0, "on": 1, "off": 2}.get(current, 0))
                outer.Add(self.override, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, pad)
            row = wx.BoxSizer(wx.HORIZONTAL)
            preview = wx.Button(self, label=tr("&Test voice"))
            save = wx.Button(self, label=tr("&Save"))
            close = wx.Button(self, wx.ID_CANCEL, tr("Cancel"))
            for button in (preview, save):
                row.Add(button, 0, wx.RIGHT, pad)
            row.Add(close, 0, wx.RIGHT, pad)
            outer.Add(row, 0, wx.ALL, pad)
            self.SetSizer(outer)
            preview.Bind(wx.EVT_BUTTON, self._preview)
            save.Bind(wx.EVT_BUTTON, self._save)
            save.SetDefault()
            close.Bind(wx.EVT_BUTTON, self._close)
            self.Bind(wx.EVT_CLOSE, self._close)
            self.enabled.SetFocus()
            self.CentreOnParent()

        def _current_settings(self) -> SpeechSettings:
            from system_speech import SpeechSettings

            voice_index = self.voice.GetSelection()
            return SpeechSettings(
                enabled=bool(self.enabled.GetValue()),
                voice=self.voice.GetString(voice_index) if voice_index != wx.NOT_FOUND else "",
                rate=int(self.rate.GetValue()),
                volume=int(self.volume.GetValue()),
                speak_responses=True,
            )

        def _preview(self, _event) -> None:
            settings = self._current_settings()
            speech.apply(settings)
            cancel = Event()
            spoken = "BlindPilot system speech test."

            def work() -> None:
                speech.speak(spoken, cancel)

            import threading

            threading.Thread(target=work, daemon=True).start()
            speak(tr("Previewing the voice."))

        def _save(self, _event) -> None:
            settings = self._current_settings()
            speech.apply(settings)
            saved = _save(
                {
                    "system_speech": {
                        "enabled": settings.enabled,
                        "voice": settings.voice,
                        "rate": settings.rate,
                        "volume": settings.volume,
                        "speak_responses": True,
                    }
                }
            )
            if self._session_id and hasattr(self, "override"):
                overrides = dict(_config().get("speech_overrides") or {})
                overrides[self._session_id] = ("inherit", "on", "off")[self.override.GetSelection()]
                _save({"speech_overrides": overrides})
            speak(
                tr("System speech settings saved.") if saved else tr("System speech (not saved).")
            )
            self.EndModal(wx.ID_CLOSE)

        def _close(self, _event) -> None:
            # Test voice put the settings on screen to use; they were not saved.
            speech.apply(self._settings)
            self.EndModal(wx.ID_CLOSE)

    with SpeechDialog() as dialog:
        dialog.ShowModal()
