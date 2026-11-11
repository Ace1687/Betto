"""One SQLite connection per store, safe to use from more than one thread.

Every store passed `check_same_thread=False`, which removes sqlite3's *guard*
against cross-thread use but not the *hazard*: a `sqlite3.Connection` is not
safe for concurrent statements. In Betto that is not hypothetical — the worker
thread reads memories to build the system prompt while the UI thread refreshes
the sidebar off the same connection. Under load that raises
"Recursive use of cursors not allowed" or blocks until the busy timeout.

So: one re-entrant lock per connection, held across statement *and* commit, and
every store goes through here instead of holding a raw connection.
"""

import sqlite3
import threading
from pathlib import Path


class Db:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(path), check_same_thread=False, timeout=5.0)
        self.conn.row_factory = sqlite3.Row
        with self._lock:
            # WAL lets a reader and a writer coexist instead of blocking; the
            # busy timeout covers the moments they still can't.
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA busy_timeout=5000")

    # ── reads ────────────────────────────────────────────────────────────

    def query(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self.conn.execute(sql, args).fetchall()

    def one(self, sql: str, args: tuple = ()) -> sqlite3.Row | None:
        with self._lock:
            return self.conn.execute(sql, args).fetchone()

    def scalar(self, sql: str, args: tuple = (), default=0):
        row = self.one(sql, args)
        return row[0] if row is not None else default

    # ── writes ───────────────────────────────────────────────────────────

    def write(self, sql: str, args: tuple = ()) -> int:
        """Run one statement, commit, return lastrowid."""
        with self._lock:
            cur = self.conn.execute(sql, args)
            self.conn.commit()
            return cur.lastrowid

    def script(self, sql: str) -> None:
        with self._lock:
            self.conn.executescript(sql)
            self.conn.commit()

    def close(self) -> None:
        with self._lock:
            self.conn.close()
