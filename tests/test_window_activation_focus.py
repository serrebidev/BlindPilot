"""Switching back to the window must not move focus to the Attach button.

Issue #25: Alt+Tab back into BlindPilot landed on Attach instead of the
prompt, so every message started with a hunt for the field it is typed in.
The frame now remembers which of its controls had focus when it was
deactivated and restores that control on activation, falling back to the
mode's starting control (the prompt) when there is nothing to restore.

The restore is deferred: doing it inside the activation handler (the
v0.61.1 shape) lost to whatever wx and the screen reader did with focus
after the handler returned — #25 reopened under JAWS 2027, where focus
still landed on Attach. The restore now runs after the activation has
been fully processed, and the settle then re-asserts it repeatedly for
about a second, because JAWS's pass after activation lands at a variable
time — one check was not enough, which is why the failure looked random.
A wake from sleep re-runs the restore too, with a longer settle, since a
Modern Standby wake does not always deliver a fresh activation event.
Focus changes can be recorded in the log (Preferences, off by default)
so the next failure leaves a trace instead of a guess.

The same log then caught a second failure, at send time rather than on
switching windows: after sending, focus slid prompt, Attach, Slash, Send,
Permission mode, one step a second, no keys pressed, and Ctrl+Enter in the
prompt landed on Attach instead of sending. The app never disables the
prompt or moves focus during a turn -- the slide arrives from outside the
app's code -- so the fix defends focus instead: a move onto the bottom
row during a run, with no Tab and no click behind it, goes back to the
prompt; sending anchors focus on the prompt; a finished turn returns it
there; and Ctrl+Enter sends from anywhere on the bottom row.
"""

from __future__ import annotations

import contextlib
import logging
import time

import pytest
import wx

import blindpilot_app
import chat_integration


@contextlib.contextmanager
def _running_app():
    owns = wx.GetApp() is None
    app = wx.GetApp() or wx.App(False)
    try:
        yield app
    finally:
        if owns:
            app.ProcessPendingEvents()
            wx.Yield()


def _frame(monkeypatch, tmp_path):
    saved: dict[str, object] = {"setup_complete": True, "app_mode": "agent"}
    monkeypatch.setattr(blindpilot_app, "_load_config", lambda: dict(saved))
    monkeypatch.setattr(blindpilot_app, "_save_config", lambda value: saved.update(value))
    monkeypatch.setattr(chat_integration, "database_path", lambda: tmp_path / "chat.sqlite3")
    monkeypatch.setattr(chat_integration, "import_existing_accessible_ai_data", lambda _t: None)
    return blindpilot_app.MainFrame(str(tmp_path))


def _activate(frame, active: bool) -> wx.ActivateEvent:
    return wx.ActivateEvent(wx.wxEVT_ACTIVATE, active, frame.GetId())


def _fake_prompt(page, taken: list[str]) -> None:
    # The test frame is never shown; on a real screen the prompt is.
    page.prompt.IsShownOnScreen = lambda: True
    page.prompt.SetFocus = lambda: taken.append("prompt")


def _show_page(page) -> None:
    """Let focus_prompt run: it checks the panel is on screen too.

    Only after the frame's startup CallAfters have drained -- setting
    this earlier lets them land on the prompt and pollute the record.
    """
    page.IsShownOnScreen = lambda: True


def test_activation_restores_the_control_that_had_focus(monkeypatch, tmp_path):
    with _running_app() as app:
        frame = _frame(monkeypatch, tmp_path)
        try:
            frame.IsActive = lambda: True
            app.ProcessPendingEvents()
            page = frame.notebook.GetCurrentPage()
            assert isinstance(page, blindpilot_app.SessionPanel)
            monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: page.prompt))
            frame._on_window_activate(_activate(frame, False))

            taken: list[str] = []
            _fake_prompt(page, taken)
            frame.focus_for_mode = lambda: taken.append("fallback")

            frame._on_window_activate(_activate(frame, True))
            app.ProcessPendingEvents()

            assert taken == ["prompt"]
        finally:
            frame.Destroy()


