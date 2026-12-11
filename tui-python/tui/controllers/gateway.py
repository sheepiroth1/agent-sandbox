"""Problems the egress gateway reports (read-only).

The gateway's controller (egress/gateway/scripts/controller.py) writes, in the
gateway's log folder:
- gateway_status.json: the projects it blocked (their sandboxes are cut off)
  and why it stopped itself, each with the problems and the next step to take;
- controller.log: every policy update, retry and failure, with the details.

The TUI shows the first in the gateway status (top right), the sandbox list
and the gateway popup (`g`), and the second in the gateway log popup (`l`).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .. import paths

# Overridable by tests.
STATUS_FILE: Path | None = None
LOG_FILE: Path | None = None

LOG_TAIL_BYTES = 200_000


def status_file() -> Path:
    return STATUS_FILE or paths.gateway_dir() / "logs" / "gateway_status.json"


def log_file() -> Path:
    return LOG_FILE or paths.gateway_dir() / "logs" / "controller.log"


@dataclass
class Problem:
    since: str = ""
    problems: list = field(default_factory=list)
    next_step: str = ""


@dataclass
class Report:
    blocked: dict = field(default_factory=dict)      # project id -> Problem
    stopped: Problem | None = None                   # why the gateway stopped itself


def _problem(d) -> Problem:
    d = d if isinstance(d, dict) else {}
    return Problem(since=str(d.get("since") or ""),
                   problems=[str(p) for p in d.get("problems") or []],
                   next_step=str(d.get("next_step") or ""))


def report() -> Report:
    """The last report; empty when there is none (or it cannot be read)."""
    try:
        data = json.loads(status_file().read_text())
    except (OSError, ValueError):
        return Report()
    if not isinstance(data, dict):
        return Report()
    blocked = data.get("blocked_projects") or {}
    return Report(
        blocked={str(p): _problem(v) for p, v in blocked.items()} if isinstance(blocked, dict) else {},
        stopped=_problem(data["stopped"]) if data.get("stopped") else None)


def mtime() -> float:
    """When the report last changed (0: none). A cheap stat for the app's timer."""
    try:
        return status_file().stat().st_mtime
    except OSError:
        return 0.0


def log_tail() -> list[str] | None:
    """The end of controller.log (about the last LOG_TAIL_BYTES); None when
    there is no log yet."""
    path = log_file()
    try:
        with path.open("rb") as fh:
            size = fh.seek(0, 2)
            fh.seek(max(0, size - LOG_TAIL_BYTES))
            data = fh.read()
    except OSError:
        return None
    lines = data.decode("utf-8", errors="replace").splitlines()
    return lines[1:] if size > LOG_TAIL_BYTES and lines else lines
