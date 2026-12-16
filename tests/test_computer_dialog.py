"""The Computer Use stop key on each platform, with a stand-in window.

Driven live on a Mac: wx's plain CONTROL modifier registers Command there, so
Ctrl+Shift+F12 fired nothing until the key was registered as RAW_CONTROL.
"""

import threading
from types import SimpleNamespace

import pytest
import wx

import computer_dialog
import portal


class Window:
    def __init__(self, registers=True):
        self.registers = registers
        self.registered, self.bound = [], []

    def RegisterHotKey(self, *args):
        self.registered.append(args)
        return self.registers

    def UnregisterHotKey(self, hotkey):
        self.registered.clear()

    def Bind(self, *args, **kwargs):
        self.bound.append(args)

    def Unbind(self, *args, **kwargs):
        self.bound.clear()


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_the_stop_key_is_the_real_ctrl_key_on_windows_and_mac(monkeypatch, platform):
    monkeypatch.setattr(computer_dialog, "sys", SimpleNamespace(platform=platform))
    window, said = Window(), []
    drive = computer_dialog.ComputerDrive(window, said.append, "", "Notes", False, False)
    assert window.registered == [
        (computer_dialog.HOTKEY_ID, wx.MOD_RAW_CONTROL | wx.MOD_SHIFT, wx.WXK_F12)
    ]
    drive._emergency_stop()
    assert drive.stopped.is_set() and not window.registered and not window.bound
    assert said == ["Computer Use stopped."]


def test_linux_stop_key_comes_from_the_portal_and_ends_with_the_drive(monkeypatch):
    monkeypatch.setattr(computer_dialog, "sys", SimpleNamespace(platform="linux"))
    bound, finished = threading.Event(), threading.Event()

    def watch(cancel, shortcuts, notify):
        assert shortcuts == {"stop": ("Stop Computer Use", "CTRL+SHIFT+F12")}
        bound.set()
        cancel.wait(5)
        finished.set()

    monkeypatch.setattr(portal, "watch_shortcuts", watch)
    window = Window(registers=False)
    drive = computer_dialog.ComputerDrive(window, lambda _text: None, "", "gedit", True, False)
    assert bound.wait(5) and not window.registered
    drive.stop()
    assert finished.wait(5)


def test_linux_without_ask_refuses_to_start_before_the_portal_confirms(monkeypatch):
    monkeypatch.setattr(computer_dialog, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(portal, "watch_shortcuts", lambda cancel, shortcuts, notify: None)
    with pytest.raises(RuntimeError, match="Choose Ask before each action"):
        computer_dialog.ComputerDrive(Window(), lambda _text: None, "", "gedit", False, False)