def test_the_restore_runs_after_wx_puts_focus_where_it_remembers(monkeypatch, tmp_path):
    """The reopen: wx finishes activation after the handler and moves
    focus to its own remembered control (Attach under JAWS). The deferred
    restore must land after that move, not before it."""
    with _running_app() as app:
        frame = _frame(monkeypatch, tmp_path)
        try:
            frame.IsActive = lambda: True
            app.ProcessPendingEvents()
            page = frame.notebook.GetCurrentPage()
            assert isinstance(page, blindpilot_app.SessionPanel)
            monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: page.prompt))
            frame._on_window_activate(_activate(frame, False))

            taken: list[str] = []
            _fake_prompt(page, taken)
            page.add_btn.SetFocus = lambda: taken.append("attach")
            frame.focus_for_mode = lambda: taken.append("fallback")

            frame._on_window_activate(_activate(frame, True))
            # wx's own post-activation focus restore, landing on Attach.
            page.add_btn.SetFocus()
            app.ProcessPendingEvents()

            assert taken == ["attach", "prompt"]
        finally:
            frame.Destroy()


def test_focus_is_restored_when_the_platform_clears_it_before_deactivation(monkeypatch, tmp_path):
    with _running_app() as app:
        frame = _frame(monkeypatch, tmp_path)
        try:
            app.ProcessPendingEvents()
            page = frame.notebook.GetCurrentPage()
            assert isinstance(page, blindpilot_app.SessionPanel)
            active = True
            focused = page.prompt
            frame.IsActive = lambda: active
            monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: focused))
            page.prompt.GetEventHandler().ProcessEvent(wx.ChildFocusEvent(page.prompt))

            active = False
            focused = None
            frame._on_window_activate(_activate(frame, False))

            active = True
            frame._on_window_activate(_activate(frame, True))
            taken: list[str] = []
            _fake_prompt(page, taken)
            frame.focus_for_mode = lambda: taken.append("fallback")
            app.ProcessPendingEvents()

            # A late focus change on return must still have a target to restore.
            taken.clear()
            focused = page.add_btn
            frame._activation_focus_timer.Stop()
            frame._settle_activation_focus()

            assert taken == ["prompt"]
        finally:
            frame.Destroy()


def test_a_second_activation_while_a_restore_is_queued_queues_no_second_restore(
    monkeypatch, tmp_path
):
    """The Windows hang: SetFocus into a not-foreground window queues
    another activation. Activations must coalesce into the restore that
    is already queued, never feed it."""
    with _running_app() as app:
        frame = _frame(monkeypatch, tmp_path)
        try:
            frame.IsActive = lambda: True
            app.ProcessPendingEvents()
            page = frame.notebook.GetCurrentPage()
            assert isinstance(page, blindpilot_app.SessionPanel)
            monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: page.prompt))
            frame._on_window_activate(_activate(frame, False))

            taken: list[str] = []
            _fake_prompt(page, taken)
            frame.focus_for_mode = lambda: taken.append("fallback")

            frame._on_window_activate(_activate(frame, True))
            frame._on_window_activate(_activate(frame, True))
            app.ProcessPendingEvents()

            assert taken == ["prompt"]
        finally:
            frame.Destroy()


def test_activation_without_a_remembered_control_starts_in_the_prompt(monkeypatch, tmp_path):
    with _running_app() as app:
        frame = _frame(monkeypatch, tmp_path)
        try:
            frame.IsActive = lambda: True
            app.ProcessPendingEvents()
            taken: list[str] = []
            frame.focus_for_mode = lambda: taken.append("fallback")

            frame._on_window_activate(_activate(frame, True))
            app.ProcessPendingEvents()

            assert taken == ["fallback"]
        finally:
            frame.Destroy()


def test_a_remembered_control_that_is_gone_falls_back(monkeypatch, tmp_path):
    with _running_app() as app:
        frame = _frame(monkeypatch, tmp_path)
        try:
            frame.IsActive = lambda: True
            app.ProcessPendingEvents()

            class Gone:
                def IsShownOnScreen(self) -> bool:
                    return False

                def IsEnabled(self) -> bool:
                    return True

                def SetFocus(self) -> None:
                    raise AssertionError("a hidden control must not take focus")

            frame._focus_before_deactivate = Gone()  # type: ignore[assignment]
            taken: list[str] = []
            frame.focus_for_mode = lambda: taken.append("fallback")

            frame._on_window_activate(_activate(frame, True))
            app.ProcessPendingEvents()

            assert taken == ["fallback"]
        finally:
            frame.Destroy()


