"""Back up, restore, keep and import conversation history.

One module beside ``conversation_export.py`` for everything that protects or
moves history: a dated backup archive of the Chat database and the settings
file, a preview-before-restore, read-only copies of external agent transcripts,
Basilisk ``.bskc`` import, and a versioned JSON interchange format.

Backups never contain API keys, sign-in tokens, cookies or secret-bearing
backend configuration: keys live in the OS credential store / keyring
(``accessible_ai.storage.credentials``), outside the files copied here, and the
manifest lists the exclusions so the absence is checkable. Restoring never
overwrites live state in place: the live database and settings are copied to a
timestamped file before the backup installs, and credentials are never
touched. Kept transcripts never expire automatically and deleting a copy never
deletes the provider original.

Archive readers reject traversal entries, symlinks and decompression bombs,
work in temporary files, and publish completed outputs atomically. A cancelled
run never leaves a plausible final file behind.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from localization import tr

from accessible_ai.models import MESSAGE_STATUSES, Conversation, Message, MessageAttachment
from accessible_ai.storage import preferences
from accessible_ai.storage.database import Database

BACKUP_FORMAT_VERSION = 1
INTERCHANGE_FORMAT = "blindpilot.interchange"
INTERCHANGE_VERSION = 1
BSKC_FORMAT_VERSION = 3

# Bomb guardrails for conversation imports, which are read into memory. A
# single conversation is far below every one of these. A backup is not held to
# them: it unpacks to disk, so free space is its limit.
_MAX_ENTRIES = 2000
_MAX_TOTAL_BYTES = 512 * 1024 * 1024
_MAX_ENTRY_BYTES = 128 * 1024 * 1024

_KEPT = "kept_transcripts/"

# Custom HTTP headers are the one place in the database that can hold a key.
_SECRET_HEADER = re.compile("auth|key|token|secret|password|cookie", re.IGNORECASE)

# Every caller makes its own KeptTranscripts, so the lock belongs to the module.
_KEPT_LOCK = threading.RLock()


class HistoryBackupError(RuntimeError):
    """Raised when an archive or import is unusable; the message says why."""


@dataclass
class BackupPreview:
    """What a backup contains, read before anything is restored."""

    created_at: str = ""
    app_version: str = ""
    accounts: int = 0
    profiles: int = 0
    conversations: int = 0
    messages: int = 0
    includes_kept_transcripts: bool = False
    total_bytes: int = 0
    exclusions: tuple[str, ...] = ()


@dataclass
class ImportReport:
    """What an import made, and every field it could not carry over."""

    conversation_id: int = 0
    title: str = ""
    messages: int = 0
    attachments: int = 0
    unsupported: tuple[str, ...] = ()


def _sha256_file(path: Path) -> str:
    with open(path, "rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _read_settings(path: Path) -> dict[str, Any] | None:
    """A settings file as an object, or None when it does not hold one."""
    try:
        data = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _plain_name(name: str) -> bool:
    """True for a bare file name: a kept list can come from someone's archive."""
    return bool(name) and not name.startswith(".") and not any(c in name for c in "/\\:")


def _now_stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def _check_cancelled(cancel: Any | None) -> None:
    if cancel is not None and hasattr(cancel, "is_set") and cancel.is_set():
        raise HistoryBackupError("Cancelled.")  # history_dialogs compares it; never shown


def _safe_entry_name(name: str) -> bool:
    """True when a zip entry name cannot escape the archive root."""
    if not name or name.startswith(("/", "\\")):
        return False
    parts = name.replace("\\", "/").split("/")
    return all(part not in ("", ".", "..") for part in parts[:-1]) and ".." not in parts


def _check_entry_names(infos: list[zipfile.ZipInfo]) -> None:
    for info in infos:
        if not _safe_entry_name(info.filename):
            raise HistoryBackupError(
                tr("Archive entry {name} is not a safe name.", name=repr(info.filename))
            )
        is_symlink = (info.external_attr >> 16) & 0o170000 == 0o120000
        if is_symlink:
            raise HistoryBackupError(
                tr("Archive entry {name} is a link.", name=repr(info.filename))
            )


def _check_archive_limits(infos: list[zipfile.ZipInfo]) -> None:
    if len(infos) > _MAX_ENTRIES:
        raise HistoryBackupError(tr("Archive has too many entries ({count}).", count=len(infos)))
    _check_entry_names(infos)
    total = 0
    for info in infos:
        if info.file_size > _MAX_ENTRY_BYTES:
            raise HistoryBackupError(
                tr("Archive entry {name} is too large.", name=repr(info.filename))
            )
        total += info.file_size
        if total > _MAX_TOTAL_BYTES:
            raise HistoryBackupError(tr("Archive expands beyond the allowed size."))


