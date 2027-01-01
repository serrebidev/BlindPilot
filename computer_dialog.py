"""Start a computer-use conversation, and the global stop key.

Starting asks for the target app (or just the window), whether to ask before
each action first, and registers the stop key before any automatic action
can run. The stop key works while another app has focus; the same
cancellation object the turn uses is what in-window Stop sets.
"""

from __future__ import annotations


from localization import tr
import sys
import threading
from typing import Callable, Any

from computer_tools import ComputerUseExecutor


STOP_KEY_LABEL = "Ctrl+Shift+F12"
HOTKEY_ID = 48101


class ComputerDrive:
    """Local consent and Stop remain in BlindPilot, even under Bypass permissions."""

    def __init__(
        self, parent, speak: Callable[[str], None], app: str, title: str, ask: bool, rehearse: bool
    ):
        import wx

        self.parent = parent
        self.speak = speak
        self.app = app
        self.title = title
        self.ask = ask
        self.rehearse = rehearse
        self.stopped = threading.Event()
        self.target = ""
        self.session: Any
        if sys.platform == "darwin":
            from computer_use_mac import MacAXSession

            self.session = MacAXSession(title)
        elif sys.platform.startswith("linux"):
            from computer_use_linux import LinuxAtspiSession

            self.session = LinuxAtspiSession(title)
        else:
            from computer_use import ComputerUseSession

            self.session = ComputerUseSession(title)
        # wx registers a global hotkey on Windows and macOS (RAW_CONTROL is Ctrl
        # there; plain CONTROL means Command); the event comes to
        # the window that registered it. Linux asks the desktop portal instead.
        self.hotkey = sys.platform in ("win32", "darwin") and parent.RegisterHotKey(
            HOTKEY_ID, wx.MOD_RAW_CONTROL | wx.MOD_SHIFT, wx.WXK_F12
        )
        self.portal = threading.Event()
        if self.hotkey:
            parent.Bind(wx.EVT_HOTKEY, self._emergency_stop, id=HOTKEY_ID)
        elif sys.platform.startswith("linux"):
            self._portal_stop_key()
        if not self.hotkey and not ask:
            raise RuntimeError(tr("The stop key is unavailable. Choose Ask before each action."))

    def _portal_stop_key(self) -> None:
        import wx

        import portal

        def notify(key, message) -> None:
            if key and not self.stopped.is_set():
                wx.CallAfter(self._stop_if_alive)

        threading.Thread(
            target=portal.watch_shortcuts,
            args=(self.portal, {"stop": (tr("Stop Computer Use"), "CTRL+SHIFT+F12")}, notify),
            daemon=True,
            name="computer-use-stop-key",
        ).start()

    def _stop_if_alive(self) -> None:
        if self.parent and not self.stopped.is_set():
            self._emergency_stop()

    def _emergency_stop(self, event=None) -> None:
        self.stop()
        self.speak(tr("Computer Use stopped."))

    def stop(self) -> None:
        import wx

        self.stopped.set()
        self.portal.set()
        if self.hotkey and self.parent:
            self.parent.UnregisterHotKey(HOTKEY_ID)
            self.parent.Unbind(wx.EVT_HOTKEY, handler=self._emergency_stop, id=HOTKEY_ID)
            self.hotkey = False

    def _open(self) -> str:
        if not self.target:
            self.target = self.session.open(app_path=self.app) or tr("Target app")
        return self.target

    def executor(self, cancelled: Callable[[], bool]) -> ComputerUseExecutor:
        import wx

        def stopped() -> bool:
            return self.stopped.is_set() or cancelled()

        def say(label: str) -> None:
            if self.parent and not stopped():
                self.speak(label)

        def ask(label: str) -> bool:
            answer = threading.Event()
            done = threading.Event()

            def prompt() -> None:
                try:
                    if not self.parent or stopped() or done.is_set():
                        return
                    with wx.MessageDialog(
                        self.parent,
                        label,
                        tr("Computer Use"),
                        wx.YES_NO | wx.NO_DEFAULT | wx.CANCEL | wx.ICON_QUESTION,
                    ) as dialog:
                        dialog.SetYesNoCancelLabels(
                            tr("&Continue"), tr("S&kip"), tr("&Stop computer use")
                        )
                        choice = dialog.ShowModal()
                    if choice == wx.ID_YES:
                        answer.set()
                    elif choice == wx.ID_CANCEL and self.parent and not stopped():
                        self._emergency_stop()
                finally:
                    done.set()

            wx.CallAfter(prompt)
            while not done.wait(0.1):
                if stopped():
                    done.set()
                    return False
            return answer.is_set() and not stopped()

        return ComputerUseExecutor(
            self.session,
            stopped,
            ask if self.ask else None,
            prepare=self._open,
            speak=lambda text: wx.CallAfter(say, text),
            rehearse=self.rehearse,
        )


def toggle_claude(panel, speak: Callable[[str], None]) -> None:
    current = getattr(panel, "_computer_drive", None)
    if current is not None and not current.stopped.is_set():
        current.stop()
        panel._computer_drive = None
        speak(tr("Computer Use stopped for this conversation."))
        return
    if panel._run_in_progress():
        speak(tr("Wait for the turn to finish before starting Computer Use."))
        return
    panel._computer_drive = show_computer_use_dialog(panel, speak, claude=True)