class _Elsewhere:
    """A focused control, in this window or another one."""

    def __init__(self, top_level: object) -> None:
        self._top_level = top_level

    def GetTopLevelParent(self) -> object:
        return self._top_level


def _settle_setup(monkeypatch, tmp_path, taken: list[str]):
    frame = _frame(monkeypatch, tmp_path)
    # The test frame is never shown, so it never reports itself active;
    # on a real screen the window the user Alt+Tabbed back to is.
    frame.IsActive = lambda: True
    page = frame.notebook.GetCurrentPage()
    assert isinstance(page, blindpilot_app.SessionPanel)
    _fake_prompt(page, taken)
    return frame, page


def test_the_settle_reasserts_focus_that_landed_on_attach(monkeypatch, tmp_path):
    with _running_app() as app:
        taken: list[str] = []
        frame, page = _settle_setup(monkeypatch, tmp_path, taken)
        try:
            app.ProcessPendingEvents()
            monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: _Elsewhere(frame)))
            frame._activation_focus_target = page.prompt
            frame._settle_activation_focus()
            assert taken == ["prompt"]
        finally:
            frame.Destroy()


def test_the_settle_leaves_focus_that_is_already_on_the_prompt(monkeypatch, tmp_path):
    with _running_app() as app:
        taken: list[str] = []
        frame, page = _settle_setup(monkeypatch, tmp_path, taken)
        try:
            app.ProcessPendingEvents()
            monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: page.prompt))
            frame._activation_focus_target = page.prompt
            frame._settle_activation_focus()
            assert taken == []
        finally:
            frame.Destroy()


def test_the_settle_never_steals_focus_from_another_window(monkeypatch, tmp_path):
    with _running_app() as app:
        taken: list[str] = []
        frame, page = _settle_setup(monkeypatch, tmp_path, taken)
        try:
            app.ProcessPendingEvents()
            other = _Elsewhere(object())
            monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: other))
            frame._activation_focus_target = page.prompt
            frame._settle_activation_focus()
            assert taken == []
        finally:
            frame.Destroy()


def test_the_settle_keeps_trying_until_focus_is_on_the_prompt(monkeypatch, tmp_path):
    with _running_app() as app:
        taken: list[str] = []
        frame, page = _settle_setup(monkeypatch, tmp_path, taken)
        try:
            app.ProcessPendingEvents()
            monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: _Elsewhere(frame)))
            frame._activation_focus_target = page.prompt
            frame._settle_activation_focus()
            frame._settle_activation_focus()
            frame._settle_activation_focus()
            assert taken == ["prompt", "prompt", "prompt"]

            # Once focus is on the prompt, the next check stops on its own.
            monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: page.prompt))
            frame._settle_activation_focus()
            assert taken == ["prompt", "prompt", "prompt"]
        finally:
            frame.Destroy()


def test_the_settle_stops_after_its_attempts(monkeypatch, tmp_path):
    with _running_app() as app:
        taken: list[str] = []
        frame, page = _settle_setup(monkeypatch, tmp_path, taken)
        try:
            app.ProcessPendingEvents()
            monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: _Elsewhere(frame)))
            frame._activation_focus_target = page.prompt
            frame._activation_settle_attempts = blindpilot_app._ACTIVATION_FOCUS_SETTLE_ATTEMPTS - 1
            frame._settle_activation_focus()
            assert taken == ["prompt"]
            # The last attempt schedules no further check.
            assert frame._activation_focus_timer is None
        finally:
            frame.Destroy()


def test_waking_from_sleep_re_runs_the_restore_with_a_longer_settle(monkeypatch, tmp_path):
    with _running_app() as app:
        frame = _frame(monkeypatch, tmp_path)
        try:
            frame.IsActive = lambda: True
            app.ProcessPendingEvents()
            page = frame.notebook.GetCurrentPage()
            assert isinstance(page, blindpilot_app.SessionPanel)
            taken: list[str] = []
            _fake_prompt(page, taken)
            frame._last_focused_child = page.prompt

            frame._on_power_resumed(wx.PowerEvent(wx.wxEVT_POWER_RESUME))
            app.ProcessPendingEvents()

            assert taken == ["prompt"]
            assert frame._activation_settle_max == blindpilot_app._ACTIVATION_FOCUS_RESUME_ATTEMPTS
        finally:
            frame.Destroy()


