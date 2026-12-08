"""Express rows: state, newest line, and the summary line."""

from __future__ import annotations

from types import SimpleNamespace

import blindpilot_app as app


def panel(*, title="Proj", cwd="/work/proj", backend="claude", running=False, waiting="", reply=""):
    stub = SimpleNamespace(
        tab_title=title,
        cwd=cwd,
        _question_in_the_answer=waiting,
        _question_dialog=None,
        _turns=[SimpleNamespace(response=reply)] if reply else [],
    )
    stub.selected_backend = lambda: backend
    stub._run_in_progress = lambda: running
    return stub


def test_express_state_needs_you_working_idle():
    assert app.express_state(panel(waiting="Which file?")) == "needs you"
    assert app.express_state(panel(running=True)) == "working"
    assert app.express_state(panel()) == "idle"
    asking = panel()
    asking._question_dialog = object()
    assert app.express_state(asking) == "needs you"


def test_express_newest_is_the_first_spoken_sentence():
    p = panel(reply="## What changed\n\nThe **upload** test failed. More followed.")
    assert app.express_newest(p) == "What changed."
    assert app.express_newest(panel()) == "No reply yet."


def test_express_rows_and_summary():
    rows = app.express_rows(
        [
            panel(title="One", waiting="?", reply="**Done** it."),
            panel(title="Two", waiting="?", backend="codex"),
            panel(title="Three", running=True, backend="codex", reply="Working on it."),
        ]
    )
    assert [row.state for row in rows] == ["needs you", "needs you", "working"]
    assert rows[0].label.startswith("One, Claude Code, needs you: Done it.")
    assert rows[1].backend == "Codex"
    assert app.express_summary(rows) == "2 need you, 1 working."


def test_express_summary_wording():
    one = [app.ExpressRow(object(), "T", "B", "needs you", "x")]
    assert app.express_summary(one) == "1 needs you."
    assert app.express_summary([]) == "No tab needs you. None working."


def test_express_latest_reply_is_spoken_clean():
    p = panel(reply="## Result\n\n```python\nx = 1\n```\n\n- First\n- Second")
    assert app.express_latest_reply(p) == ("Result. Code block, Python, 1 line. First. Second.")
    assert app.express_latest_reply(panel()) == ""


def test_express_buttons_have_their_own_alt_letters(wx_app):
    """Read latest reply, Reply and Refresh were all Alt+R."""
    import wx

    from tests.test_menu_mnemonics import _mnemonic

    frame = wx.Frame(None)
    dlg = app.ExpressDialog(frame, app.express_rows([panel()]), frame)
    try:
        letters = [
            _mnemonic(child.GetLabel())
            for child in dlg.GetChildren()
            if isinstance(child, (wx.Button, wx.StaticText)) and _mnemonic(child.GetLabel())
        ]
        assert len(letters) == len(set(letters)), letters
    finally:
        dlg.Destroy()
        frame.Destroy()
