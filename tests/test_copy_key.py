"""C in the responses list copies the answer; Shift+C copies the row.

Brandon (2026-12-23): plain C copied only the paragraph under the cursor,
which is useless when what is wanted is the message. The whole-response copy
that used to sit on Shift+C is now the plain key; the single row moved to
Shift+C so nothing is lost. The same day: C leaves out his own message.
"""

import pytest

import blindpilot_app as app
from markdown_rows import Row


class _KeyEvent:
    def __init__(self, shift=False):
        self._shift = shift
        self.skipped = False

    def GetKeyCode(self):
        return ord("C")

    def GetModifiers(self):
        return app.wx.MOD_SHIFT if self._shift else 0

    def ShiftDown(self):
        return self._shift

    @staticmethod
    def CmdDown():
        return False

    @staticmethod
    def ControlDown():
        return False

    @staticmethod
    def AltDown():
        return False

    def Skip(self):
        self.skipped = True


def _panel():
    panel = type("PanelStub", (), {})()
    panel._rows = []
    panel._displayed = [object()]
    panel._selected_row = lambda: 0
    panel.copied = []
    panel._copy_response = lambda sel: panel.copied.append(("response", sel))
    panel._copy_row = lambda sel: panel.copied.append(("row", sel))
    return panel


def test_plain_c_copies_the_whole_response():
    panel = _panel()
    event = _KeyEvent()

    app.SessionPanel._on_list_key(panel, event)

    assert panel.copied == [("response", 0)]
    assert event.skipped is False


def test_shift_c_copies_just_the_row():
    panel = _panel()
    event = _KeyEvent(shift=True)

    app.SessionPanel._on_list_key(panel, event)

    assert panel.copied == [("row", 0)]
    assert event.skipped is False


def _r(kind, payload, number=1):
    return Row(kind=kind, label=payload, payload=payload, response_number=number)


@pytest.mark.parametrize(
    "rows, copied, spoken",
    [
        (
            [
                _r("you", "do it"),
                _r("header", "One. Two."),
                _r("thinking", "hmm"),
                _r("prose", "One."),
                _r("tool", "Reading a.py"),
                _r("result", "x = 1"),
                _r("prose", "Two."),
                _r("you", "next", 2),
            ],
            ["One.\n\nTwo."],
            "Copied response 1",
        ),
        # No answer: the failure is what came back.
        ([_r("you", "do it"), _r("header", ""), _r("error", "Lost")], None, "Copied response 1"),
        ([_r("you", "do it")], [], "Error: No response to copy yet"),
    ],
)
def test_the_copied_response_leaves_out_the_persons_own_message(monkeypatch, rows, copied, spoken):
    taken, said = [], []
    monkeypatch.setattr(app, "_copy_to_clipboard", lambda text: taken.append(text) or True)
    panel = type("PanelStub", (), {})()
    panel._rows = panel._displayed = rows
    panel._announce = said.append

    app.SessionPanel._copy_response(panel, 0)

    assert said == [spoken]
    if copied is None:
        assert "Lost" in taken[0] and "do it" not in taken[0]
    else:
        assert taken == copied
