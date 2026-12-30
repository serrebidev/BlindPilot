"""Choosing what each line of Recent Conversations and Express says."""

from __future__ import annotations

import pytest

import line_parts as lp

VALUES = {"title": "Fix it", "agent": "Codex", "state": "idle", "new": "", "reply": "Done."}


def test_the_usual_line_is_the_one_it_always_was():
    assert lp.line(None, lp.EXPRESS, VALUES) == "Fix it, Codex, idle: Done."
    history = {"title": "Fix it", "age": "2 days ago", "folder": "", "agent": "Codex"}
    assert lp.line(None, lp.HISTORY, history) == "Fix it — 2 days ago — Codex"


def test_order_and_left_out_parts_are_followed():
    saved = {lp.EXPRESS: [["state", True], ["title", True], ["reply", True], ["agent", False]]}
    assert lp.line(saved, lp.EXPRESS, VALUES) == "idle, Fix it: Done."
    assert lp.line(saved, lp.EXPRESS, {**VALUES, "new": "new reply"}) == (
        "idle, Fix it, Done., new reply"
    )


@pytest.mark.parametrize(
    "saved", [None, [], {"express": 4}, {"express": [["title"], ["odd", True], 7, [[], 1]]}]
)
def test_a_settings_file_edited_by_hand_still_reads_everything(saved):
    assert lp.order(saved, lp.EXPRESS) == [(part, True) for part, _n in lp.PARTS[lp.EXPRESS]]


def test_a_line_is_never_empty():
    only_new = {lp.EXPRESS: [[part, part == "new"] for part, _name in lp.PARTS[lp.EXPRESS]]}
    assert lp.line(only_new, lp.EXPRESS, VALUES) == "Fix it"


def test_the_window_moves_toggles_and_resets(wx_app):
    said = []
    dialog = lp.LinePartsDialog(None, None, lp.EXPRESS, said.append)
    try:
        dialog.move(-1)
        assert said[-1] == "Already first"
        dialog.list.SetSelection(2)
        dialog.move(-1)
        dialog.move(-1)
        assert dialog.rows[0] == ("state", True) and said[-1] == "Status, read, 1 / 6"
        for index in range(1, 6):
            dialog.list.SetSelection(index)
            dialog.toggle()
        dialog.list.SetSelection(0)
        dialog.toggle()
        assert dialog.rows[0] == ("state", True) and said[-1] == "A line has to say something."
        dialog.reset()
        assert dialog.rows == lp.order(None, lp.EXPRESS)
    finally:
        dialog.Destroy()
