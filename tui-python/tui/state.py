"""Profile cache + terminal handover for foreground subprocesses.

The cache (`~/.config/agent-sandbox/sandboxes.json`) holds one entry per
created sandbox, keyed by project-id (the same id `project_identity` produces,
which also keys `project_mounts/<id>/` and the allowlist dir).

Handover: to run an interactive subprocess (start / exec) on the real tty, the
TUI writes `handover.sh` and exits with code 42; the `agent-sandbox` wrapper
runs it in the foreground, then relaunches the TUI. This is the portable
tty-handover mechanism (Textual has no public suspend-and-run API).
"""
from __future__ import annotations

import json
import os
import shlex
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import reuse

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "agent-sandbox"
CACHE_FILE = CONFIG_DIR / "sandboxes.json"
HANDOVER_FILE = CONFIG_DIR / "handover.sh"
HANDOVER_EXIT_CODE = 42


@dataclass
class Profile:
    id: str
    project_path: str
    project_name: str
    harness: str
    flags: dict = field(default_factory=dict)  # {ipv6: bool, bypass_egress: bool}
    created: str = ""
    last_started: str = ""
    notes: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Profile":
        return cls(**{k: d.get(k, "" if k != "flags" else {}) for k in (
            "id", "project_path", "project_name", "harness", "flags", "created", "last_started", "notes"
        )})


def _ensure_dir() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)


def load() -> list[Profile]:
    if not CACHE_FILE.is_file():
        return []
    try:
        data = json.loads(CACHE_FILE.read_text())
    except (json.JSONDecodeError, OSError):
        return []
    return [Profile.from_dict(d) for d in data.get("sandboxes", [])]


def save(profiles: list[Profile]) -> None:
    _ensure_dir()
    data = {"version": 1, "sandboxes": [p.to_dict() for p in profiles]}
    CACHE_FILE.write_text(json.dumps(data, indent=2) + "\n")


def register(project_path: str, harness: str, flags: dict | None = None) -> Profile:
    flags = flags or {}
    name, pid = reuse.project_identity(Path(project_path))
    profiles = load()
    prof = next((p for p in profiles if p.id == pid), None)
    now = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    if prof is None:
        prof = Profile(
            id=pid, project_path=str(project_path), project_name=name,
            harness=harness, flags=flags, created=now,
        )
        profiles.append(prof)
    else:
        prof.project_path = str(project_path)
        prof.harness = harness
        prof.flags = flags
    save(profiles)
    return prof


def update_last_started(pid: str) -> None:
    profiles = load()
    now = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    for p in profiles:
        if p.id == pid:
            p.last_started = now
            save(profiles)
            return


def remove(pid: str) -> None:
    profiles = [p for p in load() if p.id != pid]
    save(profiles)


def write_handover(argv: list[str], cwd: str) -> None:
    """Write handover.sh: `cd '<cwd>' && exec <argv>`; caller then exits 42."""
    _ensure_dir()
    line = f"cd {shlex.quote(cwd)} && exec " + " ".join(shlex.quote(a) for a in argv) + "\n"
    HANDOVER_FILE.write_text(line)
    os.chmod(HANDOVER_FILE, 0o700)
