"""Multiline answer boxes and the parity dialogs, constructed without showing."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import blindpilot_app as app
from questions import Question, QuestionOption


class FakeKey:
    def __init__(self, code, *, shift=False, control=False, alt=False):
        self._code = code
        self._shift = shift
        self._control = control
        self._alt = alt

    def GetKeyCode(self):
        return self._code

    def ShiftDown(self):
        return self._shift

    def CmdDown(self):
        return self._control

    def ControlDown(self):
        return self._control

    def AltDown(self):
        return self._alt

    def Skip(self):
        pass


def test_question_answer_box_is_multiline_unless_secret(wx_app):
    wx = pytest.importorskip("wx")
    from question_dialog import QuestionDialog

    frame = wx.Frame(None)
    try:
        spoken = []
        plain = QuestionDialog(
            frame,
            "Claude Code",
            [
                Question(
                    question="Which file?", options=[QuestionOption(label="a")], allow_custom=True
                )
            ],
            announce=spoken.append,
        )
        try:
            # Picking "Other" is index 1; the box is shown either way in _texts.
            assert plain._texts[0].GetWindowStyleFlag() & wx.TE_MULTILINE
            plain._texts[0].SetValue("line one")
            plain._texts[0].SetInsertionPointEnd()
            plain._on_answer_key(FakeKey(wx.WXK_RETURN, shift=True), plain._texts[0])
            assert plain._texts[0].GetValue() == "line one\n"
        finally:
            plain.Destroy()

        secret = QuestionDialog(
            frame,
            "Codex",
            [Question(question="Password?", secret=True)],
            announce=spoken.append,
        )
        try:
            assert secret._texts[0].GetWindowStyleFlag() & wx.TE_PASSWORD
            assert not secret._texts[0].GetWindowStyleFlag() & wx.TE_MULTILINE
        finally:
            secret.Destroy()
    finally:
        frame.Destroy()


def test_permission_reason_box_is_multiline_and_shift_enter_writes_newline(wx_app):
    wx = pytest.importorskip("wx")
    frame = wx.Frame(None)
    try:
        dlg = app.PermissionDialog(frame, "claude", "Bash", {"command": "ls"}, False)
        try:
            assert dlg._reason.GetWindowStyleFlag() & wx.TE_MULTILINE
            dlg._reason.SetValue("not yet")
            dlg._reason.SetInsertionPointEnd()
            dlg._on_reason_key(FakeKey(wx.WXK_RETURN, shift=True))
            assert dlg._reason.GetValue() == "not yet\n"
            assert dlg.reason() == "not yet"
        finally:
            dlg.Destroy()

        plan = app.PermissionDialog(frame, "claude", "ExitPlanMode", {"plan": "Do it"}, False)
        try:
            assert plan._reason.GetWindowStyleFlag() & wx.TE_MULTILINE
        finally:
            plan.Destroy()
    finally:
        frame.Destroy()


def test_about_models_dialog_lists_rows_and_refreshes(wx_app):
    wx = pytest.importorskip("wx")
    frame = wx.Frame(None)
    try:
        options = app.ModelOptions(["opus"], ["high"], labels={"opus": "Opus 5.5"})
        used = []
        dlg = app.AboutModelsDialog(frame, "claude", "Claude Code", options, on_use=used.append)
        try:
            texts = [dlg.list.GetString(i) for i in range(dlg.list.GetCount())]
            assert any(text.startswith("opus: Opus 5.5") for text in texts)
            assert dlg._chosen_model() == "opus"
            dlg.set_options(app.ModelOptions(["sonnet"], ["high"], labels={"sonnet": "Sonnet 5.5"}))
            assert dlg._chosen_model() == "opus" or dlg.list.GetCount() >= 1
            assert "sonnet: Sonnet 5.5" in dlg.list.GetString(0) or any(
                "sonnet" in dlg.list.GetString(i) for i in range(dlg.list.GetCount())
            )
        finally:
            dlg.Destroy()
        assert used == []
    finally:
        frame.Destroy()


def test_express_dialog_lists_tabs_and_summary(wx_app):
    wx = pytest.importorskip("wx")
    frame = wx.Frame(None)
    try:
        stub = SimpleNamespace(
            tab_title="Proj",
            cwd="/work/proj",
            _question_in_the_answer="?",
            _question_dialog=None,
            _turns=[SimpleNamespace(response="All done.")],
        )
        stub.selected_backend = lambda: "claude"
        stub._run_in_progress = lambda: False
        rows = app.express_rows([stub])
        fake_frame = SimpleNamespace(_express_current_rows=lambda: rows)
        dlg = app.ExpressDialog(frame, rows, fake_frame)
        try:
            assert dlg.list.GetString(0) == "Proj, Claude Code, needs you: All done."
            assert dlg.summary.GetLabel() == "1 needs you."
            assert dlg._selected_row() is rows[0]
        finally:
            dlg.Destroy()
    finally:
        frame.Destroy()
