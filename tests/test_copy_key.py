"""C in the responses list copies the whole response; Shift+C copies the row.

Brandon (2026-12-23): plain C copied only the paragraph under the cursor,
which is useless when what is wanted is the message. The whole-response copy
that used to sit on Shift+C is now the plain key; the single row moved to
Shift+C so nothing is lost.
"""

import blindpilot_app as app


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
