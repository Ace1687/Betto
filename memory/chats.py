"""Conversation history that survives a restart.

Tasks and memories were already persisted; the conversation itself only ever
lived in a Python list, so closing the window lost it. This stores chats and
their messages the same way, in the same data directory.
"""

from datetime import datetime

from config import config
from db import Db


# Never edit a step once it has shipped: a database that already ran it will
# not run it again. A change to the schema is a new step at the end.
MIGRATIONS = [
    # 1 - the original schema. IF NOT EXISTS because databases created before
    # versioning already hold these tables and are still at version 0.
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
    """,
    # 2 - the sidebar lists conversations newest first on every refresh, and
    # that was a full scan plus a sort. Also clears out replies that an old
    # bug wrote against a conversation that had already been deleted.
    """
    CREATE INDEX IF NOT EXISTS idx_conversations_updated
        ON conversations(updated DESC);
    DELETE FROM messages
        WHERE conversation_id NOT IN (SELECT id FROM conversations);
    """,
]


def _like(text: str) -> str:
    """Escape a search term for LIKE, so % and _ mean themselves.

    Typing "100%" into the search box used to match every conversation: the
    percent sign was passed straight through as a wildcard.
    """
    return (
        text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    )


class ChatStore:
    def __init__(self):
        self.db = Db(config.data_dir / "chats.db")
        self.db.migrate(MIGRATIONS)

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
        # Together or not at all. As two separate commits, a crash between
        # them left a conversation in the sidebar with nothing in it.
        with self.db.transaction():
            self.db.write(
                "DELETE FROM messages WHERE conversation_id = ?", (conversation_id,)
            )
            self.db.write(
                "DELETE FROM conversations WHERE id = ?", (conversation_id,)
            )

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
        with self.db.transaction():
            message_id = self.db.write(
                "INSERT INTO messages (conversation_id, role, content, model, created) "
                "VALUES (?, ?, ?, ?, ?)",
                (conversation_id, role, content, model, now),
            )
            self.db.write(
                "UPDATE conversations SET updated = ? WHERE id = ?",
                (now, conversation_id),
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
        like = f"%{_like(query)}%"
        rows = self.db.query(
            "SELECT DISTINCT c.id, c.title, c.updated FROM conversations c "
            "JOIN messages m ON m.conversation_id = c.id "
            "WHERE m.content LIKE ? ESCAPE '\\' OR c.title LIKE ? ESCAPE '\\' "
            "ORDER BY c.updated DESC LIMIT ?",
            (like, like, limit),
        )
        return [dict(r) for r in rows]

    def title(self, conversation_id: int) -> str:
        row = self.db.one(
            "SELECT title FROM conversations WHERE id = ?", (conversation_id,)
        )
        return row["title"] if row else ""

    def export_markdown(self, conversation_id: int) -> str:
        """The conversation as a Markdown note, or "" if it has no messages."""
        rows = self.messages(conversation_id)
        if not rows:
            return ""
        title = self.title(conversation_id) or "Conversation"
        try:
            started = datetime.fromisoformat(rows[0]["created"]).strftime("%d %B %Y")
        except (TypeError, ValueError):
            started = ""
        lines = [f"# {title}", ""]
        lines.append(f"_A conversation with Betto{', ' + started if started else ''}._")
        for m in rows:
            if m["role"] == "user":
                who = "You"
            else:
                who = f"Betto ({m['model']})" if m.get("model") else "Betto"
            lines += ["", f"## {who}", "", m["content"].strip()]
        return "\n".join(lines) + "\n"