@pytest.mark.parametrize("text_view", [False, True])
def test_tab_from_either_responses_view_goes_to_the_prompt(monkeypatch, tmp_path, text_view):
    monkeypatch.setattr(blindpilot_app.SETTINGS, "text_view", text_view)
    with _running_app():
        frame = _frame(monkeypatch, tmp_path)
        try:
            page = frame.notebook.GetCurrentPage()
            responses = page._responses_ctrl()
            focused = responses

            def focus_prompt():
                nonlocal focused
                focused = page.prompt

            monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: focused))
            page.focus_prompt = focus_prompt

            assert frame._route_agent_tab(responses, shift=False)
            assert focused is page.prompt
        finally:
            frame.Destroy()


def test_prompt_actions_follow_send_add_order(monkeypatch, tmp_path):
    with _running_app():
        frame = _frame(monkeypatch, tmp_path)
        try:
            page = frame.notebook.GetCurrentPage()
            expected = [page.prompt, page.send_btn, page.add_btn]
            assert [child for child in page.GetChildren() if child in expected] == expected

            focused = []
            for action in expected[1:]:
                action.SetFocus = lambda action=action: focused.append(action)
                page.focus_first_action()
                action.Disable()
            assert focused == expected[1:]
        finally:
            frame.Destroy()


@pytest.mark.parametrize("text_view", [False, True])
def test_focus_log_names_the_responses_control(monkeypatch, tmp_path, caplog, text_view):
    monkeypatch.setattr(blindpilot_app.SETTINGS, "text_view", text_view)
    monkeypatch.setattr(blindpilot_app.SETTINGS, "debug_focus", True)
    with _running_app():
        frame = _frame(monkeypatch, tmp_path)
        try:
            page = frame.notebook.GetCurrentPage()
            responses = page._responses_ctrl()
            frame.IsActive = lambda: True
            # A native control can notify its parent before the focus query updates.
            monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: page.prompt))
            with caplog.at_level(logging.DEBUG, logger="blindpilot.focus"):
                responses.GetEventHandler().ProcessEvent(wx.ChildFocusEvent(responses))

            # The line also says what moved focus: here, the test itself.
            assert any(
                line.startswith(f"focused {type(responses).__name__}(Responses) by ")
                and line.endswith(" (remembered)")
                for line in caplog.messages
            )
            assert frame._last_focused_child is responses
        finally:
            frame.Destroy()


def test_focus_changes_are_logged_only_when_the_setting_is_on(monkeypatch, caplog):
    monkeypatch.setattr(blindpilot_app.SETTINGS, "debug_focus", True)
    blindpilot_app._apply_focus_logging()
    with caplog.at_level(logging.DEBUG, logger="blindpilot.focus"):
        blindpilot_app._log_focus("focus test line")
    assert "focus test line" in caplog.text

    caplog.clear()
    monkeypatch.setattr(blindpilot_app.SETTINGS, "debug_focus", False)
    blindpilot_app._apply_focus_logging()
    with caplog.at_level(logging.DEBUG, logger="blindpilot.focus"):
        blindpilot_app._log_focus("focus test line")
    assert "focus test line" not in caplog.text


class _StubWorker:
    """A worker that starts and stays alive, so a turn is in progress."""

    def __init__(self) -> None:
        self.cancelled = False

    def start(self) -> None:
        pass

    def is_alive(self) -> bool:
        return True

    def accepting_input(self) -> bool:
        return False

    def cancel(self) -> None:
        self.cancelled = True


def _run_setup(monkeypatch, tmp_path, taken: list[str]):
    """A frame with a run in progress and the prompt faked for focus."""
    frame = _frame(monkeypatch, tmp_path)
    frame.IsActive = lambda: True
    page = frame.notebook.GetCurrentPage()
    assert isinstance(page, blindpilot_app.SessionPanel)
    _fake_prompt(page, taken)
    page._worker = _StubWorker()
    return frame, page


def _slide(page, control) -> None:
    """A focus landing with nothing behind it, as the log caught it."""
    control.GetEventHandler().ProcessEvent(wx.ChildFocusEvent(control))


