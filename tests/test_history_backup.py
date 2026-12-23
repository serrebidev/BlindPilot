"""Backup, restore, kept transcripts, and imports for history protection."""

from __future__ import annotations

import json
import threading
import zipfile

import pytest

import history_backup as backup
from accessible_ai.models import Conversation, Message, MessageAttachment
from accessible_ai.storage.database import Database


@pytest.fixture()
def live_db(tmp_path):
    """A small live database plus a settings file, under tmp."""
    db_path = tmp_path / "live" / "chat.sqlite3"
    database = Database(db_path)
    account = database.save_account(
        __import__("accessible_ai.models", fromlist=["Account"]).Account(
            name="Acct", provider="openrouter", base_url="https://x.test"
        )
    )
    conversation_id = database.create_conversation(Conversation(title="T1", account_id=account))
    database.add_message(
        Message(
            conversation_id=conversation_id,
            role="user",
            content="hi",
            attachments=[MessageAttachment(filename="a.txt", mime_type="text/plain", data=b"abc")],
        )
    )
    database.add_message(
        Message(conversation_id=conversation_id, role="assistant", content="hello")
    )
    settings = tmp_path / "live" / "settings.json"
    settings.write_text(json.dumps({"theme": "dark"}), encoding="utf-8")
    return tmp_path, db_path, settings


def test_backup_preview_round_trip(live_db):
    tmp, db_path, settings = live_db
    archive = tmp / "b.zip"
    backup.create_backup(archive, db_path, settings, None, False)
    preview = backup.preview_backup(archive)
    assert preview.conversations == 1
    assert preview.messages == 2
    assert preview.accounts == 1
    assert preview.total_bytes > 0
    assert preview.exclusions  # The manifest says what is left out.


def test_backup_never_contains_key_material(live_db):
    tmp, db_path, settings = live_db
    archive = tmp / "b.zip"
    backup.create_backup(archive, db_path, settings, None, False)
    with zipfile.ZipFile(archive) as bundle:
        names = bundle.namelist()
        assert any("api_key" in name.lower() for name in names) is False
        assert {n.split("/")[-1] for n in names} <= {
            "manifest.json",
            "chat.sqlite3",
            "settings.json",
            "index.json",
        } | {n.split("/")[-1] for n in names if n.startswith("kept_transcripts/")}


def test_preview_rejects_a_non_backup(live_db):
    tmp, _, _ = live_db
    bad = tmp / "bad.zip"
    with zipfile.ZipFile(bad, "w") as bundle:
        bundle.writestr("nope.txt", "x")
    with pytest.raises(backup.HistoryBackupError):
        backup.preview_backup(bad)


def test_preview_rejects_traversal_entries(live_db):
    tmp, _, _ = live_db
    bad = tmp / "evil.zip"
    with zipfile.ZipFile(bad, "w") as bundle:
        bundle.writestr("../escape.txt", "x")
    with pytest.raises(backup.HistoryBackupError):
        backup.preview_backup(bad)


def test_cancelled_backup_leaves_no_final_file(live_db):
    tmp, db_path, settings = live_db
    cancel = threading.Event()
    cancel.set()
    archive = tmp / "b.zip"
    with pytest.raises(backup.HistoryBackupError):
        backup.create_backup(archive, db_path, settings, None, False, cancel=cancel)
    assert not archive.exists()


def test_restore_preserves_live_state_then_installs(live_db):
    tmp, db_path, settings = live_db
    archive = tmp / "b.zip"
    backup.create_backup(archive, db_path, settings, None, False)
    # Change the live state after the backup.
    database = Database(db_path)
    database.create_conversation(Conversation(title="Later"))
    preview = backup.restore_backup(archive, db_path, settings, None)
    assert preview.conversations == 1
    restored = Database(db_path)
    assert [c.title for c in restored.list_conversations()] == ["T1"]
    aside = sorted(db_path.parent.glob("chat.sqlite3.before-restore-*"))
    assert aside, "live database must be kept aside, not overwritten"


def test_restore_failure_keeps_live_state(live_db):
    tmp, db_path, settings = live_db
    restored_db = Database(db_path)
    before = [c.title for c in restored_db.list_conversations()]
    with pytest.raises(backup.HistoryBackupError):
        backup.restore_backup(tmp / "does-not-exist.zip", db_path, settings, None)
    after = [c.title for c in Database(db_path).list_conversations()]
    assert after == before


def test_kept_transcripts_copy_hash_and_delete_never_touch_source(tmp_path):
    source = tmp_path / "source.jsonl"
    source.write_bytes(b'{"line": 1}\n')
    kept = backup.KeptTranscripts(tmp_path / "kept")
    assert kept.keep(source) is True
    assert kept.keep(source) is True  # Same content: no duplicate.
    count, total = kept.storage_report()
    assert count == 1 and total == len(b'{"line": 1}\n')
    (entry,) = kept.entries()
    assert (kept.copies / entry.copy_name).read_bytes() == source.read_bytes()
    removed = kept.delete([entry.copy_name])
    assert removed == 1
    assert source.read_bytes() == b'{"line": 1}\n'
    assert kept.storage_report() == (0, 0)


def test_kept_transcripts_missing_source_is_false(tmp_path):
    kept = backup.KeptTranscripts(tmp_path / "kept")
    assert kept.keep(tmp_path / "missing.jsonl") is False


def _write_bskc(path, conversation):
    with zipfile.ZipFile(path, "w") as bundle:
        bundle.writestr("conversation.json", json.dumps(conversation))
        bundle.writestr("attachments/note.txt", b"attached bytes")


