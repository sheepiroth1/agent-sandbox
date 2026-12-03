"""Egress log controller — stubbed.

Implementation removed pending backend support: the egress gateway does not
emit a structured per-connection allowed/blocked log. `tail_gateway` returns
no entries until that is wired. See `implementation_plan.md` (M3).
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class LogEntry:
    date: str = ""
    host: str = ""
    port: str = ""
    hits: int = 0
    status: str = ""  # "allowed" | "blocked"


def tail_gateway(n: int = 500) -> list[LogEntry]:
    """No structured log source yet — returns [] until backend support lands."""
    return []
