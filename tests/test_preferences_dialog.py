"""Preferences… (Cmd+,) opens the Options menu's settings in one dialog.

The dialog must read the live settings, and applying it must write them back
through the same switches the menu items use, so menu and dialog can never
disagree. The frame is stubbed with the menu items the applier touches.
"""

from __future__ import annotations

import pytest

import blindpilot_app as app
from doubles import Earcons

wx = pytest.importorskip("wx")


@pytest.fixture(autouse=True)
def restore_settings():
    """Put the global SETTINGS singleton back after every test here.

    Applying the dialog writes through the live process-wide SETTINGS object,
    and the suite is shuffled randomly, so a test that changes it and leaves
    it changed breaks whichever test next reads the defaults -- observed as
    test_sound_cues failing only under some seeds.
    """
    before = dict(app.SETTINGS.__dict__)
    yield
    app.SETTINGS.__dict__.clear()
    app.SETTINGS.__dict__.update(before)


def _item(label: str, checked: bool = False):
    menu = wx.Menu()
    item = menu.AppendCheckItem(wx.ID_ANY, label)
    item.Check(checked)
    return item


class _FrameStub:
    """Enough of MainFrame for _apply_preferences to run against.

    The menus stay referenced: a wx.MenuItem is owned by its wx.Menu, and if
    the menu itself is collected the C++ item left behind is a dangling
    pointer that crashes on the next IsChecked().
    """

    def __init__(self):
        self._menus: list[wx.Menu] = []

        def _checked(label: str, checked: bool):
            menu = wx.Menu()
            item = menu.AppendCheckItem(wx.ID_ANY, label)
            item.Check(checked)
            self._menus.append(menu)
            return item

        self._rows_item = _checked("Live activity", app.SETTINGS.live_rows)
        self._speak_item = _checked("Speak activity", app.SETTINGS.speak_live)
        self._thinking_item = _checked("Reasoning", app.SETTINGS.show_thinking)
        self._sounds_item = _checked("Sound cues", app.SETTINGS.sounds_enabled)
        self._text_view_item = _checked("Text view", app.SETTINGS.text_view)
        self._narration_items = {
            app.NARRATION_EVERYTHING: _checked("Follow everything", True),
            app.NARRATION_KEEP_UP: _checked("Keep up", False),
        }
        self._detail_items = {
            mode: _checked(label, mode == app.SETTINGS.tool_detail)
            for mode, (label, _hidden) in app.TOOL_DETAIL.items()
        }
        self._apply_tool_detail = lambda: app.MainFrame._apply_tool_detail(self)
        self._sound_cue_items = {
            cue: _checked(label, app.SETTINGS.sound_cues.get(cue, True))
            for cue, label, _help in app.SOUND_CUES
        }
        self._cue_loop_item = _checked("Loop", app.SETTINGS.progress_cue == app.CUE_LOOP)
        self._cue_periodic_item = _checked(
            "Periodic", app.SETTINGS.progress_cue == app.CUE_PERIODIC
        )
        self._cue_off_item = _checked("Off", app.SETTINGS.progress_cue == app.CUE_OFF)
        self._automatic_updates_item = _checked("Auto updates", True)
        self.announced: list[str] = []

        self.earcons = Earcons()

        # The catalog timer is arm/re-arm/disarm work on a real wx.Timer, which
        # a stub window cannot own; recording the call is what this checks.
        self._model_timer = None
        self.timers_synced = 0

        def _sync_model_timer():
            self.timers_synced += 1

        self._sync_model_timer = _sync_model_timer

        class _Notebook:
            def GetPageCount(self):
                return 0

            def GetPage(self, _i):
                return None

        self.notebook = _Notebook()

        def _session_panels():
            return []

        self._session_panels = _session_panels

        def _turn_in_flight():
            return False

        self._turn_in_flight = _turn_in_flight

    def _announce_setting(self, text: str) -> None:
        self.announced.append(text)


