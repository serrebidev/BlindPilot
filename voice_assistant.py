"""Voice input for Agent tabs and a separate, reusable Assistant conversation."""

from __future__ import annotations

import time
from pathlib import Path

import wx

from localization import tr

import museai_call
from agent_backends import BACKEND_CLAUDE, BACKEND_CODEX, BACKENDS, backend_label
from dialog_tasks import TaskSlot

_KEYS = ("", "control", "shift", "chord")
_MODES = ("", "once", "locked", "wake")


def _name(text: str) -> str:
    return "".join(c for c in text.casefold() if c.isalnum())


def _match(panels, spoken: str):
    """Never guess between projects with similar names or duplicate tabs."""
    key = _name(spoken)
    found = [
        tab for tab in panels if key and key in (_name(tab.tab_title), _name(Path(tab.cwd).name))
    ]
    return found[0] if len(found) == 1 else None


def _assistant_folder() -> str:
    folder = Path.home() / "BlindPilot Assistant"
    folder.mkdir(exist_ok=True)
    return str(folder)


class _Controller:
    def __init__(self, frame, saved):
        self.frame = frame
        self.engine = None
        self.folder = TaskSlot(wx.CallAfter)
        self.opening = False
        self.assistant = None
        self.target = None
        self.key = saved.get("key") if saved.get("key") in _KEYS else ""
        minutes = saved.get("minutes")
        self.minutes = minutes if isinstance(minutes, int) and 0 <= minutes <= 1440 else 30
        self.speak = saved.get("speak", True) is True
        # Hands-free consent lasts only for this run, like the open microphone.
        self.hands_free = False

    def configure(self):
        from voice_input import VoiceInput

        if self.engine is None:
            self.engine = VoiceInput(self.heard, self.report, self.toggle, post=wx.CallAfter)
        self.engine.set_hotkeys(bool(self.key), self.key or "control")

    def report(self, message):
        if self.frame:
            self.frame._announce_setting(message)

    def stop(self):
        if self.engine:
            self.engine.stop()
        self.folder.invalidate()
        self.opening = False

    def toggle(self, mode, *, local=False):
        if self.engine.mode:
            self.stop()
            self.report(tr("Microphone off."))
        elif museai_call.in_call(self.frame):
            self.report(tr("Voice Input is off during a call to Muse."))
        elif self.frame and self.frame.IsEnabled():
            if mode != "wake" and (local or self.frame.IsActive()):
                if self.frame._active_book() is not self.frame.notebook:
                    self.report(tr("Switch to Agent mode before dictating to a tab."))
                    return
                self.target = self.frame.notebook.GetCurrentPage()
            self.engine.start(mode)

    def assistant_tab(self, ready, activate=False):
        frame = self.frame
        if self.assistant in frame._session_panels():
            ready(self.assistant)
            return
        if self.opening:
            self.report(tr("Assistant is opening. Please try again shortly."))
            return
        self.opening = True

        def opened(folder, error):
            import blindpilot_app

            self.opening = False
            if not frame or not frame.IsEnabled():
                return
            if error or not folder:
                self.report(tr("Could not open the Assistant folder. {error}", error=error))
                return
            tab = frame._add_session(str(folder), session_title=tr("Assistant"), activate=activate)
            self.assistant = tab
            # Never inherit a project's bypass setting for the voice assistant.
            tab.mode = "plan"
            tab.mode_picker.SetSelection(blindpilot_app._MODE_VALUES.index("plan"))
            ready(tab)

        self.folder.start(_assistant_folder, opened)

    def choose(self, tab):
        self.target = tab
        if self.frame.IsActive():
            tab._come_forward()
        self.report(tr("Talking to {name}.", name=tab.tab_title or Path(tab.cwd).name))

    def heard(self, text, mode):
        text = text.strip()
        if not text or not self.frame or not self.frame.IsEnabled():
            return
        if mode == "wake":
            self.assistant_tab(lambda tab: self.send(tab, text))
            return
        if text.casefold().startswith("talk to "):
            self.target = None
            dest = text[8:]
            if _name(dest) in ("assistant", "theassistant"):
                self.assistant_tab(self.choose)
                return
            self.target = _match(self.frame._session_panels(), dest)
            if self.target is None:
                self.report(tr("No unique match. Say talk to and an open tab name."))
            else:
                self.choose(self.target)
            return
        if self.target not in self.frame._session_panels():
            self.report(tr("Choose a tab first. Say talk to and an open tab name."))
            return
        self.send(self.target, text)

    def send(self, tab, text):
        from blindpilot_app import _MODE_LABEL_BY_VALUE

        if tab._run_in_progress() or tab._pending_messages or tab._limit_hold or tab.on_turn_answer:
            self.report(tr("Not sent. That tab is busy."))
            return
        if text.startswith(("/", "@")):
            self.report(tr("Type commands and file mentions in the prompt."))
            return
        backend = tab.selected_backend()
        fresh = tab is self.assistant and _name(text) == "newconversation"
        last = getattr(tab, "_last_finished_at", None)
        expired = (
            tab is self.assistant
            and self.minutes
            and last is not None
            and time.monotonic() - last >= self.minutes * 60
        )
        if not (
            self.hands_free and tab.mode == "plan" and backend in (BACKEND_CLAUDE, BACKEND_CODEX)
        ):
            name = tab.tab_title or Path(tab.cwd).name
            original_mode = tab.mode
            mode = tr(_MODE_LABEL_BY_VALUE.get(original_mode, original_mode))
            if not BACKENDS[backend].supports_permissions:
                mode = tr("No permission controls")
            ask = (
                tr("Start a new conversation?")
                if fresh
                else tr("Send this message?\n\n{text}", text=text)
            )
            answer = wx.MessageBox(
                f"{name}, {backend_label(backend)}, {mode}.\n{ask}",
                tr("Confirm voice input"),
                wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION,
                self.frame,
            )
            if answer != wx.YES or not self.frame or tab not in self.frame._session_panels():
                return
            if (
                tab._run_in_progress()
                or tab.selected_backend() != backend
                or tab.mode != original_mode
            ):
                self.report(tr("Not sent. That tab changed while you were confirming."))
                return
        if fresh or expired:
            tab.clear_conversation()
            tab._session_title = tr("Assistant")
            tab._on_title(tab, tr("Assistant"))
            if fresh:
                return
        if tab.deliver(text):
            tab._voice_reply = self.speak
        else:
            self.report(tr("Voice message could not be sent."))


