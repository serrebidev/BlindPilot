"""Backup, restore, kept transcripts, and imports for history protection."""

from __future__ import annotations

import json
import sqlite3
import threading
import zipfile

import pytest

import history_backup as backup
from accessible_ai.models import Account, Conversation, Message, MessageAttachment
from accessible_ai.storage.database import Database


@pytest.fixture()
def live_db(tmp_path):
    """A small live database plus a settings file, under tmp."""
    db_path = tmp_path / "live" / "chat.sqlite3"
    database = Database(db_path)
    account = database.save_account(
        Account(name="Acct", provider="openrouter", base_url="https://x.test")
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


def _account(name="Acct", base_url="https://x.test", **extra):
    return Account(name=name, provider="openrouter", base_url=base_url, **extra)


def test_a_message_saved_while_the_backup_runs_does_not_fail_it(live_db, monkeypatch):
    tmp, db_path, settings = live_db
    copy = backup._copy_db_consistent

    def copy_after_a_new_message(source, *args, **kwargs):
        Database(db_path).add_message(Message(conversation_id=1, role="user", content="new"))
        copy(source, *args, **kwargs)

    monkeypatch.setattr(backup, "_copy_db_consistent", copy_after_a_new_message)
    backup.create_backup(tmp / "b.zip", db_path, settings, None, False)
    assert backup.preview_backup(tmp / "b.zip").messages == 3


def test_a_backup_past_the_import_limits_still_restores(live_db, monkeypatch):
    """The limits meant for a shared conversation refused people's own backups."""
    tmp, db_path, settings = live_db
    monkeypatch.setattr(backup, "_MAX_ENTRIES", 1)
    monkeypatch.setattr(backup, "_MAX_ENTRY_BYTES", 5000)
    monkeypatch.setattr(backup, "_MAX_TOTAL_BYTES", 5000)
    backup.create_backup(tmp / "b.zip", db_path, settings, None, False)
    assert backup.restore_backup(tmp / "b.zip", db_path, settings, None).messages == 2


def test_credentials_in_custom_headers_and_deleted_chats_stay_out(live_db):
    tmp, db_path, settings = live_db
    database = Database(db_path)
    account = database.list_accounts()[0]
    account.custom_headers = {"X-Api-Key": "hush-hush", "X-Title": "Mine"}
    database.save_account(account)
    gone = database.create_conversation(Conversation(title="Gone"))
    database.add_message(Message(conversation_id=gone, role="user", content="deleted-words " * 900))
    database.delete_conversation(gone)
    archive = tmp / "b.zip"
    backup.create_backup(archive, db_path, settings, None, False)
    with zipfile.ZipFile(archive) as bundle:
        raw = bundle.read("chat.sqlite3")
    assert b"hush-hush" not in raw and b"deleted-words" not in raw
    assert b"X-Title" in raw
    backup.restore_backup(archive, db_path, settings, None)
    assert Database(db_path).list_accounts()[0].custom_headers == account.custom_headers


def test_a_restored_account_never_takes_another_services_key(live_db):
    """Keys are stored by account number, and each computer numbers its own."""
    tmp, db_path, settings = live_db
    settings.write_text(json.dumps({"codex_plan_account": {"account_id": 1, "name": "A"}}), "utf-8")
    archive = tmp / "b.zip"
    backup.create_backup(archive, db_path, settings, None, False)
    other = tmp / "other" / "chat.sqlite3"
    assert Database(other).save_account(_account("Other", "https://other.test")) == 1
    other_settings = tmp / "other" / "settings.json"
    backup.restore_backup(archive, other, other_settings, None)
    restored = Database(other)
    (account,) = restored.list_accounts()
    assert (account.id, account.base_url) == (2, "https://x.test")
    conversation = restored.get_conversation(restored.list_conversations()[0].id)
    assert conversation is not None and conversation.account_id == 2
    saved = json.loads(other_settings.read_text("utf-8"))
    assert saved["codex_plan_account"]["account_id"] == 2


def test_a_new_account_after_a_restore_gets_an_unused_number(live_db):
    tmp, db_path, settings = live_db
    archive = tmp / "b.zip"
    backup.create_backup(archive, db_path, settings, None, False)
    later = Database(db_path).save_account(_account("Later", "https://later.test"))
    backup.restore_backup(archive, db_path, settings, None)
    assert Database(db_path).save_account(_account("New", "https://new.test")) > later


def test_a_backup_without_settings_leaves_the_live_settings(live_db):
    tmp, db_path, settings = live_db
    archive = tmp / "b.zip"
    backup.create_backup(archive, db_path, None, None, False)
    backup.restore_backup(archive, db_path, settings, None)
    assert json.loads(settings.read_text("utf-8")) == {"theme": "dark"}


def test_settings_that_cannot_be_saved_put_the_history_back(live_db, monkeypatch):
    tmp, db_path, settings = live_db
    archive = tmp / "b.zip"
    backup.create_backup(archive, db_path, settings, None, False)
    Database(db_path).create_conversation(Conversation(title="Later"))
    monkeypatch.setattr(backup.preferences, "save_config", lambda *_a: False)
    with pytest.raises(backup.HistoryBackupError):
        backup.restore_backup(archive, db_path, settings, None)
    assert {c.title for c in Database(db_path).list_conversations()} == {"T1", "Later"}
    assert sorted(p.name for p in db_path.parent.iterdir()) == ["chat.sqlite3", "settings.json"]


def test_restore_replaces_a_damaged_database(live_db):
    tmp, db_path, settings = live_db
    archive = tmp / "b.zip"
    backup.create_backup(archive, db_path, settings, None, False)
    db_path.write_bytes(b"not a database at all" * 500)
    backup.restore_backup(archive, db_path, settings, None)
    assert [c.title for c in Database(db_path).list_conversations()] == ["T1"]


def test_a_backup_from_another_computer_does_not_bring_its_remote_identity(live_db):
    tmp, db_path, settings = live_db
    settings.write_text(json.dumps({"brynify": {"device_id": "d", "token": "t"}}), "utf-8")
    archive = tmp / "b.zip"
    backup.create_backup(archive, db_path, settings, None, False)
    settings.unlink()
    backup.restore_backup(archive, db_path, settings, None)
    assert "brynify" not in json.loads(settings.read_text("utf-8"))


def test_transcripts_kept_at_the_same_moment_are_all_listed(tmp_path):
    """Two tabs finishing together each make their own KeptTranscripts."""
    sources = []
    for number in range(12):
        source = tmp_path / f"s{number}.jsonl"
        source.write_text(str(number), encoding="utf-8")
        sources.append(source)
    threads = [
        threading.Thread(target=lambda s=s: backup.KeptTranscripts(tmp_path / "kept").keep(s))
        for s in sources
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert _contents(backup.KeptTranscripts(tmp_path / "kept")) == {str(n) for n in range(12)}


def test_a_growing_transcript_keeps_one_copy_and_a_rewritten_one_keeps_both(tmp_path):
    source = tmp_path / "s.jsonl"
    kept = backup.KeptTranscripts(tmp_path / "kept")
    for text in ("one\n", "one\ntwo\n", "changed\n"):
        source.write_bytes(text.encode())
        assert kept.keep(source)
    assert _contents(kept) == {"one\ntwo\n", "changed\n"}
    assert len(list(kept.copies.iterdir())) == 2


def test_a_kept_database_includes_what_is_still_in_its_write_ahead_log(tmp_path):
    """Hermes and opencode keep history in SQLite; a plain file copy tears it."""
    source = tmp_path / "state.db"
    writer = sqlite3.connect(source)
    try:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("CREATE TABLE messages (body TEXT)")
        writer.execute("INSERT INTO messages VALUES ('newest')")
        writer.commit()
        kept = backup.KeptTranscripts(tmp_path / "kept")
        assert kept.keep(source) and kept.keep(source)
        (entry,) = kept.entries()
    finally:
        writer.close()
    copy = sqlite3.connect(kept.copies / entry.copy_name)
    try:
        assert copy.execute("SELECT body FROM messages").fetchall() == [("newest",)]
    finally:
        copy.close()


def test_a_restored_copy_never_replaces_a_live_one_of_the_same_name(live_db, monkeypatch):
    tmp, db_path, settings = live_db
    monkeypatch.setattr(backup, "_now_stamp", lambda: "20261222-030000")
    stores = []
    for name in ("one", "two"):
        source = tmp / name / "events.jsonl"
        source.parent.mkdir()
        source.write_text(name, encoding="utf-8")
        stores.append(backup.KeptTranscripts(tmp / f"kept-{name}"))
        assert stores[-1].keep(source)
    archive = tmp / "b.zip"
    backup.create_backup(archive, db_path, settings, stores[0].dir, True)
    for _ in range(2):  # Restoring twice adds nothing the second time.
        backup.restore_backup(archive, db_path, settings, stores[1].dir)
        assert _contents(stores[1]) == {"one", "two"}
        assert len(stores[1].entries()) == 2


def test_a_kept_list_cannot_delete_files_outside_its_folder(tmp_path):
    kept = backup.KeptTranscripts(tmp_path / "kept")
    kept.copies.mkdir(parents=True)
    precious = tmp_path / "config.json"
    precious.write_text("{}", encoding="utf-8")
    kept.index_path.write_text(json.dumps([{"copy_name": "../../config.json"}]), encoding="utf-8")
    kept.delete(["../../config.json"])
    assert precious.exists()
