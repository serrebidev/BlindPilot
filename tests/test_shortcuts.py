"""Keys the person chose: kept by command, shown in the menus, never doubled."""

from __future__ import annotations

import pytest

wx = pytest.importorskip("wx")

import localization  # noqa: E402
import shortcuts  # noqa: E402
from localization import menu_label  # noqa: E402


@pytest.fixture(autouse=True)
def usual_keys():
    yield
    localization.chosen_keys = {}


@pytest.fixture
def bar(wx_app):
    menu, sub = wx.Menu(), wx.Menu()
    menu.Append(wx.ID_ANY, menu_label("&Find It…\tCtrl+F"))
    menu.Append(wx.ID_ANY, menu_label("&Export It"))
    sub.Append(wx.ID_ANY, menu_label("&Links Here…\tCtrl+Shift+L"))
    sub.Append(wx.ID_ANY, menu_label("Of&f"))
    menu.AppendSubMenu(sub, "&Browse")
    menu.Append(wx.ID_ANY, menu_label("Of&f"))
    bar = wx.MenuBar()
    bar.Append(menu, "&Conversation")
    yield bar
    bar.Destroy()


def _labels(bar):
    return [item.GetItemLabel() for item, _path in shortcuts._items(bar.GetMenu(0), "")]


def test_commands_are_found_once_with_their_menu(bar):
    rows = shortcuts.commands(bar, [("Express", "Ctrl+0"), ("Find It…", "Ctrl+F")])
    assert [(r.name, r.default) for r in rows] == [
        ("Find It…", "Ctrl+F"),
        ("Export It", ""),
        ("Links Here…", "Ctrl+Shift+L"),
        ("Express", "Ctrl+0"),
    ]
    assert rows[2].menu == "Conversation, Browse"


def test_a_key_moves_to_its_new_command_and_back(bar):
    rows = shortcuts.commands(bar)
    chosen = shortcuts.assign({}, rows, "Export It", "Ctrl+F")
    assert chosen == {"Export It": "Ctrl+F", "Find It…": ""}
    shortcuts.set_chosen(chosen)
    shortcuts.relabel(bar)
    assert _labels(bar)[:2] == ["&Find It…", "&Export It\tCtrl+F"]
    # The usual key is still known, so it can be given back.
    assert shortcuts.commands(bar)[0].default == "Ctrl+F"
    shortcuts.set_chosen({})
    shortcuts.relabel(bar)
    assert _labels(bar)[:2] == ["&Find It…\tCtrl+F", "&Export It"]


@pytest.mark.parametrize(
    ("key", "allowed"),
    [
        ("Ctrl+Shift+Q", True),
        ("F9", True),
        ("Ctrl+/", True),
        ("Ctrl+C", False),
        ("Ctrl+Shift+V", False),
        ("Ctrl+Shift+A", True),
        ("Ctrl+A", False),
        ("Ctrl+3", False),
        ("Alt+F4", False),
        ("Alt+Q", False),
        ("Shift+Q", False),
        ("Ctrl+Enter", False),
        ("F6", False),
    ],
)
def test_what_can_be_a_shortcut(wx_app, key, allowed):
    assert bool(shortcuts.refusal(shortcuts.parse(key))) is not allowed


def test_a_settings_file_edited_by_hand_cannot_take_a_key_away(wx_app):
    assert shortcuts.valid(["Ctrl+Q"]) == {}
    saved = {"A": "Ctrl+Shift+Q", "B": "Ctrl+C", "C": "", "D": 4, "E": "nonsense"}
    assert shortcuts.valid(saved) == {"A": "Ctrl+Shift+Q", "C": ""}


def test_new_chat_and_new_session_share_a_key():
    shortcuts.set_chosen({"New Session…": "F9"})
    assert menu_label("&New Chat\tCtrl+T") == "&New Chat\tF9"


def test_a_key_is_named_as_the_system_names_it(monkeypatch):
    monkeypatch.setattr(shortcuts.sys, "platform", "linux")
    assert shortcuts.spoken("Ctrl+Alt+F") == "Ctrl+Alt+F"
    monkeypatch.setattr(shortcuts.sys, "platform", "darwin")
    assert shortcuts.spoken("Ctrl+Alt+F") == "Command+Option+F"
    assert shortcuts.spoken("RawCtrl+F") == "Control+F"


def test_the_window_filters_changes_and_removes(bar, monkeypatch):
    kept, said = [], []
    dialog = shortcuts.ShortcutsDialog(
        None, shortcuts.commands(bar), {}, lambda c: kept.append(c) or True, said.append
    )
    try:
        assert dialog.list.GetString(0) == f"Find It, {shortcuts.spoken('Ctrl+F')}, Conversation"
        dialog.filter.SetValue("links")
        assert dialog.list.GetStrings() == [
            f"Links Here, {shortcuts.spoken('Ctrl+Shift+L')}, Conversation, Browse"
        ]
        dialog.set_key("F9")
        assert "F9, changed" in dialog.list.GetString(0)
        dialog.set_key("")
        assert kept[-1] == {"Links Here…": ""} and said[-1] == "Links Here, no key."
        dialog._reset()
        assert kept[-1] == {}
        dialog.filter.SetValue("nothing like this")
        assert dialog.list.GetString(0) == "No commands match" and not dialog.change.IsEnabled()
        dialog.set_key("F9")
        assert kept[-1] == {}
    finally:
        dialog.Destroy()


def test_pressing_keys_says_who_has_them(bar):
    said = []
    rows = shortcuts.commands(bar)
    dialog = shortcuts.KeyDialog(None, rows[1], rows, {}, said.append)
    try:
        dialog.press(shortcuts.parse("Ctrl+F"))
        assert dialog.key == "Ctrl+F" and "Find It" in said[-1] and dialog.ok.IsEnabled()
        dialog.press(shortcuts.parse("Ctrl+C"))
        assert dialog.key == "" and not dialog.ok.IsEnabled()
    finally:
        dialog.Destroy()


@pytest.mark.skipif("gtk3" not in wx.PlatformInfo, reason="only GTK misses these keys")
def test_ctrl_shift_digit_runs_its_menu_command_once_on_linux(wx_app):
    frame = wx.Frame(None)
    try:
        menu, sub = wx.Menu(), wx.Menu()
        usage = sub.Append(wx.ID_ANY, "&Usage\tCtrl+Shift+4")
        menu.AppendSubMenu(sub, "&More")
        check = menu.AppendCheckItem(wx.ID_ANY, "&Check\tCtrl+Shift+5")
        menu.Append(wx.ID_ANY, "&Letter\tCtrl+Shift+Y")
        menu_bar = wx.MenuBar()
        menu_bar.Append(menu, "&Utilities")
        frame.SetMenuBar(menu_bar)
        ran = []
        frame.Bind(wx.EVT_MENU, lambda event: ran.append(event.GetId()))

        def press(key, shift=True):
            event = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
            event.SetKeyCode(ord(key))
            event.SetControlDown(True)
            event.SetShiftDown(shift)
            return shortcuts.press_shifted_digit(frame, event)

        assert press("4") and ran == [usage.GetId()]
        assert press("5") and check.IsChecked() and ran[1:] == [check.GetId()]
        # What the menus or the key table already run is left to them.
        assert not press("Y") and not press("4", shift=False) and not press("6")
        usage.Enable(False)
        assert not press("4") and len(ran) == 2
    finally:
        frame.Destroy()