def test_the_dialog_reads_the_live_settings(wx_app):
    dialog = app.PreferencesDialog(None)

    try:
        assert dialog.tool_detail == app.SETTINGS.tool_detail
        assert dialog.live_rows == app.SETTINGS.live_rows
        assert dialog.speak_live == app.SETTINGS.speak_live
        assert dialog.sounds_enabled == app.SETTINGS.sounds_enabled
        assert dialog.narration_selection() == app.SETTINGS.narration
        assert dialog.sound_cues == app.SETTINGS.sound_cues
        assert dialog.progress_cue == app.SETTINGS.progress_cue
        assert dialog.progress_interval == app.SETTINGS.progress_cue_seconds
        assert dialog.model_refresh_minutes == app.SETTINGS.model_refresh_minutes
        assert dialog.text_view == app.SETTINGS.text_view
        assert dialog.appearance == app.SETTINGS.appearance
    finally:
        dialog.Destroy()


def test_the_model_refresh_interval_always_comes_back_valid(wx_app):
    dialog = app.PreferencesDialog(None)

    try:
        dialog._model_refresh.SetValue(99999)
        assert dialog.model_refresh_minutes == app.MODEL_REFRESH_MINUTES_MAX
        dialog._model_refresh.SetValue(0)
        assert dialog.model_refresh_minutes == 0
    finally:
        dialog.Destroy()


def test_toggling_the_sound_master_switch_disables_the_cue_checks(wx_app):
    dialog = app.PreferencesDialog(None)

    try:
        dialog._sounds.SetValue(False)
        dialog._sync_sound_checks()
        for check in dialog._cue_checks.values():
            assert not check.IsEnabled()
        dialog._sounds.SetValue(True)
        dialog._sync_sound_checks()
        for check in dialog._cue_checks.values():
            assert check.IsEnabled()
    finally:
        dialog.Destroy()


def test_the_working_sound_choices_do_not_repeat_the_group_name(wx_app):
    """The group box already says "Working sound"; three rows each starting
    with it read as one long item."""
    dialog = app.PreferencesDialog(None)

    try:
        choices = [dialog._cue_box.GetString(i) for i in range(dialog._cue_box.GetCount())]
        assert choices == [
            "Continuous",
            f"Every N seconds ({app.CUE_SECONDS_MIN}-{app.CUE_SECONDS_MAX})",
            "Off",
        ]
    finally:
        dialog.Destroy()


def test_the_interval_is_only_editable_for_the_periodic_cue(wx_app):
    dialog = app.PreferencesDialog(None)

    try:
        dialog._cue_box.SetSelection(0)
        dialog._sync_interval()
        assert not dialog._interval.IsEnabled()
        dialog._cue_box.SetSelection(1)
        dialog._sync_interval()
        assert dialog._interval.IsEnabled()

        # And the interval the dialog exposes always comes back valid, whatever
        # the spin control contains.
        dialog._interval.SetValue(5000)
        assert 2 <= dialog.progress_interval <= 120
    finally:
        dialog.Destroy()


