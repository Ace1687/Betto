from datetime import datetime

from config import config
from db import Db


class TaskManager:
    def __init__(self):
        self.db = Db(config.data_dir / "tasks.db")
        self.db.script(
            """
            CREATE TABLE IF NOT EXISTS tasks (
                id           INTEGER PRIMARY KEY,
                title        TEXT NOT NULL,
                status       TEXT DEFAULT 'pending',
                priority     INTEGER DEFAULT 1,
                created      TEXT NOT NULL,
                completed    TEXT
            );
            """
        )

    def add(self, title: str, priority: int = 1) -> dict:
        title = title.strip()
        task_id = self.db.write(
            "INSERT INTO tasks (title, priority, created) VALUES (?, ?, ?)",
            (title, priority, datetime.now().isoformat()),
        )
        # Return the title as stored, not as passed in: the two differed by the
        # strip(), so the confirmation message and the sidebar disagreed.
        return {"id": task_id, "title": title, "status": "pending"}

    def list(self, status: str = "pending") -> list[dict]:
        rows = self.db.query(
            "SELECT id, title, status, priority FROM tasks "
            "WHERE status = ? ORDER BY priority DESC, created",
            (status,),
        )
        return [dict(r) for r in rows]

    def complete(self, task_id: int) -> None:
        self.db.write(
            "UPDATE tasks SET status = 'done', completed = ? WHERE id = ?",
            (datetime.now().isoformat(), task_id),
        )

    def delete(self, task_id: int) -> None:
        self.db.write("DELETE FROM tasks WHERE id = ?", (task_id,))

    def all_pending(self) -> list[dict]:
        return self.list("pending")