def test_a_spontaneous_focus_move_during_a_run_returns_to_the_prompt(monkeypatch, tmp_path):
    """The slide: focus lands on Attach mid-turn with no Tab and no click."""
    with _running_app() as app:
        taken: list[str] = []
        frame, page = _run_setup(monkeypatch, tmp_path, taken)
        try:
            app.ProcessPendingEvents()
            _show_page(page)
            _slide(page, page.add_btn)

            assert taken == ["prompt"]
            # The slide is never remembered as the place to restore to.
            assert frame._last_focused_child is not page.add_btn
        finally:
            frame.Destroy()


def test_a_focus_move_with_no_run_in_progress_is_left_alone(monkeypatch, tmp_path):
    """Outside a run the guard does nothing: Tabbing around is normal."""
    with _running_app() as app:
        taken: list[str] = []
        frame = _frame(monkeypatch, tmp_path)
        try:
            frame.IsActive = lambda: True
            app.ProcessPendingEvents()
            page = frame.notebook.GetCurrentPage()
            assert isinstance(page, blindpilot_app.SessionPanel)
            _fake_prompt(page, taken)
            _slide(page, page.add_btn)

            assert taken == []
            assert frame._last_focused_child is page.add_btn
        finally:
            frame.Destroy()


def test_a_tab_move_during_a_run_is_allowed(monkeypatch, tmp_path):
    """A Tab the char hook routed is the user's own move, not a slide."""
    with _running_app() as app:
        taken: list[str] = []
        frame, page = _run_setup(monkeypatch, tmp_path, taken)
        try:
            app.ProcessPendingEvents()
            _show_page(page)
            frame._tab_pressed_at = time.monotonic()
            _slide(page, page.add_btn)

            assert taken == []
            assert frame._last_focused_child is page.add_btn
        finally:
            frame.Destroy()


def test_a_click_move_during_a_run_is_allowed(monkeypatch, tmp_path):
    """A click is the user's own move too: the button is down as focus lands."""
    with _running_app() as app:
        taken: list[str] = []
        frame, page = _run_setup(monkeypatch, tmp_path, taken)
        try:
            app.ProcessPendingEvents()
            _show_page(page)

            class _MouseDown:
                def LeftIsDown(self) -> bool:
                    return True

                def RightIsDown(self) -> bool:
                    return False

            monkeypatch.setattr(wx, "GetMouseState", lambda: _MouseDown())
            _slide(page, page.add_btn)

            assert taken == []
            assert frame._last_focused_child is page.add_btn
        finally:
            frame.Destroy()


def test_routing_a_tab_marks_the_move_as_user_initiated(monkeypatch, tmp_path):
    """Tab from the prompt routes through the hook and marks the move."""
    with _running_app() as app:
        frame = _frame(monkeypatch, tmp_path)
        try:
            frame.IsActive = lambda: True
            app.ProcessPendingEvents()
            page = frame.notebook.GetCurrentPage()
            assert isinstance(page, blindpilot_app.SessionPanel)
            monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: page.prompt))
            event = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
            event.SetKeyCode(wx.WXK_TAB)
            frame.GetEventHandler().ProcessEvent(event)

            assert time.monotonic() - frame._tab_pressed_at < blindpilot_app._TAB_FOCUS_SECONDS
        finally:
            frame.Destroy()


def test_sending_returns_focus_to_the_prompt(monkeypatch, tmp_path):
    """Sending anchors focus on the prompt, however the send started."""
    with _running_app() as app:
        frame = _frame(monkeypatch, tmp_path)
        try:
            frame.IsActive = lambda: True
            app.ProcessPendingEvents()
            page = frame.notebook.GetCurrentPage()
            assert isinstance(page, blindpilot_app.SessionPanel)
            taken: list[str] = []
            _fake_prompt(page, taken)
            _show_page(page)
            page.prompt.SetValue("hello")
            monkeypatch.setattr(
                blindpilot_app.backend_workers,
                "create_worker",
                lambda *_args, **_kwargs: _StubWorker(),
            )
            page.send_now()

            assert taken == ["prompt"]
            assert page.send_btn.IsEnabled() is False
        finally:
            frame.Destroy()