def _read_manifest(archive: zipfile.ZipFile) -> dict[str, Any]:
    try:
        if archive.getinfo("manifest.json").file_size > _MAX_ENTRY_BYTES:
            raise HistoryBackupError(tr("The backup manifest is too large."))
        raw = archive.read("manifest.json")
    except KeyError:
        raise HistoryBackupError(tr("This archive has no manifest.json.")) from None
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise HistoryBackupError(tr("The backup manifest is not readable JSON.")) from None
    if not isinstance(data, dict) or data.get("format") != "blindpilot.backup":
        raise HistoryBackupError(tr("This is not a BlindPilot backup archive."))
    if int(data.get("version") or 0) != BACKUP_FORMAT_VERSION:
        raise HistoryBackupError(
            tr(
                "Backup format version {version} is not supported.",
                version=repr(data.get("version")),
            )
        )
    return data


def _copy_db_consistent(db_path: Path, out_path: Path, uri: bool = False) -> None:
    """Copy the live database without corrupting it under a writer.

    ``Connection.backup`` reads a consistent snapshot, so copying the file
    bytes would be the wrong way; anything open at copy time stays readable.
    ``uri`` opens the source read-only, for a database another program owns.
    """
    source = sqlite3.connect(
        f"{db_path.absolute().as_uri()}?mode=ro" if uri else str(db_path), uri=uri
    )
    try:
        target = sqlite3.connect(str(out_path))
        try:
            source.backup(target)
            # One file: a copy of a write-ahead database would want its log too.
            target.execute("PRAGMA journal_mode=DELETE")
        finally:
            target.close()
    finally:
        source.close()


def _headers(raw: Any) -> dict[str, Any]:
    try:
        data = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _drop_secrets(db_path: Path) -> None:
    """Take credentials and the remains of deleted chats out of a database copy."""
    conn = sqlite3.connect(str(db_path))
    try:
        for account_id, raw in conn.execute(
            "SELECT id, custom_headers_json FROM accounts"
        ).fetchall():
            headers = _headers(raw)
            safe = {k: v for k, v in headers.items() if not _SECRET_HEADER.search(k)}
            if safe != headers:
                conn.execute(
                    "UPDATE accounts SET custom_headers_json = ? WHERE id = ?",
                    (json.dumps(safe, ensure_ascii=False), account_id),
                )
        conn.commit()
        conn.execute("VACUUM")  # SQLite leaves deleted rows readable in the file.
    finally:
        conn.close()


def _match_accounts(staged: Path, live: Path) -> dict[int, int]:
    """Fit a backup's accounts to the keys this computer holds.

    API keys are stored by account number. An account whose number belongs to a
    different service here would send that service's key to its own address, so
    it moves to an unused number. Returns {old number: new number}. An account
    that is the same one gets back the secret headers its backup left out.
    """
    query = "SELECT id, provider, base_url, custom_headers_json FROM accounts"
    live_db = sqlite3.connect(str(live))
    try:
        here = {row[0]: row[1:] for row in live_db.execute(query)}
        used = live_db.execute("SELECT seq FROM sqlite_sequence WHERE name = 'accounts'").fetchone()
    finally:
        live_db.close()
    moved: dict[int, int] = {}
    conn = sqlite3.connect(str(staged))
    try:
        rows = conn.execute(query).fetchall()
        last = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'accounts'").fetchone()
        highest = max([0, *here, *(row[0] for row in rows), *(used or ()), *(last or ())])
        for account_id, provider, base_url, raw in rows:
            if account_id not in here:
                continue
            live_provider, live_url, live_raw = here[account_id]
            if (provider, base_url) == (live_provider, live_url):
                secrets = {k: v for k, v in _headers(live_raw).items() if _SECRET_HEADER.search(k)}
                conn.execute(
                    "UPDATE accounts SET custom_headers_json = ? WHERE id = ?",
                    (json.dumps(secrets | _headers(raw), ensure_ascii=False), account_id),
                )
                continue
            highest += 1
            moved[account_id] = highest
            for table, column in (
                ("accounts", "id"),
                ("profiles", "default_account_id"),
                ("conversations", "account_id"),
                ("model_cache", "account_id"),
            ):
                conn.execute(
                    f"UPDATE {table} SET {column} = ? WHERE {column} = ?", (highest, account_id)
                )
        # The next new account must not take a number that has a key either.
        conn.execute("DELETE FROM sqlite_sequence WHERE name = 'accounts'")
        conn.execute("INSERT INTO sqlite_sequence (name, seq) VALUES ('accounts', ?)", (highest,))
        conn.commit()
    finally:
        conn.close()
    return moved


