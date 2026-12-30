"""Where things live in the menu bar.

File had grown to fourteen items across six separator groups — fourteen arrow
presses to hear what was in it, mixing "open a session", "stop the running
task" and "quit". Splitting it means the menu bar itself tells you where to
look: File for sessions and the application, Conversation for this
conversation and the next message, Model for what answers you.

The other half of this is that the menu bar should be the *complete* list of
what the app can do. Sighted applications deliberately offer the same command
as a button, a menu item and a shortcut; the menu is where a command is found
and where its shortcut is learnt. Attach, Slash and Jump to Latest Response
each had a control or a chord and no menu entry, so the chord could only be
discovered by being told.
"""

from __future__ import annotations

import pytest

import blindpilot_app as app

wx = pytest.importorskip("wx")


@pytest.fixture
def frame(wx_app):
    """A bare frame carrying the real append-and-bind helper the builders use."""
    window = wx.Frame(None)
    window._menu_item = lambda *args, **kwargs: app.MainFrame._menu_item(window, *args, **kwargs)
    window._agent_menu_items = []
    window._agent_item = lambda *args, **kwargs: app.MainFrame._agent_item(window, *args, **kwargs)
    # Each builder takes a reference to the handler as it appends the item, so
    # all of them have to exist by name. None of them is ever called: that
    # needs a click, and these tests only read labels.
    for name in (
        "_new_session",
        "_open_history",
        # Hermes' own conversation list is a File-menu entry like the others, so
        # its handler has to exist by name here too — the builder takes a
        # reference to it while appending, before anything is ever clicked.
        "_open_hermes_sessions",
        "_side_chat_active",
        "_set_projects_folder",
        "_create_desktop_shortcut",
        "_close_current_session",
        "_new_tab_command",
        "_close_tab_command",
        "_stop_active",
        "_attach_active",
        "_slash_active",
        "_saved_prompts_active",
        "_compact_active",
        "_new_conversation_active",
        "_find_active",
        "_task_list_active",
        "_queued_messages_active",
        "_stop_background_task_active",
        "_send_to_background_active",
        "_put_files_back_active",
        "_connected_tools_active",
        "_open_sessions_active",
        "_computer_use_browse_active",
        "_find_in_all_conversations",
        "_send_to_tab_active",
        "_pass_on_waiting_reply",
        "_jump_to_latest_response",
        "_export_active",
    ):
        setattr(window, name, lambda: None)
    try:
        yield window
    finally:
        window.Destroy()


class _Panel(app.SessionPanel):
    """A session panel that is one only as far as `isinstance` is concerned."""

    def __init__(self, cwd):
        self.cwd = cwd


def _items(menu) -> list:
    return [item for item in menu.GetMenuItems() if not item.IsSeparator()]


def _everything(menu) -> list:
    """Every item of a menu and of its submenus."""
    found = []
    for item in _items(menu):
        found.append(item)
        if item.GetSubMenu() is not None:
            found += _everything(item.GetSubMenu())
    return found


def _labels(menu) -> list[str]:
    return [item.GetItemLabelText() for item in _items(menu)]


FILE_ITEMS = [
    "New Session",
    "Recent Conversations",
    "Find in All Conversations",
    "Import, Export and Back Up",
    "Open Sessions",
    "Next Session",
    "Previous Session",
    "Close Session",
    "Quit",
]

CONVERSATION_ITEMS = [
    "Stop Task",
    "Compact Conversation",
    "Start New Conversation",
    "Prompt",
    "Find in Responses",
    "Jump to Latest Response",
    "Repeat Last Announcement",
    "Browse",
    "Branch and Rewind",
    "Send and Export",
]


@pytest.mark.parametrize("wanted", FILE_ITEMS)
def test_the_file_menu_holds_sessions_and_the_application(frame, wanted):
    labels = " | ".join(_labels(app.MainFrame._build_file_menu(frame)))
    assert wanted in labels, f"File has no {wanted!r}: {labels}"


@pytest.mark.parametrize("wanted", CONVERSATION_ITEMS)
def test_the_conversation_menu_holds_this_conversation(frame, wanted):
    labels = " | ".join(_labels(app.MainFrame._build_conversation_menu(frame)))
    assert wanted in labels, f"Conversation has no {wanted!r}: {labels}"