def test_bskc_import_round_trip(tmp_path):
    bskc = tmp_path / "c.bskc"
    _write_bskc(
        bskc,
        {
            "version": 3,
            "title": "Basilisk chat",
            "systems": [{"role": "system", "content": "Be brief."}],
            "messages": [
                {
                    "request": {
                        "role": "user",
                        "content": "Question?",
                        "attachments": [{"type": "file", "location": "attachments/note.txt"}],
                    },
                    "response": {"role": "assistant", "content": "Answer."},
                    "model": {"provider_id": "openai", "model_id": "gpt-x"},
                    "temperature": 0.5,
                },
                {
                    "request": {"role": "user", "content": "Second"},
                    "response": None,
                    "model": {"provider_id": "openai", "model_id": "gpt-x"},
                },
            ],
        },
    )
    database = Database(tmp_path / "chat.sqlite3")
    report = backup.import_bskc(bskc, database)
    assert report.title == "Basilisk chat"
    assert report.messages == 3
    assert report.attachments == 1
    assert any("temperature" in item for item in report.unsupported)
    assert any("gpt-x" in item for item in report.unsupported)
    messages = database.list_messages(report.conversation_id)
    assert [m.content for m in messages] == ["Question?", "Answer.", "Second"]
    assert messages[0].attachments[0].data == b"attached bytes"
    conversation = database.get_conversation(report.conversation_id)
    assert conversation is not None and conversation.system_prompt_snapshot == "Be brief."


def test_bskc_import_rejects_a_non_zip(tmp_path):
    bad = tmp_path / "bad.bskc"
    bad.write_bytes(b"not a zip")
    database = Database(tmp_path / "chat.sqlite3")
    with pytest.raises(backup.HistoryBackupError):
        backup.import_bskc(bad, database)


def test_interchange_round_trip(live_db):
    tmp, db_path, _ = live_db
    database = Database(db_path)
    (source,) = database.list_conversations()
    data = backup.export_interchange(source.id, database)
    database2 = Database(tmp / "second" / "chat.sqlite3")
    report = backup.import_interchange(data, database2)
    assert report.messages == 2
    assert report.attachments == 1
    messages = database2.list_messages(report.conversation_id)
    assert messages[0].attachments[0].data == b"abc"
    with pytest.raises(backup.HistoryBackupError):
        backup.import_interchange({"format": "nope"}, database2)


def _kept_pair(tmp_path, monkeypatch):
    """Two transcripts of one name, kept within the same second."""
    monkeypatch.setattr(backup, "_now_stamp", lambda: "20261222-030000")
    kept = backup.KeptTranscripts(tmp_path / "kept")
    for name in ("one", "two"):
        source = tmp_path / name / "events.jsonl"
        source.parent.mkdir()
        source.write_text(name, encoding="utf-8")
        assert kept.keep(source)
    return kept


def _contents(kept):
    return {(kept.copies / entry.copy_name).read_text("utf-8") for entry in kept.entries()}


def test_same_named_transcripts_kept_together_do_not_overwrite(tmp_path, monkeypatch):
    assert _contents(_kept_pair(tmp_path, monkeypatch)) == {"one", "two"}


@pytest.mark.parametrize("flat", [False, True], ids=["now", "backup made before 0.78.4"])
def test_restored_kept_transcripts_are_readable_and_live_ones_stay(live_db, monkeypatch, flat):
    tmp, db_path, settings = live_db
    kept = _kept_pair(tmp, monkeypatch)
    archive = tmp / "b.zip"
    backup.create_backup(archive, db_path, settings, kept.dir, True)
    if flat:
        old = tmp / "old.zip"
        with zipfile.ZipFile(archive) as new, zipfile.ZipFile(old, "w") as out:
            for name in new.namelist():
                data = new.read(name).replace(b"kept_transcripts/copies/", b"kept_transcripts/")
                out.writestr(name.replace("/copies/", "/"), data)
        archive = old
    target = backup.KeptTranscripts(tmp / "other")
    live = tmp / "live.jsonl"
    live.write_text("live", encoding="utf-8")
    assert target.keep(live)
    backup.restore_backup(archive, db_path, settings, target.dir)
    assert _contents(target) == {"one", "two", "live"}


def test_the_remote_sign_in_stays_out_of_a_backup_and_survives_a_restore(live_db):
    tmp, db_path, settings = live_db
    settings.write_text(json.dumps({"brynify": {"token": "tok-1", "username": "u"}}), "utf-8")
    archive = tmp / "b.zip"
    backup.create_backup(archive, db_path, settings, None, False)
    with zipfile.ZipFile(archive) as bundle:
        assert b"tok-1" not in bundle.read("settings.json")
    backup.restore_backup(archive, db_path, settings, None)
    assert json.loads(settings.read_text("utf-8"))["brynify"]["token"] == "tok-1"


@pytest.mark.parametrize("leftover", [False, True], ids=["no database", "empty file"])
def test_backup_works_before_chat_was_ever_opened(tmp_path, leftover):
    """Only the Chat tab made the database, so agent-only users had none."""
    db_path = tmp_path / "live" / "chat.sqlite3"
    if leftover:  # What the failed backup of 0.78.14 and earlier left behind.
        db_path.parent.mkdir()
        db_path.touch()
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"theme": "dark"}), encoding="utf-8")
    archive = tmp_path / "b.zip"
    backup.create_backup(archive, db_path, settings, None, False)
    settings.write_text("{}", encoding="utf-8")
    preview = backup.restore_backup(archive, db_path, settings, None)
    assert (preview.accounts, preview.conversations, preview.messages) == (0, 0, 0)
    assert json.loads(settings.read_text("utf-8")) == {"theme": "dark"}
