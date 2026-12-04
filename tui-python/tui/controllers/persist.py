"""Persist list for a sandbox: what is kept across starts, and what isn't yet.

Pi's config folder in the container (/opt/pi-agent) lives in the image, so what
Pi or an extension writes there is lost when the container stops. An entry in a
``persist.conf`` keeps it: at each start the entrypoint links
``<container-path>`` to ``/harness-store/<store-name>`` (= the per-project
harness dir on the host). Two files are merged:

- harness default  ``<AGENT_SANDBOX_ROOT>/<harness>/persist.conf``   (read-only here)
- per project      ``<PROJECT_MOUNTS_DIR>/<project-id>/<harness>/persist.conf``

At exit the start script records what was written in /opt/pi-agent and not
kept in ``<per-project harness dir>/.persist_report.tsv``
(``name\\ttype\\tfiles\\tkb``; type = dir | file | relinked). Those are the
suggestions the TUI offers to add.

Validation reuses the start script's own ``read_persist`` (forbidden names,
already-mounted entries, conflicts between the two files) on the would-be file,
so the TUI can't write a list the next start would refuse.
"""
from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .. import paths, reuse

PERSIST_FILE = "persist.conf"
REPORT_FILE = ".persist_report.tsv"


@dataclass
class Entry:
    name: str            # store-name
    path: str            # container path
    folder: bool
    source: str          # "harness" | "project" | "suggested"
    note: str = ""       # suggestions: "12 files, 340 KB" / relinked warning

    @property
    def line(self) -> str:
        s = "/" if self.folder else ""
        return f"{self.name}{s} {self.path}{s}"


def _root() -> Path:
    return Path(paths.env()["AGENT_SANDBOX_ROOT"])


def harness_conf(harness: str) -> Path:
    return _root() / harness / PERSIST_FILE


def project_dir(project_id: str, harness: str) -> Path:
    return paths.project_mounts_dir() / project_id / harness


def project_conf(project_id: str, harness: str) -> Path:
    return project_dir(project_id, harness) / PERSIST_FILE


def _mounted(harness: str) -> set:
    return reuse.start_script.mounted_entries(_root() / harness / "agent")


def _read(conf: Path) -> list[tuple[str, str, bool]]:
    """(store-name, container-path, is_folder) of one file (no merge)."""
    out = []
    if not conf.is_file():
        return out
    for line in conf.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) == 2:
            name, path = parts
            out.append((name.rstrip("/"), path.rstrip("/"), name.endswith("/") or path.endswith("/")))
    return out


def report(project_id: str, harness: str) -> list[Entry]:
    """Not-kept entries from the last run (the start script's report)."""
    f = project_dir(project_id, harness) / REPORT_FILE
    if not f.is_file():
        return []
    out = []
    agent_dir = reuse.CONTAINER_AGENT_DIR
    for line in f.read_text().splitlines():
        parts = line.split("\t")
        if len(parts) < 2 or not parts[0]:
            continue
        name, typ = parts[0], parts[1]
        files = parts[2] if len(parts) > 2 else ""
        kb = parts[3] if len(parts) > 3 else ""
        if typ == "relinked":
            note = "listed, but saved by rename over its link — keep its folder instead"
        elif typ == "dir":
            note = f"{files} files, {kb} KB" if files or kb else "folder"
        else:
            note = "file"
        out.append(Entry(name=name, path=f"{agent_dir}/{name}", folder=typ == "dir",
                         source="suggested", note=note))
    return out


def entries(project_id: str, harness: str) -> list[Entry]:
    """Kept entries (harness default, then project), then suggestions not
    already kept."""
    kept = [Entry(n, p, f, "harness") for n, p, f in _read(harness_conf(harness))]
    kept += [Entry(n, p, f, "project") for n, p, f in _read(project_conf(project_id, harness))]
    names = {e.name for e in kept}
    sugg = [e for e in report(project_id, harness)
            if e.name not in names or "rename" in e.note]
    return kept + sugg


def _validate(project_id: str, harness: str, text: str) -> None:
    """Raise ValueError if the next start would refuse this project file."""
    real = project_conf(project_id, harness)
    with tempfile.TemporaryDirectory(prefix="tui-persist-") as d:
        tmp = Path(d) / PERSIST_FILE
        tmp.write_text(text)
        try:
            reuse.start_script.read_persist(harness_conf(harness), tmp, _mounted(harness))
        except RuntimeError as e:
            raise ValueError(str(e).replace(str(tmp), paths.shown(real))) from None


def _write(project_id: str, harness: str, lines: list[str]) -> None:
    f = project_conf(project_id, harness)
    text = "\n".join(lines) + ("\n" if lines else "")
    _validate(project_id, harness, text)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f".{f.name}.tui-tmp")
    tmp.write_text(text)
    os.replace(tmp, f)


def _lines(project_id: str, harness: str) -> list[str]:
    f = project_conf(project_id, harness)
    if f.is_file():
        return f.read_text().splitlines()
    return ["# Per-project persist list (see pi/persist.conf for the format).",
            "# Managed by the agent-sandbox TUI; edits by hand are fine."]


def add(project_id: str, harness: str, name: str, path: str, folder: bool) -> Entry:
    """Append `<name>[/] <path>[/]` to the per-project file (validated)."""
    name, path = name.strip().rstrip("/"), path.strip().rstrip("/")
    if not name:
        raise ValueError("enter a store name")
    if not path:
        raise ValueError("enter the container path")
    e = Entry(name, path, folder, "project")
    store = project_dir(project_id, harness) / name
    if store.exists() and store.is_dir() != folder:
        raise ValueError(f"{paths.shown(store)} is a {'folder' if store.is_dir() else 'file'} — "
                         f"mark it as {'a folder' if store.is_dir() else 'a file'}")
    if any(n == name for n, _, _ in _read(project_conf(project_id, harness))):
        raise ValueError(f"{name} is already in the project list")
    _write(project_id, harness, _lines(project_id, harness) + [e.line])
    return e


def delete(project_id: str, harness: str, name: str) -> None:
    """Remove `name` from the per-project file (the stored data stays)."""
    out = []
    for line in _lines(project_id, harness):
        parts = line.strip().split()
        if len(parts) == 2 and not line.strip().startswith("#") and parts[0].rstrip("/") == name:
            continue
        out.append(line)
    _write(project_id, harness, out)
