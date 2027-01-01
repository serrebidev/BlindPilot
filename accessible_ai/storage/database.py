from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from localization import tr

from accessible_ai.models import (
    Account,
    Conversation,
    ConversationSummary,
    Message,
    MessageAttachment,
    OpenRouterFeatures,
    Profile,
    USAGE_FIELDS,
)


SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    provider TEXT NOT NULL,
    base_url TEXT NOT NULL,
    models_endpoint TEXT NOT NULL,
    chat_endpoint TEXT NOT NULL,
    responses_endpoint TEXT NOT NULL,
    messages_endpoint TEXT NOT NULL,
    api_mode TEXT NOT NULL,
    default_model TEXT NOT NULL DEFAULT '',
    timeout_seconds REAL NOT NULL DEFAULT 120,
    streaming INTEGER NOT NULL DEFAULT 1,
    custom_headers_json TEXT NOT NULL DEFAULT '{}',
    custom_body_json TEXT NOT NULL DEFAULT '{}',
    is_default INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    system_prompt TEXT NOT NULL DEFAULT '',
    default_account_id INTEGER NULL REFERENCES accounts(id) ON DELETE SET NULL,
    default_model TEXT NOT NULL DEFAULT '',
    temperature REAL NULL,
    max_output_tokens INTEGER NULL,
    streaming INTEGER NULL,
    openrouter_json TEXT NOT NULL DEFAULT '{}',
    is_default INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    profile_id INTEGER NULL REFERENCES profiles(id) ON DELETE SET NULL,
    account_id INTEGER NULL REFERENCES accounts(id) ON DELETE SET NULL,
    model TEXT NOT NULL DEFAULT '',
    system_prompt_snapshot TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS messages_by_conversation ON messages(conversation_id);

CREATE TABLE IF NOT EXISTS message_attachments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    data BLOB NOT NULL
);