@pytest.mark.parametrize("text_view", [False, True])
@pytest.mark.parametrize("how", ["queued", "delivered", "option"])
def test_a_send_never_takes_a_reader_out_of_the_responses(monkeypatch, tmp_path, how, text_view):
    """Reading while muse.ai works: the queued message going out moves nobody."""
    with _running_app() as app:
        taken: list[str] = []
        monkeypatch.setattr(blindpilot_app.SETTINGS, "text_view", text_view)
        monkeypatch.setattr(blindpilot_app.SETTINGS, "notify_in_background", False)
        frame, page = _run_setup(monkeypatch, tmp_path, taken)
        try:
            app.ProcessPendingEvents()
            _show_page(page)
            page._backend = page._session_backend = blindpilot_app.BACKEND_MUSEAI
            page._museai_main_required = False
            monkeypatch.setattr(page, "_watch_museai_later", lambda *_args: None)
            started = []

            def create(*_args, **_kwargs):
                started.append(_StubWorker())
                return started[-1]

            monkeypatch.setattr(blindpilot_app.backend_workers, "create_worker", create)
            responses = page._responses_ctrl()
            monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: responses))
            if how == "queued":
                page.prompt.SetValue("and one more thing")
                page._queue_message()
                page._on_worker_finished()
            elif how == "delivered":
                page._worker = None
                assert page.deliver("from another tab")
            else:
                page._worker = None
                page._pending_decision = "d1"
                page._pick_option(
                    blindpilot_app.Row("option", "Option: Yes", "Yes", 1, decision_id="d1")
                )

            assert len(started) == 1
            assert taken == []
        finally:
            frame.Destroy()


def test_a_queued_message_going_out_leaves_focus_on_the_tab_strip(monkeypatch, tmp_path):
    """Only the person's own send moves focus to the prompt."""
    with _running_app() as app:
        taken: list[str] = []
        frame, page = _run_setup(monkeypatch, tmp_path, taken)
        try:
            app.ProcessPendingEvents()
            _show_page(page)
            page._worker = None
            monkeypatch.setattr(
                blindpilot_app.backend_workers, "create_worker", lambda *_a, **_k: _StubWorker()
            )
            monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: frame.tab_switcher))
            assert page.deliver("hello")

            assert taken == []
        finally:
            frame.Destroy()


def test_a_slide_out_of_the_responses_goes_back_to_them(monkeypatch, tmp_path):
    """The guard returns a reader to the list, not to the prompt."""
    with _running_app() as app:
        taken: list[str] = []
        frame, page = _run_setup(monkeypatch, tmp_path, taken)
        try:
            app.ProcessPendingEvents()
            _show_page(page)
            responses = page._responses_ctrl()
            responses.IsShownOnScreen = lambda: True
            responses.SetFocus = lambda: taken.append("responses")
            _slide(page, responses)
            _slide(page, page.add_btn)

            assert taken == ["responses"]
            assert frame._last_focused_child is responses
        finally:
            frame.Destroy()


def test_an_activation_with_nothing_remembered_keeps_the_reader_in_place(monkeypatch, tmp_path):
    """Two activations in a row: the second one used to go to the prompt."""
    with _running_app() as app:
        taken: list[str] = []
        frame, page = _run_setup(monkeypatch, tmp_path, taken)
        try:
            app.ProcessPendingEvents()
            _show_page(page)
            responses = page._responses_ctrl()
            responses.IsShownOnScreen = lambda: True
            responses.SetFocus = lambda: taken.append("responses")
            _slide(page, responses)
            frame._focus_before_deactivate = None
            frame._on_window_activate(_activate(frame, True))
            app.ProcessPendingEvents()

            assert taken == ["responses"]
        finally:
            frame.Destroy()


def test_alt_e_reaches_permission_mode_during_a_run(monkeypatch, tmp_path):
    with _running_app() as app:
        taken: list[str] = []
        frame, page = _run_setup(monkeypatch, tmp_path, taken)
        try:
            app.ProcessPendingEvents()
            _show_page(page)
            monkeypatch.setattr(wx, "GetKeyState", lambda key: key == wx.WXK_ALT)
            _slide(page, page.mode_picker)

            assert taken == []
            assert frame._last_focused_child is page.mode_picker
        finally:
            frame.Destroy()


def test_a_tab_while_focus_settles_is_not_undone(monkeypatch, tmp_path):
    with _running_app() as app:
        taken: list[str] = []
        frame, page = _run_setup(monkeypatch, tmp_path, taken)
        try:
            app.ProcessPendingEvents()
            frame._schedule_activation_restore(page.prompt, 7)
            assert frame._activation_focus_timer is not None
            event = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
            event.SetKeyCode(wx.WXK_TAB)
            frame.GetEventHandler().ProcessEvent(event)

            assert frame._activation_focus_timer is None
        finally:
            frame.Destroy()


