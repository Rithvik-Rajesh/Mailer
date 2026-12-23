"""SQLite-backed record of every email: the queue, the send history and the
duplicate guard all live in one table."""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from .models import ACTIVE_STATUSES, EmailRecord, Recipient, Status

SCHEMA = """
CREATE TABLE IF NOT EXISTS emails (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    email           TEXT NOT NULL,
    name            TEXT,
    company         TEXT,
    template        TEXT NOT NULL,
    campaign        TEXT,
    status          TEXT NOT NULL,
    attempts        INTEGER NOT NULL DEFAULT 0,
    subject         TEXT,
    message_id      TEXT,
    last_error      TEXT,
    extra           TEXT NOT NULL DEFAULT '{}',
    created_at      TEXT NOT NULL,
    next_attempt_at TEXT NOT NULL,
    sent_at         TEXT
);
CREATE INDEX IF NOT EXISTS idx_emails_email  ON emails(email);
CREATE INDEX IF NOT EXISTS idx_emails_status ON emails(status, next_attempt_at);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime | None) -> str | None:
    return dt.astimezone(timezone.utc).isoformat() if dt else None


def _dt(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s) if s else None


class Store:
    def __init__(self, path: Path):
        self.path = path
        # One connection for the life of the app, shared by the menu bar, the
        # worker and the dashboard, with a lock so only one uses it at a time.
        # Don't open one per query: SQLite 3.51.0-3.51.1 can deadlock when one
        # thread opens a database while another closes it, which froze the menu.
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, timeout=10, isolation_level=None, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        with self._conn() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            try:
                yield self._db
            except BaseException:
                if self._db.in_transaction:  # don't leave the shared connection mid-transaction
                    self._db.rollback()
                raise

    @staticmethod
    def _row(r: sqlite3.Row | None) -> EmailRecord | None:
        if r is None:
            return None
        return EmailRecord(
            id=r["id"], email=r["email"], name=r["name"], company=r["company"],
            template=r["template"], campaign=r["campaign"], status=Status(r["status"]),
            attempts=r["attempts"], subject=r["subject"], message_id=r["message_id"],
            last_error=r["last_error"], extra=json.loads(r["extra"] or "{}"),
            created_at=_dt(r["created_at"]), next_attempt_at=_dt(r["next_attempt_at"]),
            sent_at=_dt(r["sent_at"]),
        )

    # ---- queue ---------------------------------------------------------
    def insert(self, r: Recipient, template: str, campaign: str | None) -> EmailRecord:
        now = _iso(utcnow())
        with self._conn() as c:
            cur = c.execute(
                "INSERT INTO emails (email, name, company, template, campaign, status, extra,"
                " created_at, next_attempt_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (r.email, r.name, r.company, template, campaign, Status.QUEUED,
                 json.dumps(r.extra), now, now),
            )
            return self.get(cur.lastrowid)

    def find_active(self, email: str) -> EmailRecord | None:
        """Most recent queued/sending/sent record for this address, if any."""
        marks = ",".join("?" * len(ACTIVE_STATUSES))
        with self._conn() as c:
            r = c.execute(
                f"SELECT * FROM emails WHERE email = ? AND status IN ({marks})"
                " ORDER BY id DESC LIMIT 1",
                (email.lower(), *ACTIVE_STATUSES),
            ).fetchone()
        return self._row(r)

    def claim_next_due(self, now: datetime | None = None) -> EmailRecord | None:
        """Atomically move the oldest due queued email to `sending`."""
        now_s = _iso(now or utcnow())
        with self._conn() as c:
            c.execute("BEGIN IMMEDIATE")
            r = c.execute(
                "SELECT id FROM emails WHERE status = ? AND next_attempt_at <= ?"
                " ORDER BY next_attempt_at, id LIMIT 1",
                (Status.QUEUED, now_s),
            ).fetchone()
            if r is None:
                c.execute("COMMIT")
                return None
            c.execute("UPDATE emails SET status = ?, attempts = attempts + 1 WHERE id = ?",
                      (Status.SENDING, r["id"]))
            c.execute("COMMIT")
        return self.get(r["id"])

    def next_due_at(self) -> datetime | None:
        with self._conn() as c:
            r = c.execute("SELECT MIN(next_attempt_at) AS t FROM emails WHERE status = ?",
                          (Status.QUEUED,)).fetchone()
        return _dt(r["t"])

    def mark_sent(self, id: int, message_id: str | None, subject: str) -> None:
        with self._conn() as c:
            c.execute("UPDATE emails SET status=?, message_id=?, subject=?, sent_at=?, last_error=NULL"
                      " WHERE id=?", (Status.SENT, message_id, subject, _iso(utcnow()), id))

    def mark_retry(self, id: int, error: str, next_at: datetime) -> None:
        with self._conn() as c:
            c.execute("UPDATE emails SET status=?, last_error=?, next_attempt_at=? WHERE id=?",
                      (Status.QUEUED, error, _iso(next_at), id))

    def release(self, id: int, error: str) -> None:
        """Put a claimed email back in the queue without using up an attempt."""
        with self._conn() as c:
            c.execute("UPDATE emails SET status=?, attempts=MAX(attempts-1, 0), last_error=?,"
                      " next_attempt_at=? WHERE id=?",
                      (Status.QUEUED, error, _iso(utcnow()), id))

    def mark_failed(self, id: int, error: str) -> None:
        with self._conn() as c:
            c.execute("UPDATE emails SET status=?, last_error=? WHERE id=?",
                      (Status.FAILED, error, id))

    def cancel(self, id: int) -> bool:
        with self._conn() as c:
            cur = c.execute("UPDATE emails SET status=? WHERE id=? AND status=?",
                            (Status.CANCELLED, id, Status.QUEUED))
        return cur.rowcount > 0

    def requeue(self, id: int) -> bool:
        """Put a failed or cancelled email back in the queue."""
        with self._conn() as c:
            cur = c.execute(
                "UPDATE emails SET status=?, attempts=0, last_error=NULL, next_attempt_at=?"
                " WHERE id=? AND status IN (?,?)",
                (Status.QUEUED, _iso(utcnow()), id, Status.FAILED, Status.CANCELLED),
            )
        return cur.rowcount > 0

    def recover_interrupted(self) -> int:
        """Emails left in `sending` by a crash may or may not have gone out.
        Mark them failed instead of resending, so nobody gets two copies."""
        with self._conn() as c:
            cur = c.execute(
                "UPDATE emails SET status=?, last_error=? WHERE status=?",
                (Status.FAILED, "Interrupted while sending. Check your Gmail Sent folder before retrying.",
                 Status.SENDING),
            )
        return cur.rowcount

    # ---- reads ---------------------------------------------------------
    def get(self, id: int) -> EmailRecord | None:
        with self._conn() as c:
            return self._row(c.execute("SELECT * FROM emails WHERE id = ?", (id,)).fetchone())

    def list(self, status: Status | None = None, query: str | None = None,
             limit: int = 500) -> list[EmailRecord]:
        sql, args = "SELECT * FROM emails WHERE 1=1", []
        if status:
            sql += " AND status = ?"
            args.append(status)
        if query:
            sql += " AND (email LIKE ? OR name LIKE ? OR company LIKE ?)"
            args += [f"%{query}%"] * 3
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        with self._conn() as c:
            return [self._row(r) for r in c.execute(sql, args).fetchall()]

    def count(self, status: Status) -> int:
        with self._conn() as c:
            return c.execute("SELECT COUNT(*) FROM emails WHERE status = ?", (status,)).fetchone()[0]

    def count_sent_since(self, since: datetime) -> int:
        with self._conn() as c:
            return c.execute("SELECT COUNT(*) FROM emails WHERE status = ? AND sent_at >= ?",
                             (Status.SENT, _iso(since))).fetchone()[0]

    def last_sent_at(self) -> datetime | None:
        with self._conn() as c:
            r = c.execute("SELECT MAX(sent_at) FROM emails WHERE status = ?", (Status.SENT,)).fetchone()
        return _dt(r[0])

    # ---- small settings (e.g. paused) ----------------------------------
    def get_flag(self, key: str, default: str = "") -> str:
        with self._conn() as c:
            r = c.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        return r[0] if r else default

    def set_flag(self, key: str, value: str) -> None:
        with self._conn() as c:
            c.execute("INSERT INTO kv(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                      (key, value))
