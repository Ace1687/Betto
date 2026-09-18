import sqlite3
import json
from datetime import datetime
from config import config


class MemoryStore:
    def __init__(self):
        config.data_dir.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(
            config.data_dir / "memory.db", check_same_thread=False
        )
        self._init()

    def _init(self):
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS memories (
                id       INTEGER PRIMARY KEY,
                content  TEXT NOT NULL,
                tags     TEXT DEFAULT '[]',
                created  TEXT NOT NULL
            )
        """)
        self.conn.commit()

    def save(self, content: str, tags: list[str] | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO memories (content, tags, created) VALUES (?, ?, ?)",
            (content, json.dumps(tags or []), datetime.now().isoformat()),
        )
        self.conn.commit()
        return cur.lastrowid

    def search(self, query: str, limit: int = 5) -> list[dict]:
        words = [w for w in query.lower().split() if len(w) > 2]
        rows = self.conn.execute(
            "SELECT id, content, created FROM memories ORDER BY created DESC LIMIT 200"
        ).fetchall()
        scored = []
        for row in rows:
            score = sum(1 for w in words if w in row[1].lower())
            if score:
                scored.append({"id": row[0], "content": row[1], "score": score})
        scored.sort(key=lambda x: x["score"], reverse=True)
        return scored[:limit]

    def recent(self, limit: int = 10) -> list[dict]:
        rows = self.conn.execute(
            "SELECT id, content, created FROM memories ORDER BY created DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [{"id": r[0], "content": r[1], "created": r[2]} for r in rows]

    def delete(self, memory_id: int):
        self.conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
        self.conn.commit()
