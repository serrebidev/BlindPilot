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


class _Panel:
    """The parts of a session tab the remote host reads and drives."""

    def __init__(self, title, turns=(), running=False):
        import types

        self.title, self._turns, self.running = title, list(turns), running
        self.cwd, self.last_status, self.model = "/w", "Ready", "m"
        self._attachments, self._pending_messages, self._worker = [], [], None
        self.sent = []
        self.text = ""
        self.prompt = types.SimpleNamespace(
            GetValue=lambda: self.text, SetValue=lambda text: setattr(self, "text", text)
        )

    def _run_in_progress(self):
        return self.running

    def send_now(self):
        self.sent.append(list(self._attachments))
        self._pending_messages.append(self.text)


_Panel.__name__ = "SessionPanel"


def _backend(tmp_path, monkeypatch, panels):
    import types

    notebook = types.SimpleNamespace(
        GetPageCount=lambda: len(panels),
        GetPage=lambda index: panels[index],
        GetPageText=lambda index: panels[index].title,
    )
    frame = types.SimpleNamespace(notebook=notebook)
    monkeypatch.setattr(brynify_gui.wx, "CallAfter", lambda fn, *args: fn(*args))
    return brynify_gui.BrynifyGuiBackend(frame, tmp_path / "staging")


def test_closing_a_tab_does_not_redirect_messages_to_another(tmp_path, monkeypatch):
    panels = [_Panel("one", running=True), _Panel("two", running=True)]
    backend = _backend(tmp_path, monkeypatch, panels)
    first, second = (entry["id"] for entry in backend.conversations())
    two = panels[1]
    del panels[0]
    assert backend.send(second, "hi", []) == (True, True, "")
    assert len(two.sent) == 1
    assert backend.send(first, "hi", [])[0] is False
    assert len(two.sent) == 1


def test_queued_messages_keep_their_own_attachments(tmp_path, monkeypatch):
    from pathlib import Path

    panel = _Panel("one", running=True)
    backend = _backend(tmp_path, monkeypatch, [panel])
    (entry,) = backend.conversations()
    for data in (b"first", b"second"):
        assert backend.send(entry["id"], "see", [("a.txt", data)])[0]
    assert [Path(files[0]).read_bytes() for files in panel.sent] == [b"first", b"second"]


def test_an_answer_reaches_a_watcher_when_the_turn_ends(tmp_path, monkeypatch):
    import types

    from brynify_controller import RemoteConversation
    from remote_protocol import build_watch_reply

    turn = types.SimpleNamespace(prompt="go", response="")
    panel = _Panel("one", [turn], running=True)
    panel.selected_backend = lambda: "claude"
    panel._streamed_assistant = "Hel"
    backend = _backend(tmp_path, monkeypatch, [panel])
    (entry,) = backend.conversations()
    remote = RemoteConversation(entry["id"])

    def watch():
        view, error = backend.view(entry["id"])
        assert error is None
        remote.apply_watch(build_watch_reply(view.as_of(), remote.next_from()))

    watch()
    watch()
    assert remote.stream_text == "Hel"
    turn.response, panel.running = "Hello there", False
    watch()
    assert [m["content"] for m in remote.messages] == ["go", "Hello there"]
    assert (remote.stream_text, remote.running) == ("", False)


def test_the_remote_window_can_be_closed_and_opened_again(wx_app):
    import types

    service = types.SimpleNamespace(_window=None)
    window = service._window = brynify_gui.RemoteWindow(None, service)
    window.close_from_app()
    assert service._window is None


def test_new_text_does_not_move_a_reader_off_their_line(wx_app):
    import types

    from brynify_controller import RemoteConversation

    window = brynify_gui.RemoteWindow(None, types.SimpleNamespace(_window=None))
    try:
        remote = window._remote = RemoteConversation("c1")
        remote.messages = [{"role": "user", "content": "one"}]
        window._render()
        window._messages.SetInsertionPoint(2)
        remote.stream_text = "more"
        window._render()
        assert window._messages.GetValue().endswith("more")
        assert window._messages.GetInsertionPoint() == 2
        window._messages.SetInsertionPointEnd()
        remote.stream_text = "more still"
        window._render()
        assert window._messages.GetInsertionPoint() == window._messages.GetLastPosition()
    finally:
        window.Destroy()


def test_a_remote_resend_keeps_the_draft_and_files_here(tmp_path, monkeypatch):
    import types

    turn = types.SimpleNamespace(prompt="old", response="done", attachments=("sent.txt",))
    panel = _Panel("one", [turn])
    panel.truncate_turns = lambda keep: panel._turns.__delitem__(slice(keep, None))
    panel.text, panel._attachments = "my draft", ["mine.txt"]
    backend = _backend(tmp_path, monkeypatch, [panel])
    (entry,) = backend.conversations()
    assert (
        backend.edit_conversation(entry["id"], {"op": "edit_resend", "id": 1, "text": "new"}) == ""
    )
    assert panel.sent == [["sent.txt"]] and panel._pending_messages == ["new"]
    assert (panel.text, panel._attachments) == ("my draft", ["mine.txt"])
