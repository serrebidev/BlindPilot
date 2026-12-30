"""Every window says the same thing the same way.

Close and Cancel carry no Alt letter: Escape does both everywhere, and the
letter was wanted by Choose, Copy and Conversations. A window whose changes are
dropped says Cancel, and a title repeats the menu item that opened it.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCES = [
    path
    for path in (*ROOT.glob("*.py"), *(ROOT / "accessible_ai" / "ui").glob("*.py"))
    if path.name != "localization_it.py"
]


def _labels():
    for path in SOURCES:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and ast.unparse(node.func) == "wx.Button":
                for part in ast.walk(node):
                    if isinstance(part, ast.Constant) and isinstance(part.value, str):
                        yield f"{path.name}:{node.lineno}", part.value


def test_close_and_cancel_are_labelled_one_way():
    assert [found for found in _labels() if found[1] in ("&Close", "&Cancel")] == []


def test_a_button_that_asks_more_ends_with_one_ellipsis_character():
    assert [found for found in _labels() if found[1].endswith("...")] == []


def test_the_window_for_sending_a_response_is_named_as_its_menu_item():
    source = (ROOT / "blindpilot_app.py").read_text(encoding="utf-8")
    assert '"Send Response to An&other Session…' in source
    assert 'tr("Send Response to Another Session")' in source
    assert "Send Response to Another Tab" not in source
