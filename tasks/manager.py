from datetime import datetime

from config import config
from db import Db


MIGRATIONS = [
    # 1 - the original schema, tolerant of databases that predate versioning.
    """
    CREATE TABLE IF NOT EXISTS tasks (
        id           INTEGER PRIMARY KEY,
        title        TEXT NOT NULL,
        status       TEXT DEFAULT 'pending',
        priority     INTEGER DEFAULT 1,
        created      TEXT NOT NULL,
        completed    TEXT
    );
    """,
    # 2 - every list is "pending, by priority". Done tasks are kept, so
    # without this the query walks further through history every week.
    """
    CREATE INDEX IF NOT EXISTS idx_tasks_status
        ON tasks(status, priority DESC, created);
    """,
]


class TaskManager:
    def __init__(self):
        self.db = Db(config.data_dir / "tasks.db")
        self.db.migrate(MIGRATIONS)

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

    def get(self, task_id: int) -> dict | None:
        row = self.db.one(
            "SELECT id, title, status, priority FROM tasks WHERE id = ?", (task_id,)
        )
        return dict(row) if row else None

    def complete(self, task_id: int) -> bool:
        """Mark a pending task done. False if there was nothing to mark.

        These used to return nothing, so the engine reported "Task 99 marked
        done" whether or not there was a task 99.
        """
        return self.db.change(
            "UPDATE tasks SET status = 'done', completed = ? "
            "WHERE id = ? AND status = 'pending'",
            (datetime.now().isoformat(), task_id),
        ) > 0

    def delete(self, task_id: int) -> bool:
        return self.db.change("DELETE FROM tasks WHERE id = ?", (task_id,)) > 0
