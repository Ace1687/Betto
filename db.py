"""One SQLite connection per store, safe to use from more than one thread.

Every store passed `check_same_thread=False`, which removes sqlite3's *guard*
against cross-thread use but not the *hazard*: a `sqlite3.Connection` is not
safe for concurrent statements. In Betto that is not hypothetical — the worker
thread reads memories to build the system prompt while the UI thread refreshes
the sidebar off the same connection. Under load that raises
"Recursive use of cursors not allowed" or blocks until the busy timeout.

So: one re-entrant lock per connection, held across statement *and* commit, and
every store goes through here instead of holding a raw connection.

Schemas are versioned. Each store hands `migrate()` an ordered list of scripts
and the database records how many it has had, in SQLite's own `user_version`.
Before this every store ran `CREATE TABLE IF NOT EXISTS` on start, which can
create a table but can never change one - so the first schema anyone shipped
was the schema forever.
"""

import shutil
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path


class Db:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._lock = threading.RLock()
        # True while inside transaction(): the individual writes hold their
        # commit so the whole block lands at once.
        self._nested = False
        self.conn = sqlite3.connect(str(path), check_same_thread=False, timeout=5.0)
        self.conn.row_factory = sqlite3.Row
        with self._lock:
            # WAL lets a reader and a writer coexist instead of blocking; the
            # busy timeout covers the moments they still can't.
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA busy_timeout=5000")
            # Off by default in SQLite, per connection. Without it a FOREIGN
            # KEY clause is documentation.
            self.conn.execute("PRAGMA foreign_keys=ON")

    # ── schema ───────────────────────────────────────────────────────────

    @property
    def version(self) -> int:
        with self._lock:
            return self.conn.execute("PRAGMA user_version").fetchone()[0]

    def _has_tables(self) -> bool:
        return self.scalar(
            "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table'"
        ) > 0

    def _backup(self, version: int) -> None:
        """Copy the database aside before changing its shape.

        A migration that goes wrong on someone's only copy of their
        conversations is not recoverable from inside the app. This is.
        """
        try:
            folder = self.path.parent / "backups"
            folder.mkdir(exist_ok=True)
            target = folder / f"{self.path.stem}.v{version}{self.path.suffix}"
            if target.exists():
                return
            with self._lock:
                # Fold the write-ahead log back in so the copy is whole.
                self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            shutil.copy2(self.path, target)
        except (OSError, sqlite3.Error):
            # A failed backup must not stop the app starting. The migrations
            # are additive, so going ahead is the lesser risk.
            pass

    def migrate(self, steps: list[str]) -> int:
        """Bring the schema up to date. Returns how many steps were applied.

        `steps[0]` takes an empty database to version 1, `steps[1]` takes
        version 1 to 2, and so on. Each runs in a transaction together with
        the version bump, so a step either lands whole or not at all. Steps
        are never edited once released - a change is a new step.
        """
        current = self.version
        pending = steps[current:]
        if not pending:
            return 0
        if current > 0 or self._has_tables():
            self._backup(current)
        with self._lock:
            for offset, step in enumerate(pending, start=1):
                try:
                    self.conn.executescript(
                        "BEGIN;\n"
                        + step.rstrip().rstrip(";")
                        + f";\nPRAGMA user_version = {current + offset};\nCOMMIT;"
                    )
                except sqlite3.Error:
                    # executescript leaves the transaction open on failure.
                    if self.conn.in_transaction:
                        self.conn.execute("ROLLBACK")
                    raise
        return len(pending)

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
            if not self._nested:
                self.conn.commit()
            return cur.lastrowid

    def change(self, sql: str, args: tuple = ()) -> int:
        """Run an UPDATE or DELETE and return how many rows it touched.

        `write` returns lastrowid, which says nothing about whether an
        UPDATE found its row - so "task 99 marked done" was reported for
        tasks that did not exist.
        """
        with self._lock:
            cur = self.conn.execute(sql, args)
            if not self._nested:
                self.conn.commit()
            return cur.rowcount

    @contextmanager
    def transaction(self):
        """Several statements that land together or not at all."""
        with self._lock:
            if self._nested:
                yield self
                return
            self._nested = True
            try:
                yield self
                self.conn.commit()
            except BaseException:
                self.conn.rollback()
                raise
            finally:
                self._nested = False

    def script(self, sql: str) -> None:
        with self._lock:
            self.conn.executescript(sql)
            self.conn.commit()

    def close(self) -> None:
        with self._lock:
            self.conn.close()