CREATE TABLE IF NOT EXISTS model_cache (
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    model_id TEXT NOT NULL,
    first_seen_at INTEGER NOT NULL DEFAULT 0,
    published_at INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (account_id, model_id)
);
"""


class Database:
    # Columns added to a table after it shipped, as {table: {column: clause}}.
    # CREATE TABLE IF NOT EXISTS leaves an existing table exactly as it is, so
    # a database made by an older release needs the new column added to it or
    # every read of that table fails.
    ADDED_COLUMNS: dict[str, dict[str, str]] = {
        "profiles": {
            "openrouter_json": "TEXT NOT NULL DEFAULT '{}'",
            "is_default": "INTEGER NOT NULL DEFAULT 0",
        },
        "conversations": {
            "pinned": "INTEGER NOT NULL DEFAULT 0",
            "compact_tokens": "INTEGER NOT NULL DEFAULT 0",
            "compact_messages": "INTEGER NOT NULL DEFAULT 0",
        },
        "accounts": {"is_default": "INTEGER NOT NULL DEFAULT 0"},
        # A pre-existing cached model has an unknown introduction date.  Zero
        # deliberately leaves it behind models first discovered after this
        # upgrade, rather than pretending every old model is brand new.
        "model_cache": {
            "first_seen_at": "INTEGER NOT NULL DEFAULT 0",
            "published_at": "INTEGER NOT NULL DEFAULT 0",
            "details_json": "TEXT NOT NULL DEFAULT '{}'",
        },
        # NULL is "not reported", or saved before this was kept.
        "messages": {
            "status": "TEXT NOT NULL DEFAULT ''",
            "reasoning": "TEXT NULL",
            "input_tokens": "INTEGER NULL",
            "output_tokens": "INTEGER NULL",
            "cached_tokens": "INTEGER NULL",
            "reasoning_tokens": "INTEGER NULL",
            "context_tokens": "INTEGER NULL",
            "context_window": "INTEGER NULL",
            "cost_usd": "REAL NULL",
            "elapsed_seconds": "REAL NULL",
        },
    }

    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.executescript(SCHEMA)
            self._add_missing_columns(conn)

    @classmethod
    def _add_missing_columns(cls, conn: sqlite3.Connection) -> None:
        """Bring an older database up to the current schema.

        Only ever adds a column, and only one that has a default or may be NULL, so it cannot
        lose anything: a profile saved before OpenRouter's tools existed opens
        with them all switched off, which is what it was doing anyway.
        """
        for table, columns in cls.ADDED_COLUMNS.items():
            existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
            for column, clause in columns.items():
                if column not in existing:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {clause}")

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def list_accounts(self) -> list[Account]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM accounts ORDER BY name COLLATE NOCASE").fetchall()
        return [self._account_from_row(row) for row in rows]

    def get_account(self, account_id: int) -> Account | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
        return self._account_from_row(row) if row else None

    def save_account(self, account: Account) -> int:
        values = (
            account.name.strip(),
            account.provider,
            account.base_url.strip().rstrip("/"),
            account.models_endpoint.strip(),
            account.chat_endpoint.strip(),
            account.responses_endpoint.strip(),
            account.messages_endpoint.strip(),
            account.api_mode,
            account.default_model.strip(),
            float(account.timeout_seconds),
            1 if account.streaming else 0,
            json.dumps(account.custom_headers, ensure_ascii=False),
            json.dumps(account.custom_body, ensure_ascii=False),
        )
        with self.connect() as conn:
            if account.id is None:
                cur = conn.execute(
                    """
                    INSERT INTO accounts (
                        name, provider, base_url, models_endpoint, chat_endpoint,
                        responses_endpoint, messages_endpoint, api_mode,
                        default_model, timeout_seconds, streaming,
                        custom_headers_json, custom_body_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    values,
                )
                account.id = int(cur.lastrowid)
            else:
                conn.execute(
                    """
                    UPDATE accounts SET
                        name = ?, provider = ?, base_url = ?, models_endpoint = ?,
                        chat_endpoint = ?, responses_endpoint = ?, messages_endpoint = ?,
                        api_mode = ?, default_model = ?, timeout_seconds = ?, streaming = ?,
                        custom_headers_json = ?, custom_body_json = ?
                    WHERE id = ?
                    """,
                    values + (account.id,),
                )
        return int(account.id)

    def delete_account(self, account_id: int) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,))

    def set_default_account(self, account_id: int | None) -> None:
        """Make this the account Chat mode starts on, or leave none marked.

        One statement clears whatever was marked before, so "the default" is a
        fact about the table rather than something every caller has to
        remember to tidy up after itself. None un-marks without marking
        another, which is what unticking the box means.
        """
        with self.connect() as conn:
            conn.execute("UPDATE accounts SET is_default = 0 WHERE is_default != 0")
            if account_id is not None:
                conn.execute("UPDATE accounts SET is_default = 1 WHERE id = ?", (account_id,))

    def default_account(self) -> Account | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM accounts WHERE is_default != 0 LIMIT 1").fetchone()
        return self._account_from_row(row) if row else None

    def _account_from_row(self, row: sqlite3.Row) -> Account:
        return Account(
            id=row["id"],
            name=row["name"],
            provider=row["provider"],
            base_url=row["base_url"],
            models_endpoint=row["models_endpoint"],
            chat_endpoint=row["chat_endpoint"],
            responses_endpoint=row["responses_endpoint"],
            messages_endpoint=row["messages_endpoint"],
            api_mode=row["api_mode"],
            default_model=row["default_model"],
            timeout_seconds=float(row["timeout_seconds"]),
            streaming=bool(row["streaming"]),
            custom_headers=self._json_column(row, "custom_headers_json"),
            custom_body=self._json_column(row, "custom_body_json"),
            is_default=self._flag_column(row, "is_default"),
        )

    def list_profiles(self) -> list[Profile]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM profiles ORDER BY name COLLATE NOCASE").fetchall()
        return [self._profile_from_row(row) for row in rows]

    def get_profile(self, profile_id: int) -> Profile | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM profiles WHERE id = ?", (profile_id,)).fetchone()
        return self._profile_from_row(row) if row else None

    def save_profile(self, profile: Profile) -> int:
        streaming_value = None if profile.streaming is None else (1 if profile.streaming else 0)
        values = (
            profile.name.strip(),
            profile.system_prompt,
            profile.default_account_id,
            profile.default_model.strip(),
            profile.temperature,
            profile.max_output_tokens,
            streaming_value,
            json.dumps(profile.openrouter.as_dict(), ensure_ascii=False),
        )
        with self.connect() as conn:
            if profile.id is None:
                cur = conn.execute(
                    """
                    INSERT INTO profiles (
                        name, system_prompt, default_account_id, default_model,
                        temperature, max_output_tokens, streaming, openrouter_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    values,
                )
                profile.id = int(cur.lastrowid)
            else:
                conn.execute(
                    """
                    UPDATE profiles SET
                        name = ?, system_prompt = ?, default_account_id = ?,
                        default_model = ?, temperature = ?, max_output_tokens = ?, streaming = ?,
                        openrouter_json = ?
                    WHERE id = ?
                    """,
                    values + (profile.id,),
                )
        return int(profile.id)

    def delete_profile(self, profile_id: int) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM profiles WHERE id = ?", (profile_id,))

    def set_default_profile(self, profile_id: int | None) -> None:
        """Make this the profile Chat mode starts on, or leave none marked."""
        with self.connect() as conn:
            conn.execute("UPDATE profiles SET is_default = 0 WHERE is_default != 0")
            if profile_id is not None:
                conn.execute("UPDATE profiles SET is_default = 1 WHERE id = ?", (profile_id,))

    def default_profile(self) -> Profile | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM profiles WHERE is_default != 0 LIMIT 1").fetchone()
        return self._profile_from_row(row) if row else None

    def _profile_from_row(self, row: sqlite3.Row) -> Profile:
        streaming_raw = row["streaming"]
        streaming = None if streaming_raw is None else bool(streaming_raw)
        return Profile(
            id=row["id"],
            name=row["name"],
            system_prompt=row["system_prompt"],
            default_account_id=row["default_account_id"],
            default_model=row["default_model"],
            temperature=row["temperature"],
            max_output_tokens=row["max_output_tokens"],
            streaming=streaming,
            openrouter=OpenRouterFeatures.from_dict(self._json_column(row, "openrouter_json")),
            is_default=self._flag_column(row, "is_default"),
        )

    @staticmethod
    def _flag_column(row: sqlite3.Row, name: str) -> bool:
        """Read a boolean column, tolerating a row that predates it.

        Same reasoning as `_json_column`: a row read back before the migration
        has run does not carry the column, and "no default is marked" is the
        right answer there rather than an exception.
        """
        try:
            return bool(row[name])
        except (IndexError, KeyError):
            return False

    @staticmethod
    def _json_column(row: sqlite3.Row, name: str) -> object:
        """Read a JSON column, tolerating both an old row and a damaged one.

        A row read back through an older connection may not carry the column at
        all, and a hand-edited one may not hold JSON. Neither is a reason a
        profile cannot be opened.
        """
        try:
            raw = row[name]
        except (IndexError, KeyError):
            return {}
        try:
            return json.loads(raw or "{}")
        except (TypeError, ValueError):
            return {}

    def create_conversation(self, conversation: Conversation) -> int:
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO conversations (
                    title, profile_id, account_id, model, system_prompt_snapshot, compact_tokens, compact_messages
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    conversation.title,
                    conversation.profile_id,
                    conversation.account_id,
                    conversation.model,
                    conversation.system_prompt_snapshot,
                    conversation.compact_tokens,
                    conversation.compact_messages,
                ),
            )
            conversation.id = int(cur.lastrowid)
        return int(conversation.id)

    def add_message(self, message: Message) -> int:
        if message.conversation_id is None:
            raise ValueError("conversation_id is required")
        with self.connect() as conn:
            cur = conn.execute(
                f"INSERT INTO messages (conversation_id, role, content, status, reasoning, "
                f"{', '.join(USAGE_FIELDS)}) VALUES (?, ?, ?, ?, ?{', ?' * len(USAGE_FIELDS)})",
                (
                    message.conversation_id,
                    message.role,
                    message.content,
                    message.status,
                    message.reasoning or None,
                    *(message.usage.get(name) for name in USAGE_FIELDS),
                ),
            )
            message.id = int(cur.lastrowid)
            conn.executemany(
                "INSERT INTO message_attachments (message_id, filename, mime_type, data) VALUES (?, ?, ?, ?)",
                [
                    (message.id, attachment.filename, attachment.mime_type, attachment.data)
                    for attachment in message.attachments
                ],
            )
            conn.execute(
                "UPDATE conversations SET updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (message.conversation_id,),
            )
        return int(message.id)

    def delete_message(self, conversation_id: int, message_id: int, *, following: bool) -> None:
        with self.connect() as conn:
            deleted = conn.execute(
                "DELETE FROM messages WHERE conversation_id = ? AND id = ?",
                (conversation_id, message_id),
            )
            if not deleted.rowcount:
                raise ValueError(tr("The selected message no longer exists."))
            if following:
                conn.execute(
                    "DELETE FROM messages WHERE conversation_id = ? AND id > ?",
                    (conversation_id, message_id),
                )
            conn.execute(
                "UPDATE conversations SET updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (conversation_id,),
            )

    def update_message_content(self, message_id: int, content: str) -> None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT conversation_id FROM messages WHERE id = ?", (message_id,)
            ).fetchone()
            if row is None:
                raise ValueError(tr("Message {message_id} does not exist", message_id=message_id))
            conn.execute("UPDATE messages SET content = ? WHERE id = ?", (content, message_id))
            conn.execute(
                "UPDATE conversations SET updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (row["conversation_id"],),
            )

    def replace_answer(
        self, message_id: int, content: str, reasoning: str, usage: dict[str, Any]
    ) -> None:
        """Put a regenerated answer, with its own thinking and usage, over the old one."""
        self.update_message_content(message_id, content)
        with self.connect() as conn:
            conn.execute(
                f"UPDATE messages SET status = '', reasoning = ?, "
                f"{', '.join(f'{name} = ?' for name in USAGE_FIELDS)} WHERE id = ?",
                (reasoning or None, *(usage.get(name) for name in USAGE_FIELDS), message_id),
            )

    def list_conversations(self) -> list[ConversationSummary]:
        """Every conversation on this machine, most recently touched first.

        Conversations were written and never read: the table has been filled
        since Chat mode shipped and nothing could open one again. The joins are
        left ones on purpose -- a conversation outlives the profile or account
        it was started on, and losing either must not lose the conversation.
        """
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT c.id, c.title, c.updated_at, c.model, c.pinned,
                       p.name AS profile_name, a.name AS account_name,
                       (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id)
                           AS message_count
                FROM conversations c
                LEFT JOIN profiles p ON p.id = c.profile_id
                LEFT JOIN accounts a ON a.id = c.account_id
                ORDER BY c.pinned DESC, c.updated_at DESC, c.id DESC
                """
            ).fetchall()
        return [
            ConversationSummary(
                id=int(row["id"]),
                title=row["title"] or "",
                updated_at=row["updated_at"] or "",
                pinned=bool(row["pinned"]),
                message_count=int(row["message_count"] or 0),
                profile_name=row["profile_name"] or "",
                account_name=row["account_name"] or "",
                model=row["model"] or "",
            )
            for row in rows
        ]

    def rename_conversation(self, conversation_id: int, title: str) -> None:
        if not title.strip():
            raise ValueError(tr("Enter a conversation name."))
        with self.connect() as conn:
            conn.execute(
                "UPDATE conversations SET title = ? WHERE id = ?", (title.strip(), conversation_id)
            )

    def retitle_conversation(self, conversation_id: int, old: str, new: str) -> bool:
        """Rename it only while it still has the title it was given at first."""
        with self.connect() as conn:
            changed = conn.execute(
                "UPDATE conversations SET title = ? WHERE id = ? AND title = ?",
                (new, conversation_id, old),
            )
        return bool(changed.rowcount)

    def pin_conversation(self, conversation_id: int, pinned: bool) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE conversations SET pinned = ? WHERE id = ?", (pinned, conversation_id)
            )

    def set_compaction(self, conversation_id: int, tokens: int, messages: bool) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE conversations SET compact_tokens = ?, compact_messages = ? WHERE id = ?",
                (tokens, messages, conversation_id),
            )

    def get_conversation(self, conversation_id: int) -> Conversation | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM conversations WHERE id = ?", (conversation_id,)
            ).fetchone()
        if row is None:
            return None
        return Conversation(
            id=row["id"],
            title=row["title"],
            profile_id=row["profile_id"],
            account_id=row["account_id"],
            model=row["model"],
            system_prompt_snapshot=row["system_prompt_snapshot"],
            compact_tokens=row["compact_tokens"],
            compact_messages=bool(row["compact_messages"]),
        )

    def branch_conversation(
        self, conversation_id: int, through_message_id: int | None, title: str
    ) -> int:
        """Copy a saved prefix in one transaction; never change the source."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            source = conn.execute(
                "SELECT * FROM conversations WHERE id = ?", (conversation_id,)
            ).fetchone()
            if source is None:
                raise ValueError(tr("The source conversation no longer exists."))
            if (
                through_message_id is not None
                and conn.execute(
                    "SELECT 1 FROM messages WHERE conversation_id = ? AND id = ?",
                    (conversation_id, through_message_id),
                ).fetchone()
                is None
            ):
                raise ValueError(tr("That message does not belong to this conversation."))
            result = conn.execute(
                "INSERT INTO conversations (title, profile_id, account_id, model, system_prompt_snapshot) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    title,
                    source["profile_id"],
                    source["account_id"],
                    source["model"],
                    source["system_prompt_snapshot"],
                ),
            )
            new_id = int(result.lastrowid)
            if through_message_id is not None:
                messages = conn.execute(
                    "SELECT id FROM messages WHERE conversation_id = ? AND id <= ? ORDER BY id",
                    (conversation_id, through_message_id),
                ).fetchall()
                kept = ", ".join(("reasoning", *USAGE_FIELDS))
                for message in messages:
                    copied = conn.execute(
                        f"INSERT INTO messages (conversation_id, role, content, created_at, status, {kept}) "
                        f"SELECT ?, role, content, created_at, status, {kept} FROM messages WHERE id = ?",
                        (new_id, message["id"]),
                    )
                    conn.execute(
                        "INSERT INTO message_attachments (message_id, filename, mime_type, data) "
                        "SELECT ?, filename, mime_type, data FROM message_attachments WHERE message_id = ?",
                        (copied.lastrowid, message["id"]),
                    )
        return new_id

    def compact_conversation(
        self, conversation_id: int, keep_last_n: int, summary: str, title: str
    ) -> int:
        """New conversation: summary snapshot plus the newest messages only.

        The source conversation is never changed. Returns the new id.
        """
        if keep_last_n < 0:
            raise ValueError("keep_last_n must not be negative.")
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            source = conn.execute(
                "SELECT * FROM conversations WHERE id = ?", (conversation_id,)
            ).fetchone()
            if source is None:
                raise ValueError(tr("The source conversation no longer exists."))
            # The instructions stay in force, and so does an earlier summary:
            # the new one is made from the messages alone.
            prompt, summary = source["system_prompt_snapshot"] or "", summary.strip()
            if prompt.strip() and summary:
                prompt = f"{prompt}\n\nSummary of the conversation so far:\n{summary}"
            result = conn.execute(
                "INSERT INTO conversations (title, profile_id, account_id, model, system_prompt_snapshot, compact_tokens, compact_messages) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    title,
                    source["profile_id"],
                    source["account_id"],
                    source["model"],
                    prompt if prompt.strip() else summary,
                    source["compact_tokens"],
                    source["compact_messages"],
                ),
            )
            new_id = int(result.lastrowid)
            if keep_last_n > 0:
                messages = conn.execute(
                    "SELECT id FROM messages WHERE conversation_id = ? ORDER BY id DESC LIMIT ?",
                    (conversation_id, keep_last_n),
                ).fetchall()
            else:
                messages = []
            for message in reversed(messages):
                copied = conn.execute(
                    # Not the usage: it describes the longer conversation left behind.
                    "INSERT INTO messages (conversation_id, role, content, created_at, status, reasoning) "
                    "SELECT ?, role, content, created_at, status, reasoning FROM messages WHERE id = ?",
                    (new_id, message["id"]),
                )
                conn.execute(
                    "INSERT INTO message_attachments (message_id, filename, mime_type, data) "
                    "SELECT ?, filename, mime_type, data FROM message_attachments WHERE message_id = ?",
                    (copied.lastrowid, message["id"]),
                )
        return new_id

    def delete_conversation(self, conversation_id: int) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))

    def delete_all_conversations(self) -> int:
        """Delete every conversation, and with them their messages and
        attachments (both cascade). Returns how many conversations went."""
        with self.connect() as conn:
            return conn.execute("DELETE FROM conversations").rowcount

    def last_message(self, conversation_id: int) -> Message | None:
        """The newest message alone, without its attachments.

        For asking whose turn it was. `list_messages` loads every attachment
        blob in the conversation, which is far more than that question needs.
        """
        with self.connect() as conn:
            row = conn.execute(
                "SELECT id, conversation_id, role, content FROM messages "
                "WHERE conversation_id = ? ORDER BY id DESC LIMIT 1",
                (conversation_id,),
            ).fetchone()
        if row is None:
            return None
        return Message(
            id=row["id"],
            conversation_id=row["conversation_id"],
            role=row["role"],
            content=row["content"],
        )

    def list_messages(
        self, conversation_id: int, *, include_attachments: bool = True
    ) -> list[Message]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT *, strftime('%s', created_at) AS stamp FROM messages WHERE conversation_id = ? ORDER BY id",
                (conversation_id,),
            ).fetchall()
        messages = [
            Message(
                id=row["id"],
                conversation_id=row["conversation_id"],
                role=row["role"],
                content=row["content"],
                timestamp=float(row["stamp"] or 0),
                status=row["status"],
                reasoning=row["reasoning"] or "",
                usage={name: row[name] for name in USAGE_FIELDS if row[name] is not None},
            )
            for row in rows
        ]
        if not messages or not include_attachments:
            return messages

        message_ids = [int(message.id) for message in messages if message.id is not None]
        placeholders = ",".join("?" for _ in message_ids)
        with self.connect() as conn:
            attachment_rows = conn.execute(
                f"SELECT * FROM message_attachments WHERE message_id IN ({placeholders}) ORDER BY id",
                message_ids,
            ).fetchall()
        by_message: dict[int, list[MessageAttachment]] = {
            message_id: [] for message_id in message_ids
        }
        for row in attachment_rows:
            by_message[int(row["message_id"])].append(
                MessageAttachment(
                    id=row["id"],
                    message_id=row["message_id"],
                    filename=row["filename"],
                    mime_type=row["mime_type"],
                    data=bytes(row["data"]),
                )
            )
        for message in messages:
            if message.id is not None:
                message.attachments = by_message[int(message.id)]
        return messages

    def replace_model_cache(
        self,
        account_id: int,
        model_ids: list[str],
        published_at: dict[str, int] | None = None,
        details: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        """Refresh one catalog and retain provider publication dates when known."""
        unique_models = sorted({m.strip() for m in model_ids if m.strip()}, key=str.casefold)
        published_at = published_at or {}
        with self.connect() as conn:
            if unique_models:
                placeholders = ", ".join("?" for _ in unique_models)
                conn.execute(
                    f"DELETE FROM model_cache WHERE account_id = ? "
                    f"AND model_id NOT IN ({placeholders})",
                    (account_id, *unique_models),
                )
            else:
                conn.execute("DELETE FROM model_cache WHERE account_id = ?", (account_id,))
            conn.executemany(
                "INSERT INTO model_cache (account_id, model_id, first_seen_at, published_at) "
                "VALUES (?, ?, unixepoch(), ?) ON CONFLICT(account_id, model_id) "
                "DO UPDATE SET published_at = excluded.published_at "
                "WHERE excluded.published_at > 0",
                [
                    (account_id, model_id, int(published_at.get(model_id, 0)))
                    for model_id in unique_models
                ],
            )

            conn.executemany(
                "UPDATE model_cache SET details_json = ? WHERE account_id = ? AND model_id = ?",
                [
                    (json.dumps((details or {}).get(model_id, {})), account_id, model_id)
                    for model_id in unique_models
                ],
            )

    def model_catalog(self, account_id: int) -> dict[str, dict[str, Any]]:
        """Read the whole picker in one query, including on large accounts."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT model_id, details_json FROM model_cache WHERE account_id = ?", (account_id,)
            ).fetchall()
        return {row["model_id"]: self._json_column(row, "details_json") for row in rows}

    def get_model_details(self, account_id: int, model_id: str) -> dict[str, Any]:
        """What the provider's list said about one model; {} when nothing is known."""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT details_json FROM model_cache WHERE account_id = ? AND model_id = ?",
                (account_id, model_id),
            ).fetchone()
        details = self._json_column(row, "details_json") if row else {}
        return details if isinstance(details, dict) else {}

    def get_cached_models(self, account_id: int, order: str = "name_ascending") -> list[str]:
        ordering = {
            "newest": "published_at DESC, first_seen_at DESC, model_id COLLATE NOCASE",
            "oldest": "published_at ASC, first_seen_at ASC, model_id COLLATE NOCASE",
            "name_ascending": "model_id COLLATE NOCASE ASC",
            "name_descending": "model_id COLLATE NOCASE DESC",
        }.get(order, "model_id COLLATE NOCASE ASC")
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT model_id FROM model_cache WHERE account_id = ? ORDER BY {ordering}",
                (account_id,),
            ).fetchall()
        return [row["model_id"] for row in rows]
