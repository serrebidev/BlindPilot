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


def test_category_choices_combine_and_reset_keeps_hidden_out(frame):
    categories = {
        "Backend": ["Claude", "Codex"],
        "Group": ["One", "Two"],
        "Visibility": ["Current", "Hidden"],
    }
    record = {"Backend": ["Claude"], "Group": ["One", "Two"], "Visibility": ["Current"]}
    dlg = app.SessionFilterDialog(frame, categories, {"Group": ["Two"]}, [record])
    try:
        assert "1 of 1" in dlg.count.GetValue()
        dlg.boxes["Backend"].Check(0, False)
        dlg._count()
        assert "0 of 1" in dlg.count.GetValue()
        dlg._reset(None)
        assert dlg.excluded() == {"Visibility": ["Hidden"]}
        assert app._matches_categories({"Backend": ["New"]}, dlg.excluded())
    finally:
        dlg.Destroy()


def test_express_keeps_selected_tab_and_copies_original_code(frame, monkeypatch):
    first, second = panel(title="Zulu"), panel(title="Alpha", reply="**done**\n```\nprint(1)\n```")
    second._new_reply = True
    rows = app.express_rows([first, second])
    monkeypatch.setattr(app, "_load_config", dict)
    copied = []
    monkeypatch.setattr(app, "_copy_to_clipboard", lambda text: copied.append(text) or True)
    monkeypatch.setattr(app, "announce", lambda *args: None)
    dlg = app.ExpressDialog(frame, rows, frame)
    try:
        dlg.order = "By title"
        dlg._fill(rows, second)
        assert dlg._selected_row().panel is second
        assert "new reply" in dlg.list.GetString(0)
        monkeypatch.setattr(dlg, "FindFocus", lambda: dlg.list)
        key = SimpleNamespace(GetKeyCode=lambda: ord("C"), CmdDown=lambda: True)
        dlg._on_key(key)
        assert copied == [second._turns[0].response]
        dlg.excluded = {"New reply": ["With a new reply"]}
        dlg._fill(rows, second)
        assert dlg._selected_row().panel is first
    finally:
        dlg.Destroy()


def test_delete_closes_the_tab_and_stays_on_the_next(frame, monkeypatch):
    panels = [panel(title="One"), panel(title="Two", running=True), panel(title="Three")]
    panels[0]._session_id = "s1"
    monkeypatch.setattr(app, "_load_config", dict)
    said: list[str] = []
    monkeypatch.setattr(app, "announce", said.append)
    answers = [app.wx.NO]
    monkeypatch.setattr(app.wx, "MessageBox", lambda *_args: answers[0])
    closed = []

    def close(gone):
        if len(panels) == 1:
            return "The last session stays open."
        panels.remove(gone)
        closed.append(gone.tab_title)
        return ""

    host = SimpleNamespace(
        _express_current_rows=lambda: app.express_rows(panels), _close_session_panel=close
    )
    dlg = app.ExpressDialog(frame, app.express_rows(panels), host)
    monkeypatch.setattr(dlg, "FindFocus", lambda: dlg.list)
    delete = SimpleNamespace(
        GetKeyCode=lambda: app.wx.WXK_DELETE,
        CmdDown=lambda: False,
        ControlDown=lambda: False,
        HasAnyModifiers=lambda: False,
    )
    try:
        dlg._on_key(delete)
        assert said[-1] == "Closed One. It is still in Recent Conversations."
        assert dlg._selected_row().title == "Two"
        dlg._on_key(delete)  # working, and the answer is No
        assert closed == ["One"]
        answers[0] = app.wx.YES
        dlg._on_key(delete)
        assert closed == ["One", "Two"]
        dlg._on_key(delete)
        assert said[-1] == "The last session stays open."
    finally:
        dlg.Destroy()
