"""Conversation history that survives a restart.

Tasks and memories were already persisted; the conversation itself only ever
lived in a Python list, so closing the window lost it. This stores chats and
their messages the same way, in the same data directory.
"""

from datetime import datetime

from config import config
from db import Db


class ChatStore:
    def __init__(self):
        self.db = Db(config.data_dir / "chats.db")
        self.db.script(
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

    # ── conversations ────────────────────────────────────────────────────

    def create(self, title: str = "New chat") -> int:
        now = datetime.now().isoformat()
        return self.db.write(
            "INSERT INTO conversations (title, created, updated) VALUES (?, ?, ?)",
            (title, now, now),
        )

    def exists(self, conversation_id: int) -> bool:
        return self.db.one(
            "SELECT 1 FROM conversations WHERE id = ?", (conversation_id,)
        ) is not None

    def list(self, limit: int = 40) -> list[dict]:
        rows = self.db.query(
            "SELECT c.id, c.title, c.updated, "
            "  (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS n "
            "FROM conversations c ORDER BY c.updated DESC LIMIT ?",
            (limit,),
        )
        return [dict(r) for r in rows]

    def rename(self, conversation_id: int, title: str) -> None:
        self.db.write(
            "UPDATE conversations SET title = ? WHERE id = ?",
            (title[:80], conversation_id),
        )

    def delete(self, conversation_id: int) -> None:
        self.db.write(
            "DELETE FROM messages WHERE conversation_id = ?", (conversation_id,)
        )
        self.db.write("DELETE FROM conversations WHERE id = ?", (conversation_id,))

    def delete_empty(self, keep: int | None = None) -> None:
        """Drop chats that were opened but never used.

        `keep` spares one id — normally the conversation currently on screen.
        Without it, opening Betto and immediately pressing Ctrl+N deleted the
        row the window was still pointing at, and the next reply was written
        against a conversation_id that no longer existed, so it vanished from
        the sidebar.
        """
        sql = (
            "DELETE FROM conversations WHERE id NOT IN "
            "(SELECT DISTINCT conversation_id FROM messages)"
        )
        if keep is None:
            self.db.write(sql)
        else:
            self.db.write(sql + " AND id != ?", (keep,))

    # ── messages ─────────────────────────────────────────────────────────

    def add_message(
        self, conversation_id: int, role: str, content: str, model: str | None = None
    ) -> int:
        now = datetime.now().isoformat()
        message_id = self.db.write(
            "INSERT INTO messages (conversation_id, role, content, model, created) "
            "VALUES (?, ?, ?, ?, ?)",
            (conversation_id, role, content, model, now),
        )
        self.db.write(
            "UPDATE conversations SET updated = ? WHERE id = ?", (now, conversation_id)
        )
        return message_id

    def messages(self, conversation_id: int) -> list[dict]:
        rows = self.db.query(
            "SELECT id, role, content, model, created FROM messages "
            "WHERE conversation_id = ? ORDER BY id",
            (conversation_id,),
        )
        return [dict(r) for r in rows]

    def count_user_messages(self, conversation_id: int) -> int:
        """How many turns the user has taken, without loading them.

        The auto-title check ran on every send and pulled the entire
        conversation back out of SQLite to count one thing — on the UI thread.
        """
        return self.db.scalar(
            "SELECT COUNT(*) FROM messages WHERE conversation_id = ? AND role = 'user'",
            (conversation_id,),
        )

    def drop_last_assistant(self, conversation_id: int) -> None:
        """Remove the most recent assistant reply, for regenerate."""
        row = self.db.one(
            "SELECT id FROM messages WHERE conversation_id = ? AND role = 'assistant' "
            "ORDER BY id DESC LIMIT 1",
            (conversation_id,),
        )
        if row:
            self.db.write("DELETE FROM messages WHERE id = ?", (row["id"],))

    def search(self, query: str, limit: int = 20) -> list[dict]:
        rows = self.db.query(
            "SELECT DISTINCT c.id, c.title, c.updated FROM conversations c "
            "JOIN messages m ON m.conversation_id = c.id "
            "WHERE m.content LIKE ? OR c.title LIKE ? "
            "ORDER BY c.updated DESC LIMIT ?",
            (f"%{query}%", f"%{query}%", limit),
        )
        return [dict(r) for r in rows]