def test_neither_menu_is_longer_than_it_can_be_listened_to(frame):
    """The point of the split. Ten was the ceiling chosen; fourteen was the
    problem."""
    for build in (app.MainFrame._build_file_menu, app.MainFrame._build_conversation_menu):
        labels = _labels(build(frame))
        assert len(labels) <= 10, f"{len(labels)} items: {labels}"


def test_nothing_is_offered_in_both_menus(frame):
    """Two homes for one command is worse than the wrong home for it."""
    in_file = set(_labels(app.MainFrame._build_file_menu(frame)))
    in_conversation = set(_labels(app.MainFrame._build_conversation_menu(frame)))

    assert not (in_file & in_conversation)


@pytest.mark.parametrize(
    ("item", "chord"),
    [
        ("Attach Files", "Ctrl+Shift+A"),
        ("Slash Command", "Ctrl+/"),
        ("Saved Prompts", "Ctrl+Shift+P"),
        ("Jump to Latest Response", "Ctrl+R"),
        ("Repeat Last Announcement", "Ctrl+Shift+R"),
        ("Export Conversation", "Ctrl+E"),
    ],
)
def test_a_shortcut_only_command_says_its_chord_in_the_accelerator_column(frame, item, chord):
    """The menu item is where anybody learns the shortcut exists.

    The chord follows a tab, the same as New Session's Ctrl+T, so every
    shortcut in a menu is shown one way and wxWidgets registers the key from
    the label itself. On macOS the tabular Ctrl is shown and bound as Command
    by wxWidgets, so the label is written with Ctrl everywhere.
    """
    # The menu owns its items. It has to outlive every call made on them.
    menu = app.MainFrame._build_conversation_menu(frame)
    match = next(entry for entry in _everything(menu) if item in entry.GetItemLabelText())

    assert match.GetItemLabel().endswith(f"\t{chord}")
    assert "(" not in match.GetItemLabelText()
    assert match.GetAccel() is not None
    del match, menu


def test_next_and_previous_session_carry_their_chords_the_same_way(frame):
    """Ctrl+Tab used to be spelled out in words inside the label because the
    frame's accelerator table owned it. The menu owns it now, on every
    platform, with the chord that platform can actually press."""
    menu = app.MainFrame._build_file_menu(frame)
    items = {entry.GetItemLabelText(): entry for entry in _items(menu)}
    next_chord, prev_chord = app._tab_chord_notes()

    # The regression this guards: the chord used to be spelled out in words
    # inside the label. The item stays clean on every platform.
    for name in ("Next Session", "Previous Session"):
        assert items[name].GetItemLabelText() == name, name

    # The chord itself is discoverable in the menu where the toolkit can
    # carry it: Windows shows the tabular form, and the Mac port renders its
    # Ctrl as Command. The GTK port parses the label, cannot bind a Tab chord
    # in a menu, and drops it -- there the frame's accelerator table is what
    # keeps the key working, so there is nothing to read.
    for name, chord in (("Next Session", next_chord), ("Previous Session", prev_chord)):
        item = items[name]
        if not (item.GetItemLabel().endswith(f"\t{chord}") or item.GetAccel() is not None):
            pytest.skip(f"{name}: this toolkit cannot carry {chord} in a menu label")
    del items, menu


def test_opening_a_side_chat_uses_the_folder_of_the_visible_tab():
    """A side chat is a second conversation in the same folder, so which
    folder depends on which tab is in front."""
    page = _Panel("/work/project")
    stub = type("FrameStub", (), {})()
    stub.notebook = type("NotebookStub", (), {"GetCurrentPage": lambda _s: page})()
    opened: list[tuple] = []
    stub._open_side_chat = lambda cwd, message: opened.append((cwd, message))

    app.MainFrame._side_chat_active(stub)

    assert opened == [("/work/project", "")]


def test_opening_a_side_chat_with_no_session_open_does_nothing():
    stub = type("FrameStub", (), {})()
    stub.notebook = type("NotebookStub", (), {"GetCurrentPage": lambda _s: None})()
    stub._open_side_chat = lambda *_a: pytest.fail("opened a side chat with no tab to copy")

    app.MainFrame._side_chat_active(stub)


