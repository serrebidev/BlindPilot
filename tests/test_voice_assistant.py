"""Voice dispatch tests never open the microphone or send an agent request."""

from types import SimpleNamespace

import pytest
import wx

import voice_assistant as voice


class Tab:
    def __init__(self, name, folder):
        self.tab_title = name
        self.cwd = folder
        self.mode = "plan"
        self.backend = "claude"
        self.busy = False
        self._limit_hold = None
        self.on_turn_answer = None
        self._pending_messages = []
        self.messages = []

    def selected_backend(self):
        return self.backend

    def _run_in_progress(self):
        return self.busy

    def deliver(self, text):
        self.messages.append(text)
        return True

    def clear_conversation(self):
        self.messages.clear()
        self.tab_title = ""

    def _on_title(self, tab, title):
        self.tab_title = title


@pytest.fixture
def controller(monkeypatch):
    tabs = [Tab("Fix build", "blind-pilot"), Tab("Assistant", "BlindPilot Assistant")]
    status = []
    frame = SimpleNamespace(
        _session_panels=lambda: tabs,
        _announce_setting=status.append,
        IsEnabled=lambda: True,
        IsActive=lambda: False,
    )
    state = voice._Controller(frame, {"hands_free": True})
    state.target, state.assistant = tabs
    monkeypatch.setattr(wx, "MessageBox", lambda *_: pytest.fail("Unexpected confirmation"))
    return state


@pytest.mark.parametrize(
    "mode,backend,hands_free",
    [("plan", "claude", False), ("bypassPermissions", "claude", True), ("plan", "hermes", True)],
)
def test_confirmation_defaults_to_no_and_cannot_be_bypassed(
    controller, monkeypatch, mode, backend, hands_free
):
    assert not controller.hands_free
    controller.hands_free = hands_free
    tab = controller.target
    tab.mode, tab.backend = mode, backend
    calls = []

    def deny(message, title, style, parent):
        assert style & wx.NO_DEFAULT
        calls.append(message)
        return wx.NO

    monkeypatch.setattr(wx, "MessageBox", deny)
    controller.heard("run the build", "once")
    assert len(calls) == 1 and "run the build" in calls[0] and "Fix build" in calls[0]
    assert not tab.messages


def test_wake_preserves_project_target_and_starts_fresh_after_idle(controller):
    controller.hands_free = True
    assistant = controller.assistant
    assistant.messages.append("old")
    assistant._last_finished_at = voice.time.monotonic() - 1801
    controller.heard("what time is it", "wake")
    assert assistant.messages == ["what time is it"]
    assert assistant._voice_reply
    assert assistant.tab_title == "Assistant"
    controller.heard("New conversation.", "wake")
    assert not assistant.messages
    controller.heard("check the tests", "locked")
    assert controller.target.messages == ["check the tests"]


def test_first_wake_opens_a_background_plan_tab_without_changing_project(controller, monkeypatch):
    from blindpilot_app import _MODE_VALUES
    from dialog_tasks import TaskSlot

    tabs = controller.frame._session_panels()
    tabs.remove(controller.assistant)
    controller.hands_free = True
    controller.folder = TaskSlot(lambda call, *args: call(*args), lambda work: work())
    monkeypatch.setattr(voice, "_assistant_folder", lambda: "separate")
    selections = []

    def add(folder, session_title, activate):
        assert not activate
        tab = Tab(session_title, folder)
        tab.mode = "bypassPermissions"
        tab.mode_picker = SimpleNamespace(SetSelection=selections.append)
        tabs.append(tab)
        return tab

    controller.frame._add_session = add
    controller.heard("what day is it", "wake")
    assert controller.assistant.cwd == "separate"
    assert controller.assistant.messages == ["what day is it"]
    assert selections == [_MODE_VALUES.index("plan")]
    assert controller.target is tabs[0]


def test_project_switch_requires_unique_match_and_never_falls_back(controller):
    controller.hands_free = True
    tab = controller.target
    controller.heard("Talk to the assistant.", "locked")
    assert controller.target is controller.assistant
    controller.heard("Talk to blind pilot", "locked")
    assert controller.target is tab
    controller.frame._session_panels().append(Tab("Another", "blind-pilot"))
    controller.heard("Talk to blind pilot", "locked")
    controller.heard("Never send this", "locked")
    assert controller.target is None
    assert not tab.messages


def test_never_queue_or_execute_slash_commands(controller):
    controller.hands_free = True
    controller.heard("/exit", "once")
    controller.target.busy = True
    controller.heard("send this", "locked")
    assert not controller.target.messages


def test_shutdown_discards_even_queued_callbacks(controller):
    tab = controller.target
    controller.hands_free = True
    frame = controller.frame
    frame._voice_controller = controller
    voice.shutdown(frame)
    voice.shutdown(frame)
    controller.heard("send this", "once")
    assert not tab.messages
