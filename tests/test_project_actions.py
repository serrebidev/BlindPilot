"""Projects, quick resume and non-destructive tool filtering."""

from contextlib import nullcontext
from types import SimpleNamespace

import pytest
import wx

import blindpilot_app as app
import session_history


@pytest.fixture
def window(wx_app, monkeypatch, tmp_path):
    saved = {"projects_folder": str(tmp_path), "setup_complete": True, "app_mode": "agent"}
    monkeypatch.setattr(app, "_load_config", lambda: saved.copy())
    monkeypatch.setattr(app, "_save_config", lambda cfg: saved.update(cfg) or True)
    monkeypatch.setattr(app, "announce", lambda *_: None)
    monkeypatch.setattr(app.SETTINGS, "tool_detail", "all")
    frame = app.MainFrame(str(tmp_path))
    try:
        yield frame
    finally:
        frame.Destroy()
        wx.Yield()


def test_filter_keeps_the_row_being_read_and_search_finds_hidden_results(window):
    page = window.notebook.GetCurrentPage()
    page._rows = [
        app.Row(kind, text, text, 1)
        for kind, text in (("tool", "Run"), ("result", "File saved"), ("prose", "Done"))
    ]
    page._refresh_list()
    page._select_row(2)
    for mode, count in (("summary", 2), ("none", 1), ("all", 3), ("none", 1)):
        window._set_tool_detail(mode)
        assert len(page._displayed) == count
        assert page._displayed[page._selected_row()].label == "Done"
    page._search_term = "saved"
    page._refresh_list()
    assert page._displayed == [page._rows[1]]


def test_background_assistant_keeps_current_tab(window):
    selected = window.notebook.GetCurrentPage()
    window._add_session(selected.cwd, session_title="Assistant", activate=False)
    assert window.notebook.GetCurrentPage() is selected


def test_new_project_rejects_paths_and_creates_only_new_folders(window, monkeypatch, tmp_path):
    opened = []
    monkeypatch.setattr(window, "_add_session", opened.append)
    monkeypatch.setattr(app, "_call_after_alive", lambda fn, *args: fn(*args))
    monkeypatch.setattr(app.threading, "Thread", lambda target, **kw: SimpleNamespace(start=target))
    for name in ("..", "nested/name", str(tmp_path.parent), "Orchard", "Orchard"):
        dialog = SimpleNamespace(ShowModal=lambda: wx.ID_OK, GetValue=lambda n=name: n)
        monkeypatch.setattr(wx, "TextEntryDialog", lambda *_, d=dialog: nullcontext(d))
        window._pick_project(create=True)
    assert opened == [str(tmp_path / "Orchard")]
    assert (tmp_path / "Orchard").is_dir()


def test_continue_skips_hidden_and_read_only_sessions(window, monkeypatch):
    resumed = []
    monkeypatch.setattr(window, "_resume_history", resumed.append)
    entries = [
        SimpleNamespace(backend="claude", session_id=name, resumable=name != "import")
        for name in ("private", "import", "latest")
    ]
    monkeypatch.setattr(app, "_load_config", lambda: {"hidden_conversations": ["claude:private"]})
    # Modules that import list_history inside a function read session_history
    # when called, so these two holders cover every copy.
    for holder in (app, session_history):
        monkeypatch.setattr(holder, "list_history", lambda backend, cwd: entries)
    monkeypatch.setattr(app, "_call_after_alive", lambda fn, *args: fn(*args))
    monkeypatch.setattr(app.threading, "Thread", lambda target, **kw: SimpleNamespace(start=target))
    window._continue_last()
    assert resumed == [entries[-1]]
