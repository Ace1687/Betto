import sqlite3
from datetime import datetime
from config import config


class TaskManager:
    def __init__(self):
        config.data_dir.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(
            config.data_dir / "tasks.db", check_same_thread=False
        )
        self._init()

    def _init(self):
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS tasks (
                id           INTEGER PRIMARY KEY,
                title        TEXT NOT NULL,
                status       TEXT DEFAULT 'pending',
                priority     INTEGER DEFAULT 1,
                created      TEXT NOT NULL,
                completed    TEXT
            )
        """)
        self.conn.commit()

    def add(self, title: str, priority: int = 1) -> dict:
        cur = self.conn.execute(
            "INSERT INTO tasks (title, priority, created) VALUES (?, ?, ?)",
            (title.strip(), priority, datetime.now().isoformat()),
        )
        self.conn.commit()
        return {"id": cur.lastrowid, "title": title, "status": "pending"}

    def list(self, status: str = "pending") -> list[dict]:
        rows = self.conn.execute(
            "SELECT id, title, status, priority FROM tasks "
            "WHERE status = ? ORDER BY priority DESC, created",
            (status,),
        ).fetchall()
        return [{"id": r[0], "title": r[1], "status": r[2], "priority": r[3]} for r in rows]

    def complete(self, task_id: int):
        self.conn.execute(
            "UPDATE tasks SET status = 'done', completed = ? WHERE id = ?",
            (datetime.now().isoformat(), task_id),
        )
        self.conn.commit()

    def delete(self, task_id: int):
        self.conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        self.conn.commit()

    def all_pending(self) -> list[dict]:
        return self.list("pending")
