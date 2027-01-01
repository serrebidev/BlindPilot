"""Changed Files without git, and the line after a turn: from the agent's own events."""

from __future__ import annotations

import pytest

import blindpilot_app as app
import conversation_edits as edits_of
from backend_workers.codex_worker import CodexWorker


def _claude(path, lines, **more):
    hunk = {"oldStart": 3, "oldLines": 2, "newStart": 3, "newLines": 3, "lines": lines}
    return edits_of.from_claude({"filePath": path, "structuredPatch": [hunk], **more})


def _new(path, content):
    result = {"type": "create", "filePath": path, "content": content, "structuredPatch": []}
    return edits_of.from_claude(result)


def _codex(kind, diff, status="completed", path="a.py"):
    change = {"path": path, "kind": kind, "diff": diff}
    return edits_of.from_codex({"type": "fileChange", "status": status, "changes": [change]})


def test_the_summary_counts_each_file_over_the_whole_turn(tmp_path):
    greet = str(tmp_path / "greet.py")
    edits = [
        *_claude(greet, [" def hi():", "-    pass", "+    print('hi')"]),
        *_claude(greet, [" x", "+--- y"]),
        *_new(str(tmp_path / "docs" / "new.md"), "a\nb\n"),
    ]
    assert edits_of.summary(edits, str(tmp_path)) == (
        "Changed 2 files: greet.py, 2 lines added, 1 removed; new.md, new file, 2 lines added"
    )
    assert edits_of.summary(edits[:1], str(tmp_path)) == (
        "Changed 1 file: greet.py, 1 line added, 1 removed"
    )
    rows = [edits_of.list_label(f, str(tmp_path)) for f in edits_of.by_file(edits, str(tmp_path))]
    assert rows == [
        "greet.py, 2 lines added, 1 removed",
        "new.md, new file, 2 lines added, in docs",
    ]


def test_a_long_summary_names_five_files():
    edits = [edit for n in range(7) for edit in _new(f"/p/{n}.txt", "x")]
    said = edits_of.summary(edits, "/p")
    assert said.startswith("Changed 7 files: 0.txt, ") and said.endswith("; and 2 more")


def test_results_that_are_not_edits_are_nothing():
    for result in (None, "Error: no match", {"stdout": ""}, {"structuredPatch": []}):
        assert edits_of.from_claude(result) == []
    assert edits_of.summary([], "/p") == ""


def test_codex_changes_and_a_move():
    update = {"type": "update", "move_path": None}
    (edit,) = _codex(update, "@@ -1 +1 @@\n-old\n+new\n")
    assert edits_of.summary([edit], "/p") == "Changed 1 file: a.py, 1 line added, 1 removed"
    (moved,) = _codex(
        {"type": "update", "move_path": "/p/b.py"}, "@@ -1 +1 @@\n-old\n+new\n\n\nMoved to: /p/b.py"
    )
    assert moved.path == "/p/b.py" and "Moved" not in moved.diff
    (added,) = _codex({"type": "add"}, "one\n")
    assert edits_of.summary([added], "/p") == "Changed 1 file: a.py, new file, 1 line added"
    (gone,) = _codex({"type": "delete"}, "one\n")
    assert edits_of.summary([gone], "/p") == "Changed 1 file: a.py, deleted"
    # Made and deleted again in one turn: nothing is left to say.
    assert edits_of.summary([added, gone], "/p") == ""
    assert _codex(update, "@@ -1 +1 @@\n-old\n+new\n", status="declined") == []


def test_the_codex_worker_keeps_its_own_and_its_agents_edits():
    worker = CodexWorker.__new__(CodexWorker)
    worker._on_activity = lambda *_a: None
    worker._note_item = lambda _item: None
    change = {"path": "a.py", "kind": {"type": "add"}, "diff": "x\n"}
    item = {"type": "fileChange", "status": "completed", "changes": [change]}
    worker._item_completed(item)
    worker._children = {"child": "running"}
    worker._child_message("child", "item/completed", {"item": item}, {})
    assert [edit.path for edit in worker.edits] == ["a.py", "a.py"]
    assert CodexWorker.edits == ()