def _db_counts(db_path: Path) -> dict[str, int]:
    """Row counts, proving the database opens. Raises when it does not."""
    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute("PRAGMA integrity_check").fetchone()
        if not row or row[0] != "ok":
            raise HistoryBackupError(tr("The backup database failed its integrity check."))
        counts = {}
        for table in ("accounts", "profiles", "conversations", "messages"):
            counts[table] = int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
        return counts
    finally:
        conn.close()


def create_backup(
    archive_path: Path,
    db_path: Path,
    settings_path: Path | None,
    kept_dir: Path | None,
    include_kept: bool,
    cancel: Any | None = None,
) -> None:
    """Create a backup archive. Atomic: the destination appears whole or not at all."""
    archive_path = Path(archive_path)
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    exclusions = (
        "API keys and sign-in tokens (OS credential store / keyring, never in this file)",
        "Cookies",
        "Secret-bearing backend configuration",
        "Custom HTTP headers that hold credentials",
    )
    entries: list[tuple[str, Path]] = []
    # Held to the end, so no kept copy goes away between the list and the archive.
    with _KEPT_LOCK, tempfile.TemporaryDirectory(prefix="blindpilot-backup-") as tmp:
        temp = Path(tmp)
        # Only Chat makes the database: without this, a backup before its first use fails.
        Database(db_path)
        db_copy = temp / "chat.sqlite3"
        _copy_db_consistent(db_path, db_copy)
        _check_cancelled(cancel)
        _drop_secrets(db_copy)
        counts = _db_counts(db_copy)
        entries.append(("chat.sqlite3", db_copy))
        settings = _read_settings(Path(settings_path)) if settings_path is not None else None
        if settings is not None:
            if isinstance(settings.get("brynify"), dict):
                settings["brynify"].pop("token", None)
            settings_copy = temp / "settings.json"
            settings_copy.write_text(json.dumps(settings, indent=2), encoding="utf-8")
            entries.append(("settings.json", settings_copy))
        kept_entries = []
        if include_kept and kept_dir is not None and Path(kept_dir).is_dir():
            for path in sorted(Path(kept_dir).rglob("*")):
                if path.is_file() and not path.name.startswith("."):
                    name = path.relative_to(kept_dir).as_posix()
                    kept_entries.append((f"{_KEPT}{name}", path))
        manifest = {
            "format": "blindpilot.backup",
            "version": BACKUP_FORMAT_VERSION,
            "app_version": _app_version(),
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "includes_kept_transcripts": bool(kept_entries),
            "exclusions": list(exclusions),
            "counts": counts,
            "entries": [
                {"name": name, "size": path.stat().st_size, "sha256": _sha256_file(path)}
                for name, path in entries + kept_entries
            ],
        }
        tmp_archive = archive_path.with_name(f".{archive_path.name}.tmp-{os.getpid()}")
        try:
            with zipfile.ZipFile(
                tmp_archive, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False
            ) as archive:
                archive.writestr("manifest.json", json.dumps(manifest, indent=2))
                for name, path in entries + kept_entries:
                    _check_cancelled(cancel)
                    archive.write(path, name)
            os.replace(tmp_archive, archive_path)
        finally:
            if tmp_archive.exists():
                tmp_archive.unlink()


def _app_version() -> str:
    try:
        from blindpilot_app import APP_VERSION

        return str(APP_VERSION)
    except Exception:
        return "unknown"


def _unpack(archive_path: Path, into: Path) -> tuple[BackupPreview, dict[str, Path]]:
    """Validate a backup and unpack it: what it holds, and {entry: file}.

    Only entries the manifest lists, with the hash it lists, are unpacked.
    """
    if not zipfile.is_zipfile(archive_path):
        raise HistoryBackupError(tr("This file is not a BlindPilot backup archive."))
    files: dict[str, Path] = {}
    try:
        with zipfile.ZipFile(archive_path) as archive:
            infos = {info.filename: info for info in archive.infolist()}
            _check_entry_names(archive.infolist())
            manifest = _read_manifest(archive)
            if "chat.sqlite3" not in infos:
                raise HistoryBackupError(tr("The backup has no chat database."))
            listed = {
                str(entry.get("name") or ""): entry.get("sha256")
                for entry in manifest.get("entries", [])
            }
            for name in listed:
                if name not in infos:
                    raise HistoryBackupError(
                        tr("The backup is missing entry {name}.", name=repr(name))
                    )
            total = sum(infos[name].file_size for name in listed)
            if total > shutil.disk_usage(into).free:
                raise HistoryBackupError(tr("There is not enough free disk space for this backup."))
            for number, (name, digest) in enumerate(listed.items()):
                # Numbered: a name that is safe in a zip can still mean something here.
                files[name] = into / f"entry-{number}"
                with archive.open(name) as source, open(files[name], "wb") as target:
                    shutil.copyfileobj(source, target)
                if _sha256_file(files[name]) != digest:
                    raise HistoryBackupError(
                        tr("Entry {name} does not match the manifest.", name=repr(name))
                    )
    except (zipfile.BadZipFile, zlib.error, EOFError) as exc:
        raise HistoryBackupError(tr("The backup archive is damaged: {exc}", exc=exc)) from None
    if "chat.sqlite3" not in files:
        raise HistoryBackupError(tr("The backup manifest does not list its chat database."))
    counts = _db_counts(files["chat.sqlite3"])
    preview = BackupPreview(
        created_at=str(manifest.get("created_at") or ""),
        app_version=str(manifest.get("app_version") or ""),
        accounts=counts.get("accounts", 0),
        profiles=counts.get("profiles", 0),
        conversations=counts.get("conversations", 0),
        messages=counts.get("messages", 0),
        includes_kept_transcripts=bool(manifest.get("includes_kept_transcripts")),
        total_bytes=total,
        exclusions=tuple(manifest.get("exclusions") or ()),
    )
    return preview, files


