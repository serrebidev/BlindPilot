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
    ("needs_you", "Needs your answer"),
    ("queued", "Message queued"),
    ("stopped", "You stopped a turn"),
    ("tool", "Agent used a tool"),
    ("compacted", "Conversation compacted"),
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
            self.choice = wx.Choice(self, choices=[tr("Built-in")] + self._packs)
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
            if not name:
                earcons.set_pack(None)
                saved = _save({"sound_pack": ""})
                self.status.SetLabel(tr("Built-in sounds."))
                speak(
                    tr("Built-in sounds in use.") if saved else tr("Built-in sounds (not saved).")
                )
            else:
                earcons.set_pack(str(packs_dir() / name))
                saved = _save({"sound_pack": name})
                self.status.SetLabel(tr("Sound pack {name}.", name=name))
                speak(
                    tr("Sound pack {name}.", name=name)
                    if saved
                    else tr("Sound pack {name} (not saved).", name=name)
                )

        def _use(self, _event) -> None:
            index = self.choice.GetSelection()
            self._apply(self.choice.GetString(index) if index > 0 else "")

        def _import(self, _event) -> None:
            dialog = wx.FileDialog(
                self,
                tr("Import sound pack"),
                defaultDir=str(Path.home()),
                style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST,
                wildcard=tr("Sound packs") + " (*.zip)|*.zip",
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
                note = " " + tr("Not installed: {names}.", names=", ".join(result.unknown))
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
        """Every sound by name: hear it, or give it a file of your own."""

        def __init__(self):
            super().__init__(
                parent,
                title=tr("Hear and Change Sounds"),
                style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
            )
            outer = wx.BoxSizer(wx.VERTICAL)
            pad = self.FromDIP(PAD)
            saved = _config().get("sound_overrides") or {}
            self.files = {cue: str(saved.get(cue) or "") for cue, _label in CUE_LABELS}
            outer.Add(
                wx.StaticText(
                    self, label=tr("&Sounds. Space plays one, even when sounds are off:")
                ),
                0,
                wx.ALL,
                pad,
            )
            self.list = wx.ListBox(self, name=tr("Sounds"), size=self.FromDIP(wx.Size(480, 200)))
            outer.Add(self.list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
            row = wx.BoxSizer(wx.HORIZONTAL)
            self.play = wx.Button(self, label=tr("&Play"))
            self.choose = wx.Button(self, label=tr("Choose &File…"))
            self.clear = wx.Button(self, label=tr("&Remove File"))
            self.save = wx.Button(self, label=tr("Sa&ve"))
            close = wx.Button(self, wx.ID_CANCEL, tr("Cancel"))
            for button in (self.play, self.choose, self.clear, self.save, close):
                row.Add(button, 0, wx.RIGHT, pad)
            outer.Add(row, 0, wx.ALL, pad)
            self.SetSizer(outer)
            self.list.Set([self._line(cue, label) for cue, label in CUE_LABELS])
            self.list.SetSelection(0)
            self.list.Bind(wx.EVT_LISTBOX, lambda _e: self._sync())
            self.list.Bind(wx.EVT_KEY_DOWN, self._on_key)
            self.play.Bind(wx.EVT_BUTTON, lambda _e: self._play())
            self.choose.Bind(wx.EVT_BUTTON, lambda _e: self._choose())
            self.clear.Bind(wx.EVT_BUTTON, lambda _e: self._set_file(""))
            self.save.Bind(wx.EVT_BUTTON, self._save)
            self.save.SetDefault()
            self._sync()
            self.list.SetFocus()
            self.CentreOnParent()

        def _line(self, cue: str, label: str) -> str:
            path = self.files[cue]
            return f"{tr(label)}: {Path(path).name}" if path else tr(label)

        def _sync(self) -> None:
            self.clear.Enable(bool(self.files[self._cue()]))

        def _cue(self) -> str:
            return CUE_LABELS[max(0, self.list.GetSelection())][0]

        def _on_key(self, event) -> None:
            if event.GetKeyCode() == wx.WXK_SPACE and not event.HasAnyModifiers():
                self._play()
            else:
                event.Skip()

        def _play(self) -> None:
            path = self.files[self._cue()]
            if path and not Path(path).is_file():
                speak(tr("That sound file is missing."))
            elif not earcons.preview(self._cue(), path):
                speak(tr("No sound"))

        def _set_file(self, path: str) -> None:
            index = max(0, self.list.GetSelection())
            cue, label = CUE_LABELS[index]
            self.files[cue] = path
            self.list.SetString(index, self._line(cue, label))
            self.list.SetSelection(index)
            # Off the button first: disabling the focused one loses the focus.
            self.list.SetFocus()
            self._sync()

        def _choose(self) -> None:
            wanted = ";".join(f"*{suffix}" for suffix in cue_suffixes())
            with wx.FileDialog(
                self,
                tr("Choose a sound file"),
                defaultDir=str(Path.home()),
                style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST,
                wildcard=f"{tr('Audio files')} ({wanted})|{wanted}",
            ) as dialog:
                if dialog.ShowModal() != wx.ID_OK or not dialog.GetPath():
                    return
                path = dialog.GetPath()
            if not path.lower().endswith(cue_suffixes()):
                kinds = ", ".join(suffix[1:].upper() for suffix in cue_suffixes())
                speak(tr("Not used. The file must be one of these kinds: {kinds}.", kinds=kinds))
                return
            self._set_file(path)
            self._play()

        def _save(self, _event) -> None:
            for cue, path in self.files.items():
                earcons.set_override(cue, path or None)
            ok = _save({"sound_overrides": {cue: path for cue, path in self.files.items() if path}})
            speak(tr("Sounds saved.") if ok else tr("Sounds changed, but not saved."))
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
            self.voice = wx.Choice(self, choices=speech.voices() or [tr("(none available)")])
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
            spoken = tr("BlindPilot system speech test.")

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
