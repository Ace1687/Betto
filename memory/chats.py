"""Conversation history that survives a restart.

Tasks and memories were already persisted; the conversation itself only ever
lived in a Python list, so closing the window lost it. This stores chats and
their messages the same way, in the same data directory.
"""

import sqlite3
from datetime import datetime

from config import config


class ChatStore:
    def __init__(self):
        config.data_dir.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(
            config.data_dir / "chats.db", check_same_thread=False
        )
        self.conn.row_factory = sqlite3.Row
        self._init()

    def _init(self):
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS conversations (
                id       INTEGER PRIMARY KEY,
                title    TEXT NOT NULL DEFAULT 'New chat',
                created  TEXT NOT NULL,
                updated  TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS messages (
                id               INTEGER PRIMARY KEY,
                conversation_id  INTEGER NOT NULL,
                role             TEXT NOT NULL,
                content          TEXT NOT NULL,
                model            TEXT,
                created          TEXT NOT NULL,
                FOREIGN KEY (conversation_id) REFERENCES conversations(id)
            );
            CREATE INDEX IF NOT EXISTS idx_messages_conv
                ON messages(conversation_id, id);
            """
        )
        self.conn.commit()

    # ── conversations ────────────────────────────────────────────────────

    def create(self, title: str = "New chat") -> int:
        now = datetime.now().isoformat()
        cur = self.conn.execute(
            "INSERT INTO conversations (title, created, updated) VALUES (?, ?, ?)",
            (title, now, now),
        )
        self.conn.commit()
        return cur.lastrowid

    def list(self, limit: int = 40) -> list[dict]:
        rows = self.conn.execute(
            "SELECT c.id, c.title, c.updated, "
            "  (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS n "
            "FROM conversations c ORDER BY c.updated DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    def rename(self, conversation_id: int, title: str) -> None:
        self.conn.execute(
            "UPDATE conversations SET title = ? WHERE id = ?",
            (title[:80], conversation_id),
        )
        self.conn.commit()

    def delete(self, conversation_id: int) -> None:
        self.conn.execute(
            "DELETE FROM messages WHERE conversation_id = ?", (conversation_id,)
        )
        self.conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))
        self.conn.commit()

    def delete_empty(self) -> None:
        """Drop chats that were opened but never used."""
        self.conn.execute(
            "DELETE FROM conversations WHERE id NOT IN "
            "(SELECT DISTINCT conversation_id FROM messages)"
        )
        self.conn.commit()

    # ── messages ─────────────────────────────────────────────────────────

    def add_message(
        self, conversation_id: int, role: str, content: str, model: str | None = None
    ) -> int:
        now = datetime.now().isoformat()
        cur = self.conn.execute(
            "INSERT INTO messages (conversation_id, role, content, model, created) "
            "VALUES (?, ?, ?, ?, ?)",
            (conversation_id, role, content, model, now),
        )
        self.conn.execute(
            "UPDATE conversations SET updated = ? WHERE id = ?", (now, conversation_id)
        )
        self.conn.commit()
        return cur.lastrowid

    def messages(self, conversation_id: int) -> list[dict]:
        rows = self.conn.execute(
            "SELECT id, role, content, model, created FROM messages "
            "WHERE conversation_id = ? ORDER BY id",
            (conversation_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def drop_last_assistant(self, conversation_id: int) -> None:
        """Remove the most recent assistant reply, for regenerate."""
        row = self.conn.execute(
            "SELECT id FROM messages WHERE conversation_id = ? AND role = 'assistant' "
            "ORDER BY id DESC LIMIT 1",
            (conversation_id,),
        ).fetchone()
        if row:
            self.conn.execute("DELETE FROM messages WHERE id = ?", (row["id"],))
            self.conn.commit()

    def search(self, query: str, limit: int = 20) -> list[dict]:
        rows = self.conn.execute(
            "SELECT DISTINCT c.id, c.title, c.updated FROM conversations c "
            "JOIN messages m ON m.conversation_id = c.id "
            "WHERE m.content LIKE ? OR c.title LIKE ? "
            "ORDER BY c.updated DESC LIMIT ?",
            (f"%{query}%", f"%{query}%", limit),
        ).fetchall()
        return [dict(r) for r in rows]