def show_computer_use_dialog(
    parent, speak: Callable[[str], None], *, claude: bool = False
) -> ComputerDrive | None:
    """Opt in to one target for the conversation."""
    import wx

    class StartDialog(wx.Dialog):
        def __init__(self):
            super().__init__(parent, title=tr("Computer Use"), style=wx.DEFAULT_DIALOG_STYLE)
            outer = wx.BoxSizer(wx.VERTICAL)
            pad = self.FromDIP(8)
            outer.Add(
                wx.StaticText(
                    self,
                    label=tr(
                        "The model will operate another app through its accessibility "
                        "tree. BlindPilot itself cannot be operated."
                    ),
                ),
                0,
                wx.ALL,
                pad,
            )
            outer.Add(
                wx.StaticText(self, label=tr("&App to open (leave blank for an existing window):")),
                0,
                wx.LEFT | wx.RIGHT,
                pad,
            )
            self.app = wx.TextCtrl(self)
            self.app.SetName(tr("App to open"))
            row = wx.BoxSizer(wx.HORIZONTAL)
            row.Add(self.app, 1, wx.RIGHT, pad)
            browse = wx.Button(self, label=tr("&Browse…"))
            row.Add(browse, 0, 0, 0)
            outer.Add(row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
            browse.Bind(wx.EVT_BUTTON, self._browse)
            outer.Add(
                wx.StaticText(self, label=tr("&Window title or app name to find:")),
                0,
                wx.LEFT | wx.TOP,
                pad,
            )
            self.target = wx.TextCtrl(self)
            self.target.SetName(tr("Window title or app name to find"))
            outer.Add(self.target, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, pad)
            self.ask = wx.CheckBox(self, label=tr("Ask before &each action"))
            self.ask.SetValue(True)
            if claude or sys.platform not in ("win32", "darwin"):
                self.ask.Disable()
            self.rehearse = wx.CheckBox(
                self, label=tr("&Rehearsal. Read controls but only describe changes")
            )
            outer.Add(self.rehearse, 0, wx.ALL, pad)
            self.ask.SetName(tr("Ask before each action"))
            outer.Add(self.ask, 0, wx.ALL, pad)
            outer.Add(
                wx.StaticText(
                    self,
                    label=tr(
                        "{key} stops Computer Use from any app when available. Choose Computer Use again to stop.",
                        key=STOP_KEY_LABEL,
                    ),
                ),
                0,
                wx.LEFT | wx.RIGHT | wx.BOTTOM,
                pad,
            )
            row2 = wx.BoxSizer(wx.HORIZONTAL)
            start = wx.Button(self, label=tr("&Start computer use"))
            cancel = wx.Button(self, wx.ID_CANCEL, tr("Cancel"))
            row2.Add(start, 0, wx.RIGHT, pad)
            row2.Add(cancel, 0, wx.RIGHT, pad)
            outer.Add(row2, 0, wx.ALL, pad)
            self.SetSizerAndFit(outer)
            start.Bind(wx.EVT_BUTTON, self._start)
            start.SetDefault()
            # GTK ignores focus set before the dialog is shown.
            wx.CallAfter(self.app.SetFocus)
            self.CentreOnParent()

        def _browse(self, _event) -> None:
            folder, wildcard = {
                "win32": ("C:\\Windows\\System32", tr("Applications") + " (*.exe)|*.exe"),
                "darwin": ("/Applications", tr("Applications") + " (*.app)|*.app"),
            }.get(sys.platform, ("/usr/bin", tr("All files") + " (*)|*"))
            dialog = wx.FileDialog(
                self,
                tr("Choose the app to open"),
                defaultDir=folder,
                style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST,
                wildcard=wildcard,
            )
            try:
                if dialog.ShowModal() == wx.ID_OK and dialog.GetPath():
                    self.app.SetValue(dialog.GetPath())
            finally:
                dialog.Destroy()

        def _start(self, _event) -> None:
            if not self.target.GetValue().strip() and sys.platform == "darwin":
                self.target.SetFocus()
                speak(tr("Enter the app name."))
                return
            self.EndModal(wx.ID_OK)

    with StartDialog() as dialog:
        if dialog.ShowModal() != wx.ID_OK:
            return None
        if sys.platform == "darwin":
            import computer_use_mac

            if not computer_use_mac.request_trust():
                speak(
                    tr("Allow BlindPilot in System Settings, Privacy and Security, Accessibility.")
                )
                return None
        try:
            drive = ComputerDrive(
                parent,
                speak,
                dialog.app.GetValue().strip(),
                dialog.target.GetValue().strip(),
                dialog.ask.GetValue(),
                dialog.rehearse.GetValue(),
            )
        except Exception as exc:
            speak(tr("Computer Use could not start: {exc}", exc=tr(str(exc))))
            return None
    stop = (
        tr("Press {key} to stop.", key=STOP_KEY_LABEL)
        if drive.hotkey
        else tr("Choose Computer Use again to stop.")
    )
    if not drive.hotkey and sys.platform.startswith("linux"):
        stop += " " + tr(
            "{key} also stops it once the desktop confirms the shortcut.", key=STOP_KEY_LABEL
        )
    target = drive.title or drive.app or tr("the window you switch to after sending your message")
    speak(tr("Computer Use is on for {target}. {stop}", target=target, stop=stop))
    return drive