def _controller(frame):
    import blindpilot_app

    if getattr(frame, "_voice_controller", None) is None:
        saved = blindpilot_app._load_config().get("voice_input")
        frame._voice_controller = _Controller(frame, saved if isinstance(saved, dict) else {})
    return frame._voice_controller


def startup(frame):
    voice = _controller(frame)
    if voice.key:
        voice.configure()


def shutdown(frame):
    voice = getattr(frame, "_voice_controller", None)
    if voice:
        voice.folder.close()
        if voice.engine:
            voice.engine.close()
        voice.frame = None
        frame._voice_controller = None


def open_assistant(frame):
    voice = _controller(frame)
    voice.assistant_tab(lambda tab: tab._come_forward(), activate=True)


def show_settings(frame):
    import blindpilot_app

    voice = _controller(frame)
    voice.stop()
    with wx.Dialog(frame, title=tr("Voice Input")) as dialog:
        layout = wx.BoxSizer(wx.VERTICAL)
        pad = dialog.FromDIP(8)

        def add(control):
            layout.Add(control, 0, wx.EXPAND | wx.ALL, pad)
            return control

        def choice(label, items, index):
            add(wx.StaticText(dialog, label=label))
            control = add(wx.Choice(dialog, choices=items))
            control.SetName(label.replace("&", ""))
            control.SetSelection(index)
            return control

        action = choice(
            tr("&Microphone after OK"),
            [
                tr("Off"),
                tr("Listen once"),
                tr("Listen continuously"),
                tr("Listen for Hey BlindPilot"),
            ],
            0,
        )
        import voice_input

        offered = voice_input.shortcut_choices()
        values = [value for value, _label in offered]
        key = choice(
            tr("&Global shortcut"),
            [label for _value, label in offered],
            values.index(voice.key) if voice.key in values else 0,
        )
        chord = offered[-1][1]
        hint = tr("For continuous input, add Shift to {chord}.", chord=chord)
        if len(offered) > 2:
            hint = tr(
                "For continuous input, hold the other modifier during a double tap,\nor add Shift to {chord}.",
                chord=chord,
            )
        add(wx.StaticText(dialog, label=hint))
        add(
            wx.StaticText(
                dialog, label=tr("Assistant &idle minutes before a new conversation (0 disables)")
            )
        )
        minutes = add(wx.SpinCtrl(dialog, min=0, max=1440, initial=voice.minutes))
        minutes.SetName(tr("Assistant idle minutes before a new conversation, zero disables"))
        speak = add(wx.CheckBox(dialog, label=tr("&Read voice replies with System Speech")))
        speak.SetName(tr("Read voice replies with System Speech"))
        speak.SetValue(voice.speak)
        auto = add(
            wx.CheckBox(
                dialog,
                label=tr(
                    "I use a &headset. Send without asking in Claude or Codex Plan mode this run"
                ),
            )
        )
        auto.SetName(auto.GetLabelText())
        auto.SetValue(voice.hands_free)
        notice = add(
            wx.StaticText(
                dialog,
                label=(
                    tr(
                        "{name} recognizes speech on this computer. Your agent receives sent text. Use headphones so spoken replies cannot trigger new prompts. Say stop listening or open Voice Input to stop.",
                        name=voice_input.recognizer_name(),
                    )
                ),
            )
        )
        notice.Wrap(dialog.FromDIP(450))
        add(dialog.CreateButtonSizer(wx.OK | wx.CANCEL))
        dialog.SetSizerAndFit(layout)
        dialog.CentreOnParent()
        # GTK ignores focus set before the dialog is shown.
        wx.CallAfter(action.SetFocus)
        if dialog.ShowModal() != wx.ID_OK:
            return
        saved = {
            "key": values[key.GetSelection()],
            "minutes": minutes.GetValue(),
            "speak": speak.IsChecked(),
        }
        mode = _MODES[action.GetSelection()]
        hands_free = auto.IsChecked()
    if not blindpilot_app._save_or_announce({"voice_input": saved}):
        return
    voice.key, voice.minutes, voice.speak = saved["key"], saved["minutes"], saved["speak"]
    voice.hands_free = hands_free
    if not mode or not voice_input.needs_model():
        voice.configure()
        if mode:
            voice.toggle(mode, local=True)
        else:
            voice.report(tr("Voice settings saved. Microphone off."))
        return
    # Ask before the shortcut is set up: a portal message arriving with this
    # question cut it off for Orca.
    agreed = wx.MessageBox(
        tr(
            "Voice input on Linux needs an English speech model ({SPEECH_MODEL_SIZE}) from the sherpa-onnx project on GitHub. It is downloaded once and runs on this computer. Download it now?",
            SPEECH_MODEL_SIZE=voice_input.SPEECH_MODEL_SIZE,
        ),
        tr("Voice Input"),
        wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION,
        frame,
    )
    voice.configure()
    if agreed != wx.YES:
        voice.report(tr("Voice settings saved. Microphone off."))
        return
    voice.report(tr("Downloading the speech model."))

    def downloaded(error, failure):
        if voice.frame is None:
            return
        if error or failure:
            voice.report(
                error or tr("The speech model could not be downloaded. {exc}", exc=failure)
            )
            return
        voice.report(tr("Speech model ready."))
        voice.toggle(mode, local=True)

    voice.folder.start(voice_input.download_model, downloaded)
