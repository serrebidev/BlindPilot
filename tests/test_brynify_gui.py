# SPDX-License-Identifier: MIT
"""BrynifyService sign-in: a good login's token is the token that gets saved.

Regression test: show_sign_in used to read the token back through
service.client(), which rebuilds an empty client whenever the in-memory
token differs from the still-empty saved one -- so a successful sign-in
stored token="" and the next launch was signed out again.
"""

from __future__ import annotations

import brynify_gui
from brynify import BrynifyClient


class _SyncThread:
    """threading.Thread stand-in that runs its target inside start()."""

    def __init__(self, target=None, name=None, daemon=None):
        self._target = target

    def start(self):
        self._target()


class _FakeSignInDialog:
    def __init__(self, parent):
        pass

    def ShowModal(self):
        import wx

        return wx.ID_OK

    def credentials(self):
        return "serrebi", "secret"

    def Destroy(self):
        pass


def _login_transport(method, url, headers, body, timeout):
    return 200, b'{"player_token": "tok-123"}'


def test_remote_window_builds_with_its_controls_laid_out(wx_app):
    # Regression test: the actions row passed wx.ALIGN_RIGHT to a
    # horizontal sizer, which wx rejects with an assertion error before
    # SetSizer ran -- the window opened as a blank frame with every
    # control piled at the top-left corner.
    import types

    import wx

    service = types.SimpleNamespace(_window=None)
    window = brynify_gui.RemoteWindow(None, service)
    try:
        window.Show()
        wx.Yield()
        choice = window._device_choice.GetRect()
        listing = window._conversation_list.GetRect()
        assert listing.GetY() > choice.GetY()
        assert listing.GetWidth() > 150
        assert window._messages.GetRect().GetY() > listing.GetY()
        # The window's intended minimum size (760x560 DIP) is its opening
        # size, not wx's 400x480 default.
        assert window.GetSize().GetWidth() >= 700
    finally:
        window.Destroy()


def test_devices_dialog_opens_at_its_intended_size(wx_app, monkeypatch):
    import types

    client = BrynifyClient(
        server="https://example.test",
        app_key="k",
        transport=lambda m, u, h, b, t: (200, b'{"devices": []}'),
    )
    service = types.SimpleNamespace(client=lambda: client, _announce=lambda text: None)
    monkeypatch.setattr(brynify_gui.threading, "Thread", _SyncThread)
    dialog = brynify_gui._DevicesDialog(None, service)
    try:
        # Intended minimum 640x420 DIP, not wx's 400x480 default.
        assert dialog.GetSize().GetWidth() >= 600
    finally:
        dialog.Destroy()


def test_failed_send_there_puts_the_message_back(wx_app, monkeypatch):
    import types

    from brynify import BrynifyResult

    class _FailingClient:
        def ask(self, *args, **kwargs):
            return BrynifyResult(ok=False, error="no answer there")

    service = types.SimpleNamespace(
        _window=None, client=lambda: _FailingClient(), _announce=lambda text: None
    )
    window = brynify_gui.RemoteWindow(None, service)
    try:
        window._remote = types.SimpleNamespace(conversation_id="c1")
        window._device = {"id": "d1", "owner": ""}
        window._composer.SetValue("hello there")
        monkeypatch.setattr(brynify_gui.threading, "Thread", _SyncThread)
        window._on_send()
        wx_app.ProcessPendingEvents()
        assert window._composer.GetValue() == "hello there"
    finally:
        window.Destroy()


def test_sign_in_saves_the_token_it_just_got(wx_app, monkeypatch):
    settings = {"token": "", "username": ""}
    saved = {}

    def save(section):
        settings.update(section)
        saved.update(section)
        return True

    service = brynify_gui.BrynifyService(
        None, lambda: dict(settings), save, lambda text: None, "0.0.0"
    )
    service._client = BrynifyClient(
        server="https://example.test", app_key="k", transport=_login_transport
    )
    monkeypatch.setattr(brynify_gui, "_SignInDialog", _FakeSignInDialog)
    monkeypatch.setattr(brynify_gui.threading, "Thread", _SyncThread)

    service.show_sign_in()

    assert saved.get("token") == "tok-123"
    assert saved.get("username") == "serrebi"
