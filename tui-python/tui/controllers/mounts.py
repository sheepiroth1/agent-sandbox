"""Mounts controller: derive the container mount/symlink table.

Replicates agent_sandbox_start.py's mount_args + entrypoint persist-link logic
without running it. Reads pi/agent/ entries, persist.conf, and project_mounts.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .. import paths, reuse, state

CONTAINER_AGENT_DIR = reuse.CONTAINER_AGENT_DIR
NOT_RO = reuse.AGENT_DIR_NOT_READ_ONLY


@dataclass
class Mount:
    container: str
    host: str
    mode: str       # ro / rw / -
    type: str       # bind / link / dev
    persist: bool   # * = persists on host


def _harness_agent_dir(harness: str) -> Path:
    return paths.agent_sandbox_root() / harness / "agent"


def _persist_entries(harness: str) -> list[tuple[str, str]]:
    """(store_name, container_path) from <harness>/persist.conf."""
    conf = paths.agent_sandbox_root() / harness / "persist.conf"
    entries = []
    if conf.is_file():
        for line in conf.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split()
            if len(parts) == 2:
                entries.append((parts[0].rstrip("/"), parts[1].rstrip("/")))
    return entries


def mounts_for(profile: state.Profile) -> list[Mount]:
    harness = profile.harness
    pid = profile.id
    pm = paths.project_mounts_dir() / pid
    hproj = pm / harness
    agent_dir = _harness_agent_dir(harness)
    home = pm / "home"
    proj_name = profile.project_name
    workspace = f"{Path.home()}/{proj_name}"
    out: list[Mount] = []

    # HOME + project + .pi
    out.append(Mount("~", str(home), "rw", "bind", True))
    out.append(Mount(f"~/{proj_name}", profile.project_path, "rw", "bind", True))
    out.append(Mount(f"~/{proj_name}/.pi", str(hproj / ".pi"), "rw", "bind", True))

    # Global config entries mounted ro (except the NOT_RO set), auth.json rw.
    if agent_dir.is_dir():
        for entry in sorted(p.name for p in agent_dir.iterdir() if p.name not in NOT_RO):
            out.append(Mount(f"{CONTAINER_AGENT_DIR}/{entry}",
                             str(agent_dir / entry), "ro", "bind", True))
    out.append(Mount(f"{CONTAINER_AGENT_DIR}/auth.json", str(agent_dir / "auth.json"),
                     "rw", "bind", True))

    # Per-project rw mounts.
    out.append(Mount(f"{CONTAINER_AGENT_DIR}/sessions", str(hproj / "sessions"), "rw", "bind", True))
    out.append(Mount(f"{CONTAINER_AGENT_DIR}/trust.json", str(hproj / "trust.json"), "rw", "bind", True))

    # Persist symlinks (entrypoint links these to /harness-store/<name>).
    for name, cpath in _persist_entries(harness):
        out.append(Mount(cpath, f"-> /harness-store/{name}", "rw", "link", True))

    # Gateway mounts (only when not --bypass-egress).
    if not profile.flags.get("bypass_egress"):
        gw = paths.gateway_dir()
        out.append(Mount("/etc/wireguard/wg0.conf",
                         str(gw / "sandboxes" / "<sandbox-id>" / "wg0.conf"), "ro", "bind", False))
        out.append(Mount("/dev/net/tun", "device", "-", "dev", False))

    return out
