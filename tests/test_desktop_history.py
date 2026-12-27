# SPDX-License-Identifier: MIT
"""Recent Conversations reads the stores the desktop apps and newer CLIs write.

Codex moved its conversations from ~/.codex/sessions/*.jsonl into SQLite (the
Codex desktop app writes the same databases), and FreeBuff Desktop keeps one
SQLite store per project. Each test builds a minimal copy of the real schema,
measured 2026-10-08.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import replace

import pytest

import session_history


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(session_history, "_home", lambda: tmp_path)
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    return tmp_path


def _codex(home):
    codex = home / ".codex"
    codex.mkdir()
    state = sqlite3.connect(codex / "state_5.sqlite")
    state.execute(
        "CREATE TABLE threads (id TEXT, title TEXT, first_user_message TEXT, cwd TEXT, "
        "updated_at INTEGER, rollout_path TEXT, source TEXT, archived INTEGER)"
    )
    rows = [
        ("t-cli", "Fix the build", "", "\\\\?\\C:\\work", 200, "gone.jsonl", "cli", 0),
        ("t-app", "", "From the desktop app", "C:\\work", 300, "", "vscode", 0),
        ("t-sub", "helper", "", "C:\\work", 400, "", '{"subagent":"review"}', 0),
        ("t-old", "archived", "", "C:\\work", 100, "", "cli", 1),
    ]
    state.executemany("INSERT INTO threads VALUES (?,?,?,?,?,?,?,?)", rows)
    state.commit()
    state.close()
    history = sqlite3.connect(codex / "thread_history_1.sqlite")
    history.execute(
        "CREATE TABLE thread_items (thread_id TEXT, turn_id TEXT, item_id TEXT, "
        "rollout_ordinal INTEGER, item_json TEXT, item_type TEXT)"
    )
    items = [
        (
            "t-cli",
            "u1",
            "a",
            1,
            {"content": [{"type": "text", "text": "Fix the build"}]},
            "userMessage",
        ),
        ("t-cli", "u1", "b", 2, {"text": "Looking."}, "agentMessage"),
        ("t-cli", "u1", "c", 3, {"command": "pytest"}, "commandExecution"),
        ("t-cli", "u1", "d", 4, {"text": "Fixed."}, "agentMessage"),
    ]
    history.executemany(
        "INSERT INTO thread_items VALUES (?,?,?,?,?,?)",
        [(t, u, i, o, json.dumps(j), k) for t, u, i, o, j, k in items],
    )
    history.commit()
    history.close()


def test_codex_conversations_come_from_its_databases(home):
    _codex(home)

    entries = session_history.list_history("codex")

    # Newest first; subagent helpers and archived threads are left out, and the
    # desktop app's thread (source "vscode") is there beside the CLI's.
    assert [e.session_id for e in entries] == ["t-app", "t-cli"]
    assert entries[0].title == "From the desktop app"
    assert entries[1].cwd == "C:\\work"

    turns = session_history.load_turns(entries[1])
    assert [(t.prompt, t.response) for t in turns] == [("Fix the build", "Looking.\n\nFixed.")]


def test_codex_database_history_loads_despite_an_oversized_rollout(home, monkeypatch):
    _codex(home)
    rollout = home / "large.jsonl"
    rollout.write_bytes(b"tool output much larger than the displayed conversation")
    monkeypatch.setattr(session_history, "_MAX_TRANSCRIPT_BYTES", 10)
    entry = next(e for e in session_history.list_history("codex") if e.session_id == "t-cli")

    turns = session_history.load_turns(replace(entry, path=str(rollout)))

    assert [(t.prompt, t.response) for t in turns] == [("Fix the build", "Looking.\n\nFixed.")]


@pytest.mark.parametrize("oversized", [False, True])
def test_codex_rollout_fallback_still_obeys_the_file_size_guard(home, monkeypatch, oversized):
    rollout = home / "rollout.jsonl"
    rollout.write_text(
        json.dumps(
            {
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "Old conversation"}],
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )
    limit = rollout.stat().st_size - int(oversized)
    monkeypatch.setattr(session_history, "_MAX_TRANSCRIPT_BYTES", limit)
    entry = session_history.HistoryEntry("codex", "old", "Old", str(rollout), 0)

    turns = session_history.load_turns(entry)

    assert [(t.prompt, t.response) for t in turns] == (
        [] if oversized else [("Old conversation", "")]
    )


def test_freebuff_desktop_threads_are_listed_and_read(home, monkeypatch):
    project = home / ".config" / "freebuff-desktop" / "projects" / "app-1234"
    project.mkdir(parents=True)
    db = sqlite3.connect(project / "desktop-v2.db")
    # An older store, before the archive columns existed.
    db.execute("CREATE TABLE threads (id TEXT, title TEXT, project_path TEXT, updated_at INTEGER)")
    db.execute("INSERT INTO threads VALUES ('th1', 'Tidy the README', 'C:\\app', 5000)")
    db.execute("CREATE TABLE messages (seq INTEGER, thread_id TEXT, role TEXT, parts_json TEXT)")
    db.executemany(
        "INSERT INTO messages VALUES (?,?,?,?)",
        [
            (1, "th1", "user", json.dumps([{"kind": "text", "text": "Tidy the README"}])),
            (
                2,
                "th1",
                "assistant",
                json.dumps(
                    [
                        {"kind": "reasoning", "text": "thinking"},
                        {"kind": "tool", "text": "read README"},
                        {"kind": "text", "text": "Done."},
                    ]
                ),
            ),
            (3, "th1", "tool", json.dumps([{"kind": "text", "text": "secret tool output"}])),
            (4, "th1", "assistant", json.dumps([{"kind": "image", "text": "image payload"}])),
        ],
    )
    db.commit()
    db.close()

    entries = [e for e in session_history.list_history("freebuff") if e.session_id == "th1"]

    assert len(entries) == 1 and entries[0].title == "Tidy the README"
    # The whole shared store's size says nothing about this short thread.
    monkeypatch.setattr(session_history, "_MAX_TRANSCRIPT_BYTES", 1)
    turns = session_history.load_turns(entries[0])
    assert [(t.prompt, t.response) for t in turns] == [("Tidy the README", "Done.")]


@pytest.mark.parametrize("message_count, partial", [(20_000, False), (20_001, True)])
def test_freebuff_desktop_import_discloses_only_messages_beyond_reader_cap(
    home, message_count, partial
):
    db_path = home / "desktop-v2.db"
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute(
            "CREATE TABLE messages (seq INTEGER, thread_id TEXT, role TEXT, parts_json TEXT)"
        )
        db.executemany(
            "INSERT INTO messages VALUES (?,?,?,?)",
            (
                (seq, "th1", "user", json.dumps([{"kind": "text", "text": str(seq)}]))
                for seq in range(1, message_count + 1)
            ),
        )
        # A tool row is not a message the reader can omit, so it must not
        # tip the count over the cap.
        db.execute(
            "INSERT INTO messages VALUES (?,?,?,?)",
            (
                message_count + 1,
                "th1",
                "tool",
                json.dumps([{"kind": "text", "text": "tool output"}]),
            ),
        )
    entry = session_history.HistoryEntry("freebuff", "th1", "Desktop", str(db_path), 0)

    turns, is_partial = session_history.load_desktop_import(entry)

    assert len(turns) == 20_000
    assert turns[0].prompt == "1"
    assert turns[-1].prompt == "20000"
    assert is_partial is partial


def test_freebuff_desktop_import_ignores_a_beyond_cap_row_with_no_words(home):
    db_path = home / "desktop-v2.db"
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute(
            "CREATE TABLE messages (seq INTEGER, thread_id TEXT, role TEXT, parts_json TEXT)"
        )
        db.executemany(
            "INSERT INTO messages VALUES (?,?,?,?)",
            (
                (seq, "th1", "user", json.dumps([{"kind": "text", "text": str(seq)}]))
                for seq in range(1, 20_001)
            ),
        )
        # The row past the cap holds an image and nothing to read, so the
        # transcript is whole even though a row was left behind.
        db.execute(
            "INSERT INTO messages VALUES (?,?,?,?)",
            (20_001, "th1", "assistant", json.dumps([{"kind": "image", "text": "payload"}])),
        )
    entry = session_history.HistoryEntry("freebuff", "th1", "Desktop", str(db_path), 0)

    turns, is_partial = session_history.load_desktop_import(entry)

    assert len(turns) == 20_000
    assert turns[-1].prompt == "20000"
    assert is_partial is False


def test_freebuff_desktop_import_reads_past_a_silent_beyond_cap_row(home):
    db_path = home / "desktop-v2.db"
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute(
            "CREATE TABLE messages (seq INTEGER, thread_id TEXT, role TEXT, parts_json TEXT)"
        )
        db.executemany(
            "INSERT INTO messages VALUES (?,?,?,?)",
            (
                (seq, "th1", "user", json.dumps([{"kind": "text", "text": str(seq)}]))
                for seq in range(1, 20_001)
            ),
        )
        # An image row sits first past the cap, but a later row has words, so
        # stopping at the first row would drop them without saying so.
        db.executemany(
            "INSERT INTO messages VALUES (?,?,?,?)",
            [
                (20_001, "th1", "assistant", json.dumps([{"kind": "image", "text": "payload"}])),
                (20_002, "th1", "assistant", json.dumps([{"kind": "text", "text": "Later."}])),
            ],
        )
    entry = session_history.HistoryEntry("freebuff", "th1", "Desktop", str(db_path), 0)

    turns, is_partial = session_history.load_desktop_import(entry)

    assert len(turns) == 20_000
    assert turns[-1].prompt == "20000"
    assert is_partial is True


def test_freebuff_desktop_import_reports_partial_past_the_probe(home, monkeypatch):
    db_path = home / "desktop-v2.db"
    image_row = json.dumps([{"kind": "image", "text": "payload"}])
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute(
            "CREATE TABLE messages (seq INTEGER, thread_id TEXT, role TEXT, parts_json TEXT)"
        )
        db.executemany(
            "INSERT INTO messages VALUES (?,?,?,?)",
            (
                (seq, "th1", "user", json.dumps([{"kind": "text", "text": str(seq)}]))
                for seq in range(1, 20_001)
            ),
        )
        db.executemany(
            "INSERT INTO messages VALUES (?,?,?,?)",
            [
                (20_001, "th1", "assistant", image_row),
                (20_002, "th1", "assistant", image_row),
            ],
        )
    # One row is all that is probed: the second silent row is past that, so the
    # reader cannot know the rest is silent and says the transcript is partial.
    monkeypatch.setattr(session_history, "_PARTIAL_PROBE", 1)
    entry = session_history.HistoryEntry("freebuff", "th1", "Desktop", str(db_path), 0)

    turns, is_partial = session_history.load_desktop_import(entry)

    assert len(turns) == 20_000
    assert is_partial is True


def test_freebuff_desktop_import_skips_a_user_row_that_reads_as_nothing(home):
    db_path = home / "desktop-v2.db"
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute(
            "CREATE TABLE messages (seq INTEGER, thread_id TEXT, role TEXT, parts_json TEXT)"
        )
        db.execute(
            "INSERT INTO messages VALUES (?,?,?,?)",
            (
                1,
                "th1",
                "user",
                json.dumps([{"kind": "text", "text": "<environment>cwd=/app</environment>"}]),
            ),
        )
    entry = session_history.HistoryEntry("freebuff", "th1", "Desktop", str(db_path), 0)

    turns, is_partial = session_history.load_desktop_import(entry)

    assert turns == []
    assert is_partial is False


def test_freebuff_desktop_import_skips_a_row_whose_parts_are_unreadable(home):
    db_path = home / "desktop-v2.db"
    with closing(sqlite3.connect(db_path)) as db, db:
        # No type on the column, so SQLite hands back whatever was stored: text
        # that is not JSON, and an integer json.loads refuses outright.
        db.execute("CREATE TABLE messages (seq INTEGER, thread_id TEXT, role TEXT, parts_json)")
        db.executemany(
            "INSERT INTO messages VALUES (?,?,?,?)",
            [
                (1, "th1", "user", "not json"),
                (2, "th1", "user", 42),
                (3, "th1", "user", json.dumps([{"kind": "text", "text": "Real request"}])),
            ],
        )
    entry = session_history.HistoryEntry("freebuff", "th1", "Desktop", str(db_path), 0)

    turns, is_partial = session_history.load_desktop_import(entry)

    assert [turn.prompt for turn in turns] == ["Real request"]
    assert is_partial is False


def test_freebuff_desktop_import_cap_counts_only_user_and_assistant_messages(home):
    cap = session_history._MAX_TRANSCRIPT_PARTS
    db_path = home / "desktop-v2.db"
    tool_row = json.dumps([{"kind": "text", "text": "tool output"}])
    rows = []
    # A tool row before every importable message, and one more at the end: the
    # rows outnumber the cap twice over, the messages never exceed it.
    for index in range(cap):
        rows.append((2 * index + 1, "th1", "tool", tool_row))
        request = json.dumps([{"kind": "text", "text": str(index + 1)}])
        rows.append((2 * index + 2, "th1", "user", request))
    rows.append((2 * cap + 1, "th1", "tool", tool_row))
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute(
            "CREATE TABLE messages (seq INTEGER, thread_id TEXT, role TEXT, parts_json TEXT)"
        )
        db.executemany("INSERT INTO messages VALUES (?,?,?,?)", rows)
    entry = session_history.HistoryEntry("freebuff", "th1", "Desktop", str(db_path), 0)

    turns, is_partial = session_history.load_desktop_import(entry)

    assert len(turns) == cap
    assert turns[0].prompt == "1"
    assert turns[-1].prompt == str(cap)
    assert is_partial is False
