"""Network log queries (read-only) on the gateway's netlog.db.

The database is written by egress/gateway/scripts/netlog.py in the gateway
(see network_log_plan.md): one event per connection, UDP flow or blocked
lookup, per project, kept NETLOG_RETENTION_DAYS (default 3). The TUI only
reads it; opening it read-only never blocks the writer (SQLite WAL).
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from .. import paths

# status in the database -> label shown
STATUS_LABEL = {"allowed": "allowed", "blocked": "blocked", "blocked_name": "blocked (name)"}

# Overridable by tests.
DB_FILE: Path | None = None


def db_file() -> Path:
    return DB_FILE or paths.gateway_dir() / "logs" / "netlog.db"


@dataclass
class LogEntry:
    last: int            # unix ms of the latest event
    host: str
    port: int | None     # None: blocked at DNS (the client never connected)
    proto: str | None    # tcp | udp; None: blocked at DNS
    hits: int
    status: str          # allowed | blocked | blocked_name

    @property
    def status_label(self) -> str:
        return STATUS_LABEL.get(self.status, self.status)


def _connect():
    path = db_file()
    if not path.is_file():
        return None
    try:
        return sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2)
    except sqlite3.Error:
        return None


def entries(project: str) -> list[LogEntry] | None:
    """One entry per (host, port, protocol, status) of `project`, newest first.
    None when there is no network log yet (gateway never started with it)."""
    db = _connect()
    if db is None:
        return None
    try:
        rows = db.execute(
            "SELECT MAX(ts), host, port, proto, COUNT(*), status FROM events WHERE project = ? "
            "GROUP BY host, port, proto, status ORDER BY MAX(ts) DESC", (project,)).fetchall()
    except sqlite3.Error:
        return None
    finally:
        db.close()
    return [LogEntry(*r) for r in rows]


def counts_since(project: str, since_ms: int) -> dict[str, int]:
    """Events of `project` after `since_ms`, by status (the "new" ones)."""
    db = _connect()
    if db is None:
        return {}
    try:
        rows = db.execute("SELECT status, COUNT(*) FROM events WHERE project = ? AND ts > ? "
                          "GROUP BY status", (project, since_ms)).fetchall()
    except sqlite3.Error:
        return {}
    finally:
        db.close()
    return dict(rows)
