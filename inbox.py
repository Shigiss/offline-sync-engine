"""An append-only SQLite inbox. Decisions are projections of the stored evidence."""

import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterator

from reconcile import Decision, Finish, utc


class Collision(ValueError):
    """An existing event ID or repair hold was reused with different evidence."""


def _key(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError("Use a nonempty ID without surrounding whitespace")
    return value


@contextmanager
def open_inbox(path: str | Path = ":memory:") -> Iterator["Inbox"]:
    db = sqlite3.connect(path, timeout=5)
    try:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS holds (
                repair TEXT PRIMARY KEY NOT NULL,
                held_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS reports (
                event TEXT PRIMARY KEY NOT NULL,
                repair TEXT NOT NULL,
                recorded_at TEXT NOT NULL,
                error_seconds INTEGER NOT NULL CHECK (error_seconds >= 0),
                received_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS by_repair ON reports(repair);
        """)
        yield Inbox(db)
    finally:
        db.close()


class Inbox:
    def __init__(self, db: sqlite3.Connection):
        self._db = db

    def hold(self, repair: str, held_at: datetime) -> bool:
        key, stamp = _key(repair), utc(held_at).isoformat()
        with self._db as db:
            inserted = db.execute(
                "INSERT INTO holds VALUES (?, ?) ON CONFLICT(repair) DO NOTHING",
                (key, stamp),
            )
            if inserted.rowcount:
                return True
            if db.execute("SELECT held_at FROM holds WHERE repair=?", (key,)).fetchone() != (stamp,):
                raise Collision("A different hold already exists for this repair")
            return False

    def report(self, event: str, repair: str, finish: Finish, received_at: datetime) -> bool:
        payload = (_key(repair), finish.recorded_at.isoformat(), finish.error_seconds)
        # Write first so competing connections cannot both pass a read-before-write check.
        with self._db as db:
            inserted = db.execute(
                "INSERT INTO reports VALUES (?, ?, ?, ?, ?) ON CONFLICT(event) DO NOTHING",
                (_key(event), *payload, utc(received_at).isoformat()),
            )
            if inserted.rowcount:
                return True
            previous = db.execute(
                "SELECT repair, recorded_at, error_seconds FROM reports WHERE event=?",
                (event,),
            ).fetchone()
            if previous != payload:
                raise Collision("Event ID reused with a different report")
            return False  # Exact retry. Preserve the first server receipt.

    def decide(self, repair: str) -> Decision:
        # One statement gives a consistent snapshot even when another device syncs.
        rows = self._db.execute("""
            SELECT h.held_at, r.recorded_at, r.error_seconds, MIN(r.received_at)
            FROM reports r LEFT JOIN holds h ON h.repair = r.repair
            WHERE r.repair = ?
            GROUP BY h.held_at, r.recorded_at, r.error_seconds
            LIMIT 2
        """, (_key(repair),)).fetchall()
        if not rows:
            return Decision.WAIT_REPORT
        if len(rows) > 1:
            return Decision.DISAGREEMENT
        held, recorded, seconds, received = rows[0]
        if held is None:
            return Decision.WAIT_HOLD
        finish = Finish(datetime.fromisoformat(recorded), seconds)
        return finish.compare(datetime.fromisoformat(held), datetime.fromisoformat(received))
