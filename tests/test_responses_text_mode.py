"""The read-only text field: one row per line, found by character offset.

Lines wrap now, so the control's own line numbers count wrapped lines and no
longer match rows. Each row's start offset does.
"""

from __future__ import annotations

import blindpilot_app as app
from doubles import KeyEvent, panel_stub


def test_a_caret_anywhere_in_a_row_names_that_row():
    starts = [0, 6, 14]  # "hello\nworld!!\nlast"
    assert app._row_at(starts, 0) == 0
    assert app._row_at(starts, 3) == 0
    assert app._row_at(starts, 5) == 0
    assert app._row_at(starts, 6) == 1
    assert app._row_at(starts, 13) == 1
    assert app._row_at(starts, 14) == 2
    assert app._row_at(starts, 99) == 2


def test_no_rows_means_no_row():
    assert app._row_at([], 0) == -1


class _Text:
    def __init__(self):
        self.value = ""
        self.caret = 0

    def ChangeValue(self, text):
        self.value = text

    def AppendText(self, text):
        self.value += text

    def GetLastPosition(self):
        return len(self.value)

    def GetNumberOfLines(self):
        return self.value.count("\n") + 1 if self.value else 1

    def GetInsertionPoint(self):
        return self.caret

    def SetInsertionPoint(self, pos):
        self.caret = pos


def _panel(rows):
    from markdown_rows import Row

    return panel_stub(
        responses_text=_Text(),
        responses=None,
        _rows=[Row(kind="prose", label=r, payload=r, response_number=1) for r in rows],
    )


def test_offsets_follow_the_rows_through_a_rebuild_and_an_append(monkeypatch):
    monkeypatch.setattr(app.SETTINGS, "text_view", True)
    panel = _panel(["hello", "world!!"])
    # This first call appends. panel._displayed starts empty, so previous is
    # [] and labels[:0] == [] is vacuously true, so trustworthy is always
    # satisfied for a call made from an empty control.
    app.SessionPanel._refresh_list(panel)
    assert panel._row_starts == [0, 6]

    Row = type(panel._rows[0])
    panel._rows[0] = Row(kind="prose", label="changed", payload="changed", response_number=1)
    panel._rows.append(Row(kind="prose", label="last", payload="last", response_number=1))
    # This second call rebuilds. The first row's label no longer matches what
    # was last displayed, so labels[:len(previous)] != previous even though
    # shown == len(previous) still holds, and the rebuild branch runs
    # _row_starts = _starts_of(lines) directly.
    app.SessionPanel._refresh_list(panel)
    assert panel._row_starts == [0, 8, 16]
    assert panel.responses_text.value == "changed\nworld!!\nlast"

    panel._rows.append(Row(kind="prose", label="more", payload="more", response_number=1))
    # This third call appends again. The three rows above are still an
    # unchanged prefix of the new rows, so trustworthy and the prefix check
    # both hold and only the new row is appended.
    app.SessionPanel._refresh_list(panel)
    assert panel._row_starts == [0, 8, 16, 21]
    assert panel.responses_text.value == "changed\nworld!!\nlast\nmore"


def test_a_folded_label_keeps_rebuilt_offsets_in_step_with_the_text(monkeypatch):
    monkeypatch.setattr(app.SETTINGS, "text_view", True)
    panel = _panel(["hello", "world!!"])
    # First call appends, same as above.
    app.SessionPanel._refresh_list(panel)

    Row = type(panel._rows[0])
    multiline_label = "line one\nline two"
    panel._rows[0] = Row(
        kind="prose", label=multiline_label, payload=multiline_label, response_number=1
    )
    # The first row's raw label now differs from what was last displayed, so
    # this call rebuilds, and the rebuild must fold the label with _one_line
    # before computing offsets, or _row_starts would drift from the text
    # actually written.
    app.SessionPanel._refresh_list(panel)
    folded = app._one_line(multiline_label)
    assert folded == "line one line two"
    expected_lines = [folded, "world!!"]
    assert panel._row_starts == app._starts_of(expected_lines)
    assert panel.responses_text.value == "\n".join(expected_lines)