def preview_backup(archive_path: Path) -> BackupPreview:
    """Validate an archive and report what restoring it would install."""
    with tempfile.TemporaryDirectory(prefix="blindpilot-preview-") as tmp:
        return _unpack(Path(archive_path), Path(tmp))[0]


def _copy_aside(path: Path) -> Path | None:
    """Copy a live file to a timestamped ``.before-restore-<stamp>`` file."""
    if not path.is_file():
        return None
    stamp = _now_stamp()
    target = path.with_name(f"{path.name}.before-restore-{stamp}")
    counter = 1
    while target.exists():
        target = path.with_name(f"{path.name}.before-restore-{stamp}-{counter}")
        counter += 1
    shutil.copy2(path, target)
    return target


def _install_kept(kept_dir: Path, files: dict[str, Path]) -> None:
    """Add a backup's kept transcripts to the live ones, replacing none."""
    kept = KeptTranscripts(kept_dir)
    try:
        restored = json.loads(files[f"{_KEPT}index.json"].read_bytes())
    except (KeyError, ValueError):
        return
    with _KEPT_LOCK:
        entries = kept._load_index()
        known = {item.get("copy_name") for item in entries}
        for item in restored if isinstance(restored, list) else []:
            name = str(item.get("copy_name") or "") if isinstance(item, dict) else ""
            # Backups made before 0.78.4 listed the copies beside the index.
            source = files.get(f"{_KEPT}copies/{name}") or files.get(f"{_KEPT}{name}")
            if source is None or not _plain_name(name):
                continue
            digest = _sha256_file(source)
            target = kept.copies / name
            counter = 1
            # Another computer can have used this name for something else.
            while target.is_file() and _sha256_file(target) != digest:
                target = kept.copies / f"{Path(name).stem}-r{counter}{Path(name).suffix}"
                counter += 1
            if not target.is_file():
                kept.copies.mkdir(parents=True, exist_ok=True)
                staged = kept.copies / f".restore.tmp-{os.getpid()}"
                try:
                    shutil.copyfile(source, staged)
                    os.replace(staged, target)
                finally:
                    staged.unlink(missing_ok=True)
            if target.name not in known:
                known.add(target.name)
                entries.append({**item, "copy_name": target.name})
        kept._save_index(entries)


def restore_backup(
    archive_path: Path,
    db_path: Path,
    settings_path: Path | None,
    kept_dir: Path | None,
    cancel: Any | None = None,
) -> BackupPreview:
    """Install a backup. Live state is copied aside first; credentials are untouched.

    Everything is unpacked, checked and prepared before the live files change,
    and each of those is replaced in one step, so there is a whole database in
    place at every moment. Kept transcripts are only ever added. Returns the
    preview that was installed.
    """
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    # Unpacked beside the live database, so installing it is a rename.
    with tempfile.TemporaryDirectory(prefix=".restore-", dir=db_path.parent) as tmp:
        preview, files = _unpack(Path(archive_path), Path(tmp))
        staged = files["chat.sqlite3"]
        try:
            Database(staged)  # Proves it opens, and brings an older one up to date.
            moved: dict[int, int] = {}
            if db_path.is_file():
                try:
                    # Opening it also finishes a write a crash interrupted.
                    Database(db_path)
                    moved = _match_accounts(staged, db_path)
                except sqlite3.DatabaseError as exc:
                    if isinstance(exc, sqlite3.OperationalError):
                        raise  # Busy or unreadable, not damaged.
            settings = _read_settings(files["settings.json"]) if "settings.json" in files else None
            if settings is not None and settings_path is not None:
                # The remote sign-in belongs to this computer, not to the backup.
                settings.pop("brynify", None)
                live_settings = _read_settings(Path(settings_path)) or {}
                if "brynify" in live_settings:
                    settings["brynify"] = live_settings["brynify"]
                plan = settings.get("codex_plan_account")
                if isinstance(plan, dict) and plan.get("account_id") in moved:
                    plan["account_id"] = moved[plan["account_id"]]
            _check_cancelled(cancel)
            if kept_dir is not None:
                _install_kept(Path(kept_dir), files)
            old_db = _copy_aside(db_path)
            if old_db is not None:
                # A damaged database's journal would be replayed onto the new one.
                journal = db_path.with_name(f"{db_path.name}-journal")
                if journal.exists():
                    os.replace(journal, old_db.with_name(f"{old_db.name}-journal"))
            try:
                os.replace(staged, db_path)
            except OSError:
                if old_db is not None:
                    old_db.unlink()
                raise
            if settings is not None and settings_path is not None:
                old_settings = None
                try:
                    old_settings = _copy_aside(Path(settings_path))
                    if not preferences.save_config(Path(settings_path), settings):
                        raise OSError(tr("the settings file could not be written"))
                except OSError:
                    if old_db is not None:
                        os.replace(old_db, db_path)
                    else:
                        db_path.unlink()
                    if old_settings is not None:
                        old_settings.unlink()
                    raise
        except (OSError, sqlite3.Error) as exc:
            raise HistoryBackupError(
                tr("Restore failed and live state was kept: {exc}", exc=exc)
            ) from None
    return preview