class _Panel:
    """Just enough of a session tab for `_note_edits` and the list."""

    def __init__(self, cwd, edits):
        self.cwd = cwd
        self._worker = type("Worker", (), {"edits": tuple(edits)})()
        self._edits, self._rows, self._response_count = [], [], 2
        self.said, self.announced = [], []
        self.prompt = type("Prompt", (), {"SetFocus": lambda _self: None})()

    def _refresh_list(self):
        pass

    def _say(self, text, kind):
        self.said.append((text, kind))

    def _announce(self, text, urgent=False):
        self.announced.append(text)


@pytest.mark.parametrize("live", [True, False])
def test_the_line_follows_the_live_activity_setting(monkeypatch, live):
    monkeypatch.setattr(app.SETTINGS, "live_rows", live)
    panel = _Panel("/p", _new("/p/a.txt", "x"))
    app.SessionPanel._note_edits(panel)
    line = "Changed 1 file: a.txt, new file, 1 line added"
    # A tool line, so Keep up and Replies without tools leave it unspoken.
    assert panel.said == ([(line, "tool")] if live else [])
    assert [row.label for row in panel._rows] == ([line] if live else [])
    assert len(panel._edits) == 1  # listed in Changed Files either way


def test_a_folder_without_git_lists_and_reads_the_conversations_edits(monkeypatch):
    panel = _Panel("/p", [])
    panel._edits = _claude("/p/a.txt", [" same", "-old", "+new"])
    shown, read, answers = [], [], [app.wx.ID_OK, app.wx.ID_CANCEL]

    class Choice:
        def __init__(self, _parent, message, _title, rows):
            shown.append((message, rows))

        __enter__ = lambda self: self  # noqa: E731
        __exit__ = lambda *_a: False  # noqa: E731
        SetSelection = lambda *_a: None  # noqa: E731
        GetSelection = lambda _self: 0  # noqa: E731
        ShowModal = lambda _self: answers.pop(0)  # noqa: E731

    class View:
        def __init__(self, _parent, text, title, monospace):
            read.append((title, text))

        ShowModal = Destroy = lambda _self: None  # noqa: E731

    monkeypatch.setattr(app.wx, "SingleChoiceDialog", Choice)
    monkeypatch.setattr(app, "ReadView", View)
    panel._changed_files_serial = 1
    panel._show_conversation_edits = lambda cwd: app.SessionPanel._show_conversation_edits(
        panel, cwd
    )
    app.SessionPanel._show_changed_files(panel, 1, "/p", None)
    assert shown[0][1] == ["a.txt, 1 line added, 1 removed"]
    assert shown[0][0].startswith("1 file edited in this conversation. Without git,")
    assert read[0][1] == "At line 3:\nUnchanged: same\nRemoved: old\nAdded: new"
    assert panel.announced == []
    panel._edits = []
    app.SessionPanel._show_changed_files(panel, 1, "/p", None)
    assert panel.announced == [
        "This folder is not in a git repository, so changes cannot be listed"
    ]


def test_the_claude_worker_keeps_an_edits_result(monkeypatch):
    from tests.test_claude_stream_resilience import ANSWER, RESULT, _drive, _FakeProc, _line

    seen = []
    keep = edits_of.from_claude
    monkeypatch.setattr(edits_of, "from_claude", lambda result: seen.append(result) or keep(result))
    result = {"filePath": "a", "structuredPatch": []}
    message = {"content": [{"type": "tool_result", "tool_use_id": "t", "content": "ok"}]}
    user = {"type": "user", "message": message, "tool_use_result": result}
    _drive(_FakeProc(iter([_line(event) for event in (user, ANSWER, RESULT)])))
    assert seen == [result]


def test_end_still_reaches_the_answer_after_a_file_edit(monkeypatch):
    monkeypatch.setattr(app.SETTINGS, "live_rows", True)
    panel = _Panel("/p", _new("/p/a.txt", "x"))
    panel._rows.extend(app.parse_response("Answer", 2))
    answer = panel._rows[-1]
    app.SessionPanel._note_edits(panel)
    assert panel._rows[0].kind == "tool"
    assert panel._rows[-1] is answer