def test_selecting_a_row_puts_the_caret_at_its_start(monkeypatch):
    monkeypatch.setattr(app.SETTINGS, "text_view", True)
    panel = _panel(["hello", "world!!", "last"])
    app.SessionPanel._refresh_list(panel)
    app.SessionPanel._select_row(panel, 2)
    assert panel.responses_text.caret == 14
    assert app.SessionPanel._selected_row(panel) == 2


def test_quick_navigation_moves_the_caret_to_message_and_list_boundaries(monkeypatch):
    monkeypatch.setattr(app.SETTINGS, "text_view", True)
    panel = _panel([])
    panel._rows = [
        app.Row("you", "You: hi", "hi", 1),
        app.Row("thinking", "Checking", "Checking", 1),
        app.Row("tool", "Test", "Test", 1),
        *app.parse_response("Answer\n\n- One\n- Two\n\nThen\n\n- Three", 1),
        app.Row("error", "Timeout", "Timeout", 1),
    ]
    panel._focus_row = panel._select_row
    panel._jump_to_row = app.SessionPanel._jump_to_row.__get__(panel)
    app.SessionPanel._refresh_list(panel)

    def press(key, expected, shift=False):
        event = KeyEvent(ord(key), shift=shift)
        app.SessionPanel._on_list_key(panel, event)
        assert not event.skipped
        assert panel._selected_row() == expected

    press("H", 1)
    press("2", 4)
    press("L", 5)
    press("I", 6)
    press("L", 8)
    press("L", 5, shift=True)
    press("4", 9)
    press("H", 9)
    assert panel.announced[-1] == "No next message"
    press("3", 0, shift=True)


def test_link_key_is_scoped_to_the_selected_response_and_leaves_shortcuts_alone():
    opened = []
    panel = panel_stub(
        _displayed=[app.Row("prose", "Docs", "Docs", 7)],
        _selected_row=lambda: 0,
        open_items=lambda kind, number: opened.append((kind, number)),
    )
    for modifier in ("cmd", "control", "alt"):
        event = KeyEvent(ord("K"), **{modifier: True})
        app.SessionPanel._on_list_key(panel, event)
        assert event.skipped
    app.SessionPanel._on_list_key(panel, KeyEvent(ord("K")))
    assert opened == [("links", 7)]


class _KeyEvent:
    """What _on_list_key needs from a wx.KeyEvent for the Down key, and nothing else."""

    skipped = False

    @staticmethod
    def GetKeyCode():
        return app.wx.WXK_DOWN

    @staticmethod
    def CmdDown():
        return False

    def Skip(self):
        self.skipped = True


class _CaretText:
    """A text control stub whose caret line and line count are set directly."""

    def __init__(self, line, total_lines):
        self._line = line
        self._total_lines = total_lines

    def GetInsertionPoint(self):
        return 0

    def PositionToXY(self, pos):
        return (True, 0, self._line)

    def GetNumberOfLines(self):
        return self._total_lines


def test_down_on_the_last_rows_first_visual_line_is_skipped_not_consumed(monkeypatch):
    """Rows wrap now, so Down should keep moving by visual line until the
    caret reaches the last row's own last visual line."""
    monkeypatch.setattr(app.SETTINGS, "text_view", True)
    panel = type("PanelStub", (), {})()
    panel._selected_row = lambda: 2
    panel._row_count = lambda: 3
    panel.responses_text = _CaretText(line=1, total_lines=4)

    event = _KeyEvent()
    app.SessionPanel._on_list_key(panel, event)

    assert event.skipped is True


def test_down_on_the_last_rows_last_visual_line_is_consumed(monkeypatch):
    """On the last visual line of the last row, Down stays in responses."""
    monkeypatch.setattr(app.SETTINGS, "text_view", True)
    panel = type("PanelStub", (), {})()
    panel._selected_row = lambda: 2
    panel._row_count = lambda: 3
    panel.responses_text = _CaretText(line=3, total_lines=4)

    event = _KeyEvent()
    app.SessionPanel._on_list_key(panel, event)

    assert event.skipped is False
