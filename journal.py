"""What Betto did, and where she did it.

Betto takes actions with consequences outside the conversation - a file on the
Desktop, a task in a database - and until now the only record was a sentence
in a reply that fell out of the context window a few turns later. Ask "where
did you put that script?" twenty minutes on and she genuinely did not know.

So every side effect is written here, and a short version of the most recent
entries goes into the system prompt each turn. Separate from `memory`, which
is facts *he* asked her to remember; this is her own record of her own doing.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from config import config
from db import Db

FILE = "file"
TASK = "task"
NOTE = "note"
FACT = "fact"


@dataclass
class Entry:
    id: int
    when: datetime
    kind: str
    summary: str
    path: str = ""

    @property
    def ago(self) -> str:
        delta = datetime.now() - self.when
        if delta < timedelta(minutes=1):
            return "just now"
        if delta < timedelta(hours=1):
            return f"{int(delta.total_seconds() // 60)}m ago"
        if delta < timedelta(days=1):
            return f"{int(delta.total_seconds() // 3600)}h ago"
        if delta < timedelta(days=7):
            return f"{delta.days}d ago"
        return self.when.strftime("%d %b")

    def line(self) -> str:
        where = f" at {self.path}" if self.path else ""
        return f"{self.ago}: {self.summary}{where}"


class Journal:
    def __init__(self):
        self.db = Db(config.data_dir / "journal.db")
        self.db.script(
            """
            CREATE TABLE IF NOT EXISTS actions (
                id       INTEGER PRIMARY KEY,
                when_    TEXT NOT NULL,
                kind     TEXT NOT NULL,
                summary  TEXT NOT NULL,
                path     TEXT DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS idx_actions_when ON actions(id DESC);
            """
        )

    def record(self, kind: str, summary: str, path: str = "") -> int:
        return self.db.write(
            "INSERT INTO actions (when_, kind, summary, path) VALUES (?, ?, ?, ?)",
            (datetime.now().isoformat(), kind, summary.strip(), str(path or "")),
        )

    def recent(self, limit: int = 12, kind: str | None = None) -> list[Entry]:
        if kind:
            rows = self.db.query(
                "SELECT * FROM actions WHERE kind = ? ORDER BY id DESC LIMIT ?",
                (kind, limit),
            )
        else:
            rows = self.db.query(
                "SELECT * FROM actions ORDER BY id DESC LIMIT ?", (limit,)
            )
        out = []
        for row in rows:
            try:
                when = datetime.fromisoformat(row["when_"])
            except ValueError:
                when = datetime.now()
            out.append(
                Entry(row["id"], when, row["kind"], row["summary"], row["path"] or "")
            )
        return out

    def search(self, query: str, limit: int = 8) -> list[Entry]:
        like = f"%{query}%"
        rows = self.db.query(
            "SELECT * FROM actions WHERE summary LIKE ? OR path LIKE ? "
            "ORDER BY id DESC LIMIT ?",
            (like, like, limit),
        )
        return [
            Entry(
                r["id"],
                datetime.fromisoformat(r["when_"]),
                r["kind"],
                r["summary"],
                r["path"] or "",
            )
            for r in rows
        ]

    # How many entries go into the prompt. Small on purpose: this competes
    # with the conversation itself for a 4096-token window, and five lines is
    # enough to answer "where did you put it" without crowding anything out.
    PROMPT_LIMIT = 5

    # Facts are deliberately left out of the briefing. They are already
    # retrieved by relevance from the memory store, and repeating them here
    # would put every fact he has ever saved into every prompt - which is the
    # exact behaviour the stopword-filtered search exists to avoid. The
    # briefing is for actions that happened *somewhere*: a file, a task.
    BRIEFED = (FILE, NOTE, TASK)

    def briefing(self, limit: int | None = None) -> str:
        """The block that goes into the system prompt, or "" if nothing yet."""
        entries = [
            e for e in self.recent((limit or self.PROMPT_LIMIT) * 3)
            if e.kind in self.BRIEFED
        ][: limit or self.PROMPT_LIMIT]
        if not entries:
            return ""
        lines = "\n".join("- " + e.line() for e in entries)
        return (
            "Things you have done recently, newest first. If he asks what you "
            "made or where something went, answer from this - it is your own "
            "record, not a guess:\n" + lines
        )

    def clear(self) -> None:
        self.db.write("DELETE FROM actions")