def test_ctrl_enter_on_attach_sends_instead_of_opening_it(monkeypatch, tmp_path):
    """Ctrl+Enter is the send key, even when focus has slid onto Attach."""
    with _running_app() as app:
        frame = _frame(monkeypatch, tmp_path)
        try:
            frame.IsActive = lambda: True
            app.ProcessPendingEvents()
            page = frame.notebook.GetCurrentPage()
            assert isinstance(page, blindpilot_app.SessionPanel)
            taken: list[str] = []
            _fake_prompt(page, taken)
            _show_page(page)
            page.prompt.SetValue("hello")
            opened: list[str] = []
            monkeypatch.setattr(page, "attach_files", lambda: opened.append("attach"))
            monkeypatch.setattr(
                blindpilot_app.backend_workers,
                "create_worker",
                lambda *_args, **_kwargs: _StubWorker(),
            )
            monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: page.add_btn))
            event = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
            event.SetKeyCode(wx.WXK_RETURN)
            event.SetControlDown(True)
            frame.GetEventHandler().ProcessEvent(event)

            assert opened == []
            assert page._worker is not None
            assert page.send_btn.IsEnabled() is False
            assert taken == ["prompt"]
        finally:
            frame.Destroy()


def test_turn_end_returns_focus_to_the_prompt(monkeypatch, tmp_path):
    """A finished turn returns focus from the bottom row to the prompt."""
    with _running_app() as app:
        taken: list[str] = []
        frame, page = _run_setup(monkeypatch, tmp_path, taken)
        try:
            app.ProcessPendingEvents()
            _show_page(page)
            monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: page.mode_picker))
            monkeypatch.setattr(blindpilot_app.SETTINGS, "notify_in_background", False)
            page._on_worker_finished()

            assert taken == ["prompt"]
        finally:
            frame.Destroy()


def test_turn_end_leaves_focus_in_the_responses(monkeypatch, tmp_path):
    """Reading the answer is not interrupted by the turn ending."""
    with _running_app() as app:
        taken: list[str] = []
        frame, page = _run_setup(monkeypatch, tmp_path, taken)
        try:
            app.ProcessPendingEvents()
            _show_page(page)
            responses = page._responses_ctrl()
            monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: responses))
            monkeypatch.setattr(blindpilot_app.SETTINGS, "notify_in_background", False)
            page._on_worker_finished()

            assert taken == []
        finally:
            frame.Destroy()


def test_a_native_tab_along_the_row_during_a_run_is_allowed(monkeypatch, tmp_path):
    """Tab from Attach to Slash is native, not routed, and still the user's own.

    0.68.0 trusted only routed Tabs, so a mid-run Tab from Attach went back
    to the prompt and Stop could not be reached from the keyboard.
    """
    with _running_app() as app:
        taken: list[str] = []
        frame, page = _run_setup(monkeypatch, tmp_path, taken)
        try:
            app.ProcessPendingEvents()
            _show_page(page)
            monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: page.add_btn))
            event = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
            event.SetKeyCode(wx.WXK_TAB)
            frame.GetEventHandler().ProcessEvent(event)
            _slide(page, page.mode_picker)

            assert taken == []
            assert frame._last_focused_child is page.mode_picker
        finally:
            frame.Destroy()


def test_an_old_tab_does_not_wave_a_later_slide_through(monkeypatch, tmp_path):
    """A Tab seconds ago is not behind a move now: the slide still goes back."""
    with _running_app() as app:
        taken: list[str] = []
        frame, page = _run_setup(monkeypatch, tmp_path, taken)
        try:
            app.ProcessPendingEvents()
            _show_page(page)
            frame._tab_pressed_at = time.monotonic() - 5
            _slide(page, page.add_btn)

            assert taken == ["prompt"]
        finally:
            frame.Destroy()


def test_the_focus_log_names_the_code_that_moved_focus():
    """The focus log says which function moved focus, innermost first."""

    def _on_child_focus() -> str:
        return blindpilot_app._focus_mover()

    def focus_prompt() -> str:
        return _on_child_focus()

    assert focus_prompt().startswith("by focus_prompt:")