# ----- Kept transcripts -----


@dataclass
class KeptEntry:
    """One read-only copy, with the source it protects."""

    source_path: str = ""
    copy_name: str = ""
    sha256: str = ""
    size: int = 0
    kept_at: str = ""


class KeptTranscripts:
    """Read-only copies of external agent transcripts.

    Copies live in ``<kept_dir>/copies/`` with an ``index.json`` mapping each
    kept source path to its copy. Copies never expire automatically; deleting
    one never deletes the provider original. All mutations hold one lock.
    A copy the newer one wholly contains is replaced by it, since a transcript
    is kept again after every turn.
    """

    def __init__(self, kept_dir: Path):
        self.dir = Path(kept_dir)
        self.copies = self.dir / "copies"
        self.index_path = self.dir / "index.json"

    def _load_index(self) -> list[dict[str, Any]]:
        try:
            data = json.loads(self.index_path.read_text(encoding="utf-8"))
        # Any other failure is raised: a save after it would empty the list.
        except (FileNotFoundError, ValueError):
            return []
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []

    def _save_index(self, entries: list[dict[str, Any]]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        staged = self.dir / f".index.json.tmp-{os.getpid()}"
        staged.write_text(json.dumps(entries, indent=2), encoding="utf-8")
        os.replace(staged, self.index_path)

    def entries(self) -> list[KeptEntry]:
        return [
            KeptEntry(
                source_path=str(item.get("source_path") or ""),
                copy_name=str(item.get("copy_name") or ""),
                sha256=str(item.get("sha256") or ""),
                size=int(item.get("size") or 0),
                kept_at=str(item.get("kept_at") or ""),
            )
            for item in self._load_index()
        ]

    def storage_report(self) -> tuple[int, int]:
        """(copies, bytes) currently kept."""
        total = 0
        count = 0
        for entry in self.entries():
            path = self.copies / entry.copy_name
            if path.is_file():
                total += path.stat().st_size
                count += 1
        return count, total

    def keep(self, source_path: Path, cancel: Any | None = None) -> bool:
        """Copy one transcript. False when it cannot be kept."""
        source = Path(source_path)
        if not source.is_file():
            return False
        with _KEPT_LOCK:
            entries = self._load_index()
            _check_cancelled(cancel)
            staged = self.copies / f".keep.tmp-{os.getpid()}"
            try:
                self.copies.mkdir(parents=True, exist_ok=True)
                with open(source, "rb") as handle:
                    is_database = handle.read(16) == b"SQLite format 3\0"
                if is_database:
                    _copy_db_consistent(source, staged, uri=True)
                else:
                    shutil.copyfile(source, staged)
                digest = _sha256_file(staged)
                earlier = [item for item in entries if item.get("source_path") == str(source)]
                if any(
                    item.get("sha256") == digest
                    and (self.copies / str(item.get("copy_name") or "")).is_file()
                    for item in earlier
                ):
                    return True
                stamp = _now_stamp()
                copy_name = f"{source.stem}-{stamp}{source.suffix}"
                counter = 1
                # Copilot names every session's transcript events.jsonl.
                while (self.copies / copy_name).exists():
                    copy_name = f"{source.stem}-{stamp}-{counter}{source.suffix}"
                    counter += 1
                contained = [] if is_database else self._contained_in(staged, earlier)
                size = staged.stat().st_size
                os.replace(staged, self.copies / copy_name)
                entries = [item for item in entries if item not in contained]
                entries.append(
                    {
                        "source_path": str(source),
                        "copy_name": copy_name,
                        "sha256": digest,
                        "size": size,
                        "kept_at": stamp,
                    }
                )
                self._save_index(entries)
                for item in contained:
                    (self.copies / item["copy_name"]).unlink(missing_ok=True)
            except (OSError, sqlite3.Error):
                return False
            finally:
                staged.unlink(missing_ok=True)
        return True

    def _contained_in(self, newer: Path, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The copies whose whole content the newer one starts with."""
        found = []
        data = newer.read_bytes()
        for item in items:
            name = str(item.get("copy_name") or "")
            path = self.copies / name
            if _plain_name(name) and path.is_file() and data.startswith(path.read_bytes()):
                found.append(item)
        return found

    def delete(self, copy_names: list[str]) -> int:
        """Remove the named copies. Returns how many were removed.

        The provider original is never touched: only files inside this
        directory's ``copies`` folder, named in the index, are removed.
        """
        removed = 0
        with _KEPT_LOCK:
            kept = []
            for item in self._load_index():
                name = str(item.get("copy_name") or "")
                if name not in copy_names:
                    kept.append(item)
                    continue
                path = self.copies / name
                if _plain_name(name) and path.is_file():
                    try:
                        path.unlink()
                        removed += 1
                    except OSError:
                        kept.append(item)  # In use: still there, so still listed.
            self._save_index(kept)
        return removed


# ----- Basilisk .bskc import -----


def _bskc_read(archive_path: Path) -> tuple[dict[str, Any], dict[str, bytes]]:
    """Read a .bskc zip: (conversation JSON, {attachment name: bytes})."""
    if not zipfile.is_zipfile(archive_path):
        raise HistoryBackupError(tr("This file is not a Basilisk conversation (.bskc)."))
    with zipfile.ZipFile(archive_path) as archive:
        _check_archive_limits(archive.infolist())
        names = set(archive.namelist())
        if "conversation.json" not in names:
            raise HistoryBackupError(tr("The .bskc archive has no conversation.json."))
        try:
            data = json.loads(archive.read("conversation.json").decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise HistoryBackupError(tr("The .bskc conversation.json is not valid JSON.")) from None
        attachments = {
            Path(name).name: archive.read(name) for name in names if name.startswith("attachments/")
        }
    if not isinstance(data, dict):
        raise HistoryBackupError(tr("The .bskc conversation.json is not an object."))
    return data, attachments


def _message_from_block(block: Any, role: str) -> tuple[str, list[Any]]:
    if not isinstance(block, dict):
        return "", []
    content = str(block.get("content") or "")
    return content, list(block.get("attachments") or [])


def import_bskc(archive_path: Path, database: Database, cancel: Any | None = None) -> ImportReport:
    """Import a Basilisk conversation into a new Chat conversation."""
    data, attachments = _bskc_read(Path(archive_path))
    unsupported: list[str] = []
    systems = data.get("systems") or []
    system_text = ""
    if systems:
        system_text = "\n\n".join(
            str(item.get("content") or "") for item in systems if isinstance(item, dict)
        )
        if len(systems) > 1:
            unsupported.append(tr("multiple system messages combined into one prompt"))
    messages_data = data.get("messages") or []
    title = str(data.get("title") or tr("Imported Basilisk conversation"))
    conversation_id = database.create_conversation(
        Conversation(
            title=title,
            system_prompt_snapshot=system_text,
        )
    )
    message_count = 0
    attachment_count = 0
    for block in messages_data:
        _check_cancelled(cancel)
        if not isinstance(block, dict):
            continue
        request, request_attachments = _message_from_block(block.get("request"), "user")
        built = Message(conversation_id=conversation_id, role="user", content=request)
        for attachment in request_attachments:
            if not isinstance(attachment, dict):
                continue
            location = str(attachment.get("location") or "")
            attachment_type = str(attachment.get("type") or "")
            if attachment_type == "url" or location.startswith(("http://", "https://")):
                unsupported.append(tr("URL attachments are not imported; only file bytes travel"))
                continue
            name = Path(location).name
            payload = attachments.get(name)
            if payload is None:
                unsupported.append(
                    tr("attachment {name} missing from the archive", name=repr(name))
                )
                continue
            built.attachments.append(
                MessageAttachment(
                    filename=name or "attachment",
                    mime_type=_guess_mime(name or "attachment"),
                    data=payload,
                )
            )
            attachment_count += 1
        database.add_message(built)
        message_count += 1
        response, _ = _message_from_block(block.get("response"), "assistant")
        if response:
            database.add_message(
                Message(conversation_id=conversation_id, role="assistant", content=response)
            )
            message_count += 1
        model = block.get("model")
        if isinstance(model, dict):
            unsupported.append(
                tr(
                    "per-message model {model} kept as a note, not applied",
                    model=model.get("model_id") or model.get("provider_id") or "?",
                )
            )
        for key in ("temperature", "max_tokens", "top_p", "stream"):
            if key in block:
                unsupported.append(
                    tr("message setting {key} is not applied on import", key=repr(key))
                )
    return ImportReport(
        conversation_id=conversation_id,
        title=title,
        messages=message_count,
        attachments=attachment_count,
        unsupported=tuple(dict.fromkeys(unsupported)),
    )


def _guess_mime(name: str) -> str:
    suffix = Path(name).suffix.lower()
    return {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".pdf": "application/pdf",
        ".txt": "text/plain",
        ".md": "text/markdown",
    }.get(suffix, "application/octet-stream")


# ----- VoLlama JSON import -----

_VOLLAMA_ROLES = ("system", "user", "assistant", "tool")


def import_vollama(
    path_or_data: Any, database: Database, cancel: Any | None = None
) -> ImportReport:
    """Import a VoLlama JSON save as a new Chat conversation.

    ``path_or_data`` is a path to the save, the save's JSON text, or the
    already-parsed save. A save is either a JSON array of messages or an
    object with a ``messages`` array. Each message has a ``role`` in
    system/user/assistant/tool, a string-or-null ``content``, and may carry
    an ``extra`` or ``additional_kwargs`` object holding reasoning,
    ``tool_call_id``, ``name`` and ``tool_calls``.

    Everything is validated before anything is created, so unrelated JSON
    is refused and leaves no conversation behind. The title is the file
    stem. Leading system messages become the conversation's system prompt;
    with none, ``system_prompt_snapshot`` is left unset so the default
    prompt applies. Message order is kept.
    """
    title = tr("Imported VoLlama conversation")
    data: Any = path_or_data
    if isinstance(path_or_data, (str, os.PathLike)):
        candidate = Path(path_or_data)
        is_path = isinstance(path_or_data, os.PathLike) or (
            candidate.is_file() and not str(path_or_data).lstrip().startswith(("[", "{"))
        )
        if is_path:
            title = candidate.stem or title
            try:
                raw_text = candidate.read_text(encoding="utf-8")
            except OSError as exc:
                raise HistoryBackupError(
                    tr("The VoLlama save could not be read: {exc}", exc=exc)
                ) from None
            try:
                data = json.loads(raw_text)
            except ValueError:
                raise HistoryBackupError(tr("The VoLlama save is not valid JSON.")) from None
        else:
            try:
                data = json.loads(str(path_or_data))
            except ValueError:
                raise HistoryBackupError(tr("The VoLlama save is not valid JSON.")) from None
    elif isinstance(path_or_data, (bytes, bytearray)):
        try:
            data = json.loads(bytes(path_or_data).decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise HistoryBackupError(tr("The VoLlama save is not valid JSON.")) from None

    if isinstance(data, list):
        messages_data = data
    elif isinstance(data, dict) and isinstance(data.get("messages"), list):
        messages_data = data["messages"]
        if isinstance(data.get("title"), str) and data["title"]:
            # A parsed object handed in directly has no file stem to use.
            if not isinstance(path_or_data, (str, os.PathLike)):
                title = data["title"]
    else:
        raise HistoryBackupError(
            tr(
                "The VoLlama save could not be read: expected a JSON message list or an object containing one."
            )
        )

    # Validate everything before creating anything.
    parsed: list[tuple[str, str, dict[str, Any]]] = []
    for item in messages_data:
        if not isinstance(item, dict):
            raise HistoryBackupError(
                tr("The VoLlama save contains a message with an invalid role or content.")
            )
        role = item.get("role")
        content = item.get("content")
        if role not in _VOLLAMA_ROLES or not (content is None or isinstance(content, str)):
            raise HistoryBackupError(
                tr("The VoLlama save contains a message with an invalid role or content.")
            )
        extra: Any = {}
        for key in ("extra", "additional_kwargs"):
            if key in item and item[key] is not None and not isinstance(item[key], dict):
                raise HistoryBackupError(tr("The VoLlama save contains invalid message metadata."))
        raw_extra = item.get("extra")
        if isinstance(raw_extra, dict):
            extra = raw_extra
        elif isinstance(item.get("additional_kwargs"), dict):
            extra = item["additional_kwargs"]
        for key in ("reasoning", "tool_call_id", "name"):
            value = extra.get(key)
            if value is not None and not isinstance(value, str):
                raise HistoryBackupError(tr("The VoLlama save contains invalid message metadata."))
        tool_calls = extra.get("tool_calls")
        if tool_calls is not None:
            if not isinstance(tool_calls, list):
                raise HistoryBackupError(tr("The VoLlama save contains an invalid tool call list."))
            for call in tool_calls:
                function = call.get("function") if isinstance(call, dict) else None
                if (
                    not isinstance(call, dict)
                    or not isinstance(function, dict)
                    or not isinstance(call.get("id"), str)
                    or not call.get("id")
                    or not isinstance(function.get("name"), str)
                    or not function.get("name")
                ):
                    raise HistoryBackupError(tr("The VoLlama save contains an invalid tool call."))
                arguments = function.get("arguments")
                if arguments is not None and not isinstance(
                    arguments, (str, dict, list, int, float, bool)
                ):
                    raise HistoryBackupError(tr("The VoLlama save contains an invalid tool call."))
        parsed.append((str(role), content or "", dict(extra)))

    _check_cancelled(cancel)

    system_parts: list[str] = []
    index = 0
    while index < len(parsed) and parsed[index][0] == "system":
        system_parts.append(parsed[index][1])
        index += 1

    unsupported: list[str] = []
    for _role, _content, extra in parsed:
        if extra.get("reasoning"):
            unsupported.append(tr("reasoning is not carried over"))
        if extra.get("tool_calls"):
            unsupported.append(tr("tool calls are not carried over"))
        if extra.get("tool_call_id") or extra.get("name"):
            unsupported.append(tr("tool result names are not carried over"))

    if system_parts:
        conversation_id = database.create_conversation(
            Conversation(title=title, system_prompt_snapshot="\n\n".join(system_parts))
        )
    else:
        # Leave system_prompt_snapshot unset: the default prompt applies.
        conversation_id = database.create_conversation(Conversation(title=title))
    count = 0
    for role, content, _extra in parsed[index:]:
        _check_cancelled(cancel)
        database.add_message(Message(conversation_id=conversation_id, role=role, content=content))
        count += 1
    return ImportReport(
        conversation_id=conversation_id,
        title=title,
        messages=count,
        attachments=0,
        unsupported=tuple(dict.fromkeys(unsupported)),
    )


# ----- Interchange export/import -----


def export_interchange(conversation_id: int, database: Database) -> dict[str, Any]:
    """A versioned JSON snapshot of one conversation, for round trips."""
    conversation = database.get_conversation(conversation_id)
    if conversation is None:
        raise HistoryBackupError(tr("That conversation no longer exists."))
    messages = database.list_messages(conversation_id)
    return {
        "format": INTERCHANGE_FORMAT,
        "version": INTERCHANGE_VERSION,
        "title": conversation.title,
        "system_prompt": conversation.system_prompt_snapshot,
        "messages": [
            {
                "role": message.role,
                "content": message.content,
                "status": message.status,
                "attachments": [
                    {
                        "filename": attachment.filename,
                        "mime_type": attachment.mime_type,
                        "data_b64": base64.b64encode(attachment.data).decode("ascii"),
                    }
                    for attachment in message.attachments
                ],
            }
            for message in messages
        ],
    }


def import_interchange(
    data: dict[str, Any], database: Database, cancel: Any | None = None
) -> ImportReport:
    """Install an interchange snapshot as a new conversation."""
    if not isinstance(data, dict) or data.get("format") != INTERCHANGE_FORMAT:
        raise HistoryBackupError(tr("This file is not a BlindPilot interchange export."))
    if int(data.get("version") or 0) != INTERCHANGE_VERSION:
        raise HistoryBackupError(
            tr("Interchange version {version} is not supported.", version=repr(data.get("version")))
        )
    title = str(data.get("title") or tr("Imported conversation"))
    conversation_id = database.create_conversation(
        Conversation(
            title=title,
            system_prompt_snapshot=str(data.get("system_prompt") or ""),
        )
    )
    count = 0
    seen_attachments = 0
    for item in data.get("messages") or []:
        _check_cancelled(cancel)
        if not isinstance(item, dict):
            continue
        message = Message(
            conversation_id=conversation_id,
            role=str(item.get("role") or "user"),
            content=str(item.get("content") or ""),
            status=item["status"] if item.get("status") in MESSAGE_STATUSES else "",
        )
        for attachment in item.get("attachments") or []:
            if not isinstance(attachment, dict):
                continue
            try:
                payload = base64.b64decode(str(attachment.get("data_b64") or ""), validate=True)
            except ValueError:
                continue
            message.attachments.append(
                MessageAttachment(
                    filename=str(attachment.get("filename") or "attachment"),
                    mime_type=str(attachment.get("mime_type") or "application/octet-stream"),
                    data=payload,
                )
            )
            seen_attachments += 1
        database.add_message(message)
        count += 1
    return ImportReport(
        conversation_id=conversation_id,
        title=title,
        messages=count,
        attachments=seen_attachments,
        unsupported=(),
    )
