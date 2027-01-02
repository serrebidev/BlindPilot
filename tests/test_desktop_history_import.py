"""FreeBuff Desktop history is reviewed before it starts a fresh conversation."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing

import blindpilot_app as app
import pytest
import session_history
import wx
from test_tab_strip_focus import _frame, _running_app
from test_history_resume_async import _wait


def _entry(cwd: str) -> session_history.HistoryEntry:
    return session_history.HistoryEntry(
        "freebuff", "desktop-original", "Desktop chat", "desktop-v2.db", 1, cwd=cwd
    )


def _turns() -> list[session_history.HistoryTurn]:
    return [
        session_history.HistoryTurn("Old request", "Old answer"),
        session_history.HistoryTurn("Sensitive request", "Sensitive answer"),
    ]


def test_import_turn_pages_keep_exclusions_and_keyboard_focus(monkeypatch, tmp_path):
    with _running_app():
        frame = _frame(monkeypatch, tmp_path)
        turns = [session_history.HistoryTurn(f"Request {index}") for index in range(205)]
        try:
            dialog = app.DesktopImportDialog(
                frame, _entry(str(tmp_path)), turns, "codex", str(tmp_path)
            )
            try:
                # Where focus actually lands cannot be read back on a headless
                # runner, so record the request rather than querying the
                # platform for it.
                focus_calls: list[str] = []
                dialog.turns.SetFocus = lambda: focus_calls.append("turns")
                _wait(lambda: dialog.context.IsEnabled())
                assert dialog.turns.GetCount() == 100
                assert "page 1 of 3" in dialog.turns.GetName().lower()
                dialog.turns.Check(0, False)
                dialog._selection_changed()
                dialog._next_turn_page()
                assert dialog.turns.GetCount() == 100
                assert "page 2 of 3" in dialog.turns.GetName().lower()
                assert focus_calls == ["turns"]
                dialog.turns.Check(0, False)
                dialog._selection_changed()
                dialog._previous_turn_page()
                assert not dialog.turns.IsChecked(0)
                dialog._next_turn_page()
                assert not dialog.turns.IsChecked(0)
                _wait(lambda: dialog.context.IsEnabled())
                assert "Request 0" not in dialog.context.GetValue()
                assert "Request 100" not in dialog.context.GetValue()
                assert "Request 200" in dialog.context.GetValue()
            finally:
                dialog.Destroy()
        finally:
            frame.Destroy()


def test_import_preview_can_exclude_turn_edit_context_and_cancel_without_sending(
    monkeypatch, tmp_path
):
    with _running_app():
        frame = _frame(monkeypatch, tmp_path)
        sent = []
        monkeypatch.setattr(app.backend_workers, "create_worker", lambda *_a: sent.append(_a))
        try:
            dialog = app.DesktopImportDialog(
                frame, _entry(str(tmp_path)), _turns(), "codex", str(tmp_path)
            )
            try:
                _wait(lambda: dialog.context.IsEnabled())
                assert "Codex" in dialog.backend_text.GetLabel()
                assert "Old request" in dialog.context.GetValue()
                dialog.turns.Check(1, False)
                dialog._selection_changed()
                _wait(lambda: dialog.context.IsEnabled())
                assert "Sensitive request" not in dialog.context.GetValue()
                dialog.context.SetValue("Reviewed and edited context")
                assert dialog.context.GetValue() == "Reviewed and edited context"
                assert sent == []
            finally:
                dialog.Destroy()
            assert frame.notebook.GetPageCount() == 1
            assert sent == []
        finally:
            frame.Destroy()


@pytest.mark.parametrize("saved_folder_state", ["exists", "missing", "unrecorded"])
@pytest.mark.parametrize("intent_selection", [0, 1])
def test_approval_sends_reviewed_context_to_new_selected_backend_session(
    monkeypatch, tmp_path, saved_folder_state, intent_selection
):
    with _running_app():
        frame = _frame(monkeypatch, tmp_path)
        project = tmp_path / "saved project"
        if saved_folder_state == "exists":
            project.mkdir()
        saved_folder = "" if saved_folder_state == "unrecorded" else str(project)
        frame._set_backend("codex")
        requests = []
        spoken = []

        class Worker:
            def start(self):
                pass

        def create_worker(backend, request):
            requests.append((backend, request))
            return Worker()

        monkeypatch.setattr(app.backend_workers, "create_worker", create_worker)
        monkeypatch.setattr(app, "announce", lambda text, **_k: spoken.append(text))

        def review(dialog):
            assert requests == []
            _wait(lambda: dialog.context.IsEnabled())
            assert "Codex" in dialog.backend_text.GetLabel()
            assert ("Saved folder unavailable" in dialog.folder_text.GetLabel()) == (
                saved_folder_state != "exists"
            )
            dialog.turns.Check(1, False)
            dialog._selection_changed()
            _wait(lambda: dialog.context.IsEnabled())
            dialog.context.SetValue("Reviewed and edited context")
            dialog.instruction.SetValue("Fix the tests")
            dialog.intent.SetSelection(intent_selection)
            dialog._approve()
            return wx.ID_OK

        monkeypatch.setattr(app.DesktopImportDialog, "ShowModal", review)
        try:
            frame._import_desktop_history(
                _entry(saved_folder), _turns(), folder=app._saved_folder(saved_folder)
            )
            assert len(requests) == 1
            backend, request = requests[0]
            assert backend == "codex"
            assert request.session_id is None
            assert request.cwd == str(project if saved_folder_state == "exists" else tmp_path)
            assert "Reviewed and edited context" in request.prompt
            assert "Sensitive request" not in request.prompt
            assert "Fix the tests" in request.prompt
            assert "reference only" in request.prompt
            assert "fresh instruction below governs" in request.prompt
            assert ("Continue the prior work only" in request.prompt) == (intent_selection == 1)
            panel = frame.notebook.GetCurrentPage()
            notes = [row for row in panel._rows if row.label.startswith("Imported context:")]
            assert len(notes) == 1 and notes[0].payload == "Reviewed and edited context"
            assert any("current folder" in text.lower() for text in spoken) == (
                saved_folder_state != "exists"
            )
        finally:
            frame.Destroy()


@pytest.mark.parametrize("partial", [False, True])
def test_cancelling_review_opens_no_tab_and_sends_nothing(monkeypatch, tmp_path, partial):
    with _running_app():
        frame = _frame(monkeypatch, tmp_path)
        sent = []
        monkeypatch.setattr(app.backend_workers, "create_worker", lambda *_a: sent.append(_a))
        monkeypatch.setattr(app, "announce", lambda *_a, **_k: None)
        monkeypatch.setattr(app.DesktopImportDialog, "ShowModal", lambda _dialog: wx.ID_CANCEL)
        try:
            frame._import_desktop_history(
                _entry(str(tmp_path)), _turns(), partial=partial, folder=str(tmp_path)
            )
            assert frame.notebook.GetPageCount() == 1
            assert sent == []
        finally:
            frame.Destroy()


@pytest.mark.parametrize("capped", [False, True])
def test_history_picker_import_route_reaches_fresh_send_only_after_review(
    monkeypatch, tmp_path, capped
):
    with _running_app():
        frame = _frame(monkeypatch, tmp_path)
        frame._set_backend("freebuff")
        monkeypatch.setattr(session_history, "_home", lambda: tmp_path)
        project = tmp_path / ".config" / "freebuff-desktop" / "projects" / "app-1234"
        project.mkdir(parents=True)
        with closing(sqlite3.connect(project / "desktop-v2.db")) as db, db:
            db.execute(
                "CREATE TABLE threads (id TEXT, title TEXT, project_path TEXT, updated_at INTEGER)"
            )
            db.execute(
                "INSERT INTO threads VALUES (?,?,?,?)",
                ("desktop-original", "Desktop chat", str(tmp_path), 5000),
            )
            db.execute(
                "CREATE TABLE messages (seq INTEGER, thread_id TEXT, role TEXT, parts_json TEXT)"
            )
            db.execute(
                "INSERT INTO messages VALUES (?,?,?,?)",
                (
                    1,
                    "desktop-original",
                    "user",
                    json.dumps([{"kind": "text", "text": "Old request"}]),
                ),
            )
            if capped:
                monkeypatch.setattr(session_history, "_MAX_TRANSCRIPT_PARTS", 1)
                monkeypatch.setattr(app, "_MAX_TRANSCRIPT_PARTS", 1)
                db.execute(
                    "INSERT INTO messages VALUES (?,?,?,?)",
                    (
                        2,
                        "desktop-original",
                        "assistant",
                        json.dumps([{"kind": "text", "text": "Available answer"}]),
                    ),
                )
        requests = []
        spoken = []

        class Worker:
            def start(self):
                pass

        monkeypatch.setattr(
            app.backend_workers,
            "create_worker",
            lambda backend, request: (requests.append((backend, request)), Worker())[1],
        )
        monkeypatch.setattr(app, "announce", lambda text, **_k: spoken.append(text))

        def pick(dialog):
            _wait(lambda: len(dialog._shown) == 1)
            menu = dialog._build_actions_menu()
            assert "Import Desktop Transcript…" in [
                i.GetItemLabelText() for i in menu.GetMenuItems()
            ]
            menu.Destroy()
            assert requests == []
            dialog._import()
            return wx.ID_OK

        def review(dialog):
            assert requests == []
            _wait(lambda: dialog.context.IsEnabled())
            if capped:
                assert any("Partial Desktop transcript" in text for text in spoken)
                assert "partial" in dialog.partial_text.GetLabel().lower()
                assert "message" in dialog.partial_text.GetLabel().lower()
                assert "partial" in dialog.partial_approval.GetLabel().lower()
                assert dialog.partial_approval.GetName()
                dialog.context.SetValue("Edited available context")
                dialog.instruction.SetValue("Start here")
                dialog._approve()
                assert dialog.approved_context == ""
                assert requests == []
                dialog.partial_approval.SetValue(True)
            dialog.instruction.SetValue("Start here")
            dialog._approve()
            return wx.ID_OK

        monkeypatch.setattr(app.HistoryDialog, "ShowModal", pick)
        monkeypatch.setattr(app.DesktopImportDialog, "ShowModal", review)
        try:
            frame._open_history()
            _wait(lambda: len(requests) == 1)
            assert requests[0][1].session_id is None
            if capped:
                assert "Edited available context" in requests[0][1].prompt
            assert frame.notebook.GetPageCount() == 2
        finally:
            progress = getattr(frame, "_history_open_progress", None)
            if progress:
                progress.Destroy()
            frame.Destroy()


@pytest.mark.parametrize(
    ("language", "person", "assistant"),
    [("en", "You", "Assistant"), ("it", "Tu", "Assistente"), ("pl", "Ty", "Asystent")],
)
def test_import_preview_translates_speakers_and_preserves_contents(
    wx_app, monkeypatch, language, person, assistant, tmp_path
):
    import localization

    monkeypatch.setattr(localization, "_catalog", localization.CATALOGS.get(language, {}))
    frame = wx.Frame(None)
    try:
        turns = [session_history.HistoryTurn("Old {request}", "Old answer")]
        with app.DesktopImportDialog(
            frame, _entry(str(tmp_path)), turns, "codex", str(tmp_path)
        ) as dialog:
            _wait(lambda: dialog.context.IsEnabled())
            assert (
                dialog.context.GetValue() == f"{person}: Old {{request}}\n\n{assistant}: Old answer"
            )
    finally:
        frame.Destroy()
