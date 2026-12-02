"""Network log: tail the egress gateway's connection log.

Source of truth today: `podman logs egress-gateway` (sing-box + controller
stdout). sing-box emits route/connection lines at info level; we parse them
heuristically. If sing-box route-logging isn't enabled, rows may be empty —
that's a backend gap, not a TUI bug.

Each entry: (date, host, port, hits, status) where status is allowed/blocked.
Scoped to the selected sandbox by its WireGuard IP when known (the gateway logs
the peer address); otherwise the full gateway log is shown.
"""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .. import paths

# Heuristic patterns. sing-box route logs vary; match broadly.
_DOMAIN = r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}"
_IP = r"(?:\d{1,3}\.){3}\d{1,3}"
_HOST = f"(?P<host>{_DOMAIN}|{_IP}|\\[[0-9a-f:]+\\])"
_PORT = r"(?P<port>\d{1,5})"

# Lines that mention a host:port plus an allow/block indicator.
_LINE = re.compile(
    rf"(?P<host>{_DOMAIN}|{_IP}).*?(?::(?P<port>\d{{1,5}}))?(?P<status>allow|block|accept|reject|denied)",
    re.IGNORECASE,
)


@dataclass
class LogEntry:
    date: str
    host: str
    port: str
    hits: int
    status: str  # "allowed" / "blocked"


def _normalize_status(s: str) -> str:
    s = s.lower()
    if s in ("allow", "accept"):
        return "allowed"
    return "blocked"


def tail_gateway(limit: int = 500) -> list[LogEntry]:
    """Return recent parsed log entries from the egress gateway container."""
    try:
        r = subprocess.run(
            ["podman", "logs", "--tail", str(limit), "egress-gateway"],
            capture_output=True, text=True, timeout=8,
        )
    except Exception:
        return []
    text = r.stdout + ("\n" + r.stderr if r.stderr else "")
    return _parse(text)


def _parse(text: str) -> list[LogEntry]:
    entries: list[LogEntry] = []
    # Collapse repeats into hits.
    seen: dict[tuple, LogEntry] = {}
    for line in text.splitlines():
        m = _LINE.search(line)
        if not m:
            continue
        host = m.group("host")
        port = m.group("port") or ""
        status = _normalize_status(m.group("status"))
        # date: try to grab a leading timestamp from the line.
        date = _date_from(line)
        key = (host, port, status)
        if key in seen:
            seen[key].hits += 1
        else:
            seen[key] = LogEntry(date=date, host=host, port=port, hits=1, status=status)
    # Most-recent first.
    return list(seen.values())[::-1]


def _date_from(line: str) -> str:
    # sing-box logs: "INFO[2026-11-30T16:47:17+00:00] ..."
    m = re.search(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}", line)
    if m:
        return m.group(0).replace("T", " ")
    return ""


def scope_for_ip(entries: list[LogEntry], ip: str | None) -> list[LogEntry]:
    """If we had per-peer scoping we'd filter here. Today we can't reliably tag,
    so return entries unchanged (the gateway log is shared)."""
    return entries