# ----- every command BlindPilot owns can be found without being told -----
#
# The menu bar is meant to be the complete inventory, and a slash command that
# nothing in it names can only be discovered by somebody telling you the word.
# `/status` was exactly that: BlindPilot's own command, offered for every
# backend because none of them answers it themselves, reachable only by typing
# it into the prompt.
#
# The mapping is written out rather than guessed at, so adding a command
# without deciding where it lives fails here instead of shipping invisibly.

COMMAND_MENU_ENTRY = {
    "/btw": "Side Chat",
    "/clear": "Start New Conversation",
    "/compact": "Compact Conversation",
    "/exit": "Close Session",
    "/mention": "Mention a File",
    "/model": "Model and Effort",
    "/prompts": "Saved Prompts",
    "/resume": "Recent Conversations",
    "/status": "Session Status",
}

# Commands that are deliberately not menu items, and why. A second way to say
# the same thing is not a second command.
NOT_A_MENU_ITEM = {
    "/models": "opens the same dialog as /model, which refreshes in the background anyway",
    "/model [model-id]": "an argument form of /model, not a separate command",
}


def _command_names():
    """The command word, without the argument placeholder."""
    return [command.split(" ")[0] for command, _help in app._BLINDPILOT_SLASH_COMMANDS]


def _model_menu(frame):
    """The Model menu, with its two submenus stubbed out.

    Those read live backend and permission state; what is being checked here
    is the flat items, which is where a command becomes findable.
    """
    frame._build_backend_menu = lambda: wx.Menu()
    frame._build_permission_mode_menu = lambda: wx.Menu()
    frame._build_museai_menu = lambda: wx.Menu()
    for name in (
        "_model_active",
        "_connect_active",
        "_manage_backends",
        "_status_active",
        "_turn_status_active",
        "_changed_files_active",
        "_claude_files_active",
        "_settings_files_active",
    ):
        setattr(frame, name, lambda: None)
    return app.MainFrame._build_model_menu(frame)


def _every_label(frame):
    def labels(menu):
        yield from _labels(menu)
        for item in _items(menu):
            submenu = item.GetSubMenu()
            if submenu is not None:
                yield from labels(submenu)

    return " | ".join(
        label
        for menu in (
            app.MainFrame._build_file_menu(frame),
            app.MainFrame._build_conversation_menu(frame),
            _model_menu(frame),
        )
        for label in labels(menu)
    )


def test_every_blindpilot_command_is_either_in_a_menu_or_deliberately_not(frame):
    """The guard: a new command cannot be added without deciding this."""
    decided = set(COMMAND_MENU_ENTRY) | set(NOT_A_MENU_ITEM)
    for command, _help in app._BLINDPILOT_SLASH_COMMANDS:
        name = command if command in decided else command.split(" ")[0]
        assert name in decided, (
            f"{command} is BlindPilot's own command and nothing says where it lives. "
            "Give it a menu entry, or record here why it has none."
        )


@pytest.mark.parametrize("command", sorted(COMMAND_MENU_ENTRY))
def test_the_menu_entry_for_each_command_is_really_there(frame, command):
    wanted = COMMAND_MENU_ENTRY[command]
    labels = _every_label(frame)

    assert wanted in labels, f"{command} is supposed to be {wanted!r} in a menu: {labels}"


def test_the_model_menu_says_what_this_tab_is_set_to(frame):
    """`/status` reports the backend, model and account, which is what this
    menu is about."""
    labels = _labels(_model_menu(frame))

    assert any("Session Status" in label for label in labels), labels


def test_the_model_menu_still_holds_what_it_held(frame):
    labels = " | ".join(_labels(_model_menu(frame)))

    for wanted in (
        "Model and Effort",
        "Backend Settings",
        "Manage Backends",
        "Connect a Provider",
    ):
        assert wanted in labels, f"{wanted} went missing: {labels}"


def test_the_model_menu_is_not_longer_than_it_can_be_listened_to(frame):
    assert len(_labels(_model_menu(frame))) <= 10