def test_applying_the_dialog_updates_the_settings_and_the_menus(wx_app, monkeypatch):
    saved: list[dict] = []
    monkeypatch.setattr(app, "_load_config", dict)
    monkeypatch.setattr(app, "_save_config", lambda cfg: saved.append(dict(cfg)) or True)
    frame = _FrameStub()

    class _Dialog:
        def narration_selection(self):
            return app.NARRATION_KEEP_UP

        tool_detail = "clean"
        live_rows = False
        speak_live = False
        show_thinking = True
        sounds_enabled = False
        sound_cues = {cue: False for cue, _label, _help in app.SOUND_CUES}
        text_view = True
        ask_written_questions = False
        notify_in_background = False
        read_back_sent = False
        remember_model = False
        codex_read_only = False
        send_with_ctrl_enter = True
        chat_auto_titles = True
        claude_chrome = False
        codex_browser = False
        prompt_suggestions = True
        switch_on_credit = False
        auto_continue_at_limit = False
        spend_codex_resets = True
        debug_focus = True
        appearance = app.APPEARANCE_SYSTEM
        progress_cue = app.CUE_OFF
        progress_interval = 30
        model_refresh_minutes = 0
        check_updates_startup = False
        install_updates_automatically = False
        update_agents_automatically = True

    app.MainFrame._apply_preferences(frame, _Dialog())

    assert app.SETTINGS.narration == app.NARRATION_KEEP_UP
    assert app.SETTINGS.live_rows is False
    assert app.SETTINGS.speak_live is False
    assert app.SETTINGS.show_thinking is True
    assert app.SETTINGS.sounds_enabled is False
    assert not any(app.SETTINGS.sound_cues.values())
    assert app.SETTINGS.text_view is True
    assert app.SETTINGS.ask_written_questions is False
    assert app.SETTINGS.notify_in_background is False
    assert app.SETTINGS.read_back_sent is False
    assert app.SETTINGS.send_with_ctrl_enter is True
    assert app.SETTINGS.chat_auto_titles is True
    assert app.SETTINGS.claude_chrome is False
    assert app.SETTINGS.codex_browser is False
    assert app.SETTINGS.prompt_suggestions is True
    assert app.SETTINGS.switch_on_credit is False
    assert app.SETTINGS.auto_continue_at_limit is False
    assert app.SETTINGS.spend_codex_resets is True
    assert app.SETTINGS.debug_focus is True
    assert app.SETTINGS.progress_cue == app.CUE_OFF
    assert app.SETTINGS.progress_cue_seconds == 30
    assert app.SETTINGS.model_refresh_minutes == 0

    # The catalog timer followed the new interval, rather than waiting for the
    # next start to notice that it was switched off.
    assert frame.timers_synced == 1

    # Every menu item followed its setting.
    assert app.SETTINGS.tool_detail == "clean"
    assert frame._detail_items["clean"].IsChecked()
    assert not frame._rows_item.IsChecked()
    assert not frame._speak_item.IsChecked()
    assert frame._thinking_item.IsChecked()
    assert not frame._sounds_item.IsChecked()
    assert frame._text_view_item.IsChecked()
    assert frame._cue_off_item.IsChecked()
    assert not frame._cue_loop_item.IsChecked()
    assert frame._automatic_updates_item.IsChecked() is False

    # The update-choice is persisted to config, not settings -- the settings
    # save happens first, the update flag is the second write.
    assert saved and saved[-1].get("check_for_updates_at_startup") is False
    assert frame.announced == ["Preferences applied"]


def test_the_appearance_setting_round_trips_through_settings(monkeypatch):
    """Missing or unknown values read as "system"; a saved value reads back."""
    saved: list[dict] = []
    monkeypatch.setattr(app, "_save_config", lambda cfg: saved.append(dict(cfg)))

    monkeypatch.setattr(app, "_load_config", dict)
    assert app._Settings().appearance == app.APPEARANCE_SYSTEM

    monkeypatch.setattr(app, "_load_config", lambda: {"appearance": "garbage"})
    assert app._Settings().appearance == app.APPEARANCE_SYSTEM

    monkeypatch.setattr(app, "_load_config", lambda: {"appearance": "dark"})
    settings = app._Settings()
    assert settings.appearance == app.APPEARANCE_DARK

    settings.appearance = app.APPEARANCE_LIGHT
    settings.save()
    assert saved[-1]["appearance"] == "light"
    monkeypatch.setattr(app, "_load_config", lambda: saved[-1])
    assert app._Settings().appearance == app.APPEARANCE_LIGHT


def test_appearance_for_maps_the_config_value_to_the_wx_enum():
    """The enum is read off the running wx, where it exists.

    wxPython gained wx.App.Appearance late; a build without it cannot apply
    an appearance at all, and main() already notes that and carries on. The
    mapping is only exercised where the enum exists rather than pretending
    every build has it.
    """
    if not hasattr(wx.App, "Appearance"):
        pytest.skip("this wxPython has no appearance API")
    assert wx.App.Appearance.System is not None
    assert app._appearance_for("system") == wx.App.Appearance.System
    assert app._appearance_for("light") == wx.App.Appearance.Light
    assert app._appearance_for("dark") == wx.App.Appearance.Dark
    assert app._appearance_for("garbage") == wx.App.Appearance.System


def test_the_dialog_offers_the_three_appearances(wx_app):
    dialog = app.PreferencesDialog(None)

    try:
        box = dialog._appearance_box
        assert box.GetLabel() == "Appearance"
        choices = [box.GetString(i) for i in range(box.GetCount())]
        assert choices == ["Follow system", "Light", "Dark"]
        for index, expected in enumerate(("system", "light", "dark")):
            box.SetSelection(index)
            assert dialog.appearance == expected
    finally:
        dialog.Destroy()


def test_changing_the_appearance_says_it_takes_effect_next_launch(wx_app, monkeypatch):
    """SetAppearance only works before the first window, so the new choice
    waits for the next start and the person is told so, once."""
    spoken: list[str] = []
    monkeypatch.setattr(app, "announce", lambda text, urgent=False: spoken.append(text))
    monkeypatch.setattr(app, "_load_config", dict)
    monkeypatch.setattr(app, "_save_config", lambda cfg: True)
    app.SETTINGS.appearance = app.APPEARANCE_SYSTEM
    frame = _FrameStub()

    class _Dialog:
        def narration_selection(self):
            return app.SETTINGS.narration

        tool_detail = app.SETTINGS.tool_detail
        live_rows = app.SETTINGS.live_rows
        speak_live = app.SETTINGS.speak_live
        show_thinking = app.SETTINGS.show_thinking
        ask_written_questions = app.SETTINGS.ask_written_questions
        notify_in_background = app.SETTINGS.notify_in_background
        read_back_sent = app.SETTINGS.read_back_sent
        remember_model = app.SETTINGS.remember_model
        codex_read_only = app.SETTINGS.codex_read_only
        send_with_ctrl_enter = app.SETTINGS.send_with_ctrl_enter
        chat_auto_titles = app.SETTINGS.chat_auto_titles
        claude_chrome = app.SETTINGS.claude_chrome
        codex_browser = app.SETTINGS.codex_browser
        prompt_suggestions = app.SETTINGS.prompt_suggestions
        switch_on_credit = app.SETTINGS.switch_on_credit
        auto_continue_at_limit = app.SETTINGS.auto_continue_at_limit
        spend_codex_resets = app.SETTINGS.spend_codex_resets
        debug_focus = app.SETTINGS.debug_focus
        sounds_enabled = app.SETTINGS.sounds_enabled
        sound_cues = dict(app.SETTINGS.sound_cues)
        text_view = app.SETTINGS.text_view
        appearance = app.APPEARANCE_DARK
        progress_cue = app.SETTINGS.progress_cue
        progress_interval = app.SETTINGS.progress_cue_seconds
        model_refresh_minutes = app.SETTINGS.model_refresh_minutes
        check_updates_startup = True
        install_updates_automatically = True
        update_agents_automatically = True

    app.MainFrame._apply_preferences(frame, _Dialog())

    assert app.SETTINGS.appearance == app.APPEARANCE_DARK
    assert spoken.count(app.APPEARANCE_RESTART_NOTE) == 1
    assert app.APPEARANCE_RESTART_NOTE == "Appearance will change the next time BlindPilot starts."
    assert frame.announced == ["Preferences applied"]

    # Applying again with the same choice has nothing new to say.
    app.MainFrame._apply_preferences(frame, _Dialog())
    assert spoken.count(app.APPEARANCE_RESTART_NOTE) == 1


def test_every_setting_is_on_a_tab_that_fits_the_screen(wx_app):
    dialog = app.PreferencesDialog(None)
    try:
        titles = [dialog.book.GetPageText(i) for i in range(dialog.book.GetPageCount())]
        assert titles == ["Reading", "Agents", "Sounds", "General"]
        assert dialog.GetSize().GetHeight() <= dialog.FromDIP(720)
        key = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
        key.SetKeyCode(ord("4"))
        key.SetControlDown(True)
        dialog._on_key(key)
        assert dialog._auto_install.GetParent() is dialog.book.GetCurrentPage()
    finally:
        dialog.Destroy()
