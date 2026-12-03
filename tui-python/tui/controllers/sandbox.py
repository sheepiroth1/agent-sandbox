"""Sandbox lifecycle: list, podman status, start/stop/exec/info.

All actions shell out to existing scripts / podman. start/exec hand the tty over
via state.write_handover + exit code 42 (see state.py).
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

from .. import reuse, state

REPO_ROOT = reuse.REPO_ROOT
START_SCRIPT = REPO_ROOT / "agent_sandbox_start.py"

# Status constants + glyphs.
RUNNING = "running"   # ▶ green
STOPPED = "stopped"   # ■ red
CREATING = "creating" # ● yellow
NONE = "none"         # no container (treat as stopped)

GLYPH = {RUNNING: "▶", STOPPED: "■", CREATING: "●", NONE: "■"}


@dataclass
class SandboxRow:
    profile: state.Profile
    status: str = NONE
    container: str = ""


def list_rows() -> list[SandboxRow]:
    rows = []
    for prof in state.load():
        name, container, status = _lookup(prof)
        rows.append(SandboxRow(profile=prof, status=status, container=container))
    return rows


def _all_containers() -> dict[str, tuple[str, str]]:
    """Single podman ps -a → {container_name: (name, state)}.

    Returns {} on error. One subprocess call replaces N per-profile lookups.
    """
    try:
        out = subprocess.run(
            ["podman", "ps", "-a", "--format", "{{.Names}}\t{{.State}}"],
            capture_output=True, text=True, timeout=8,
        ).stdout
    except Exception:
        return {}
    m: dict[str, tuple[str, str]] = {}
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) == 2:
            name, st = parts
            m[name] = (name, st)
    return m


def list_rows_fast() -> list[SandboxRow]:
    """list_rows using a single podman ps call (one subprocess for all profiles)."""
    cont = _all_containers()
    rows: list[SandboxRow] = []
    for prof in state.load():
        prefix = _container_prefix(prof.project_name, prof.harness)
        name = next((n for n in cont if n.startswith(prefix)), "")
        if name and cont[name][1] == "running":
            status = RUNNING
        elif name:
            status = STOPPED
        else:
            status = NONE
        rows.append(SandboxRow(profile=prof, status=status, container=name))
    return rows


def _container_prefix(project_name: str, harness: str) -> str:
    # agent_sandbox_start.py: container = f"{project_name}-{harness}-{instance}"
    return f"{project_name}-{harness}-"


def _lookup(prof: state.Profile) -> tuple[str, str, str]:
    """Return (project_name, container_name, status) via podman ps -a."""
    prefix = _container_prefix(prof.project_name, prof.harness)
    try:
        out = subprocess.run(
            ["podman", "ps", "-a", "--format", "{{.Names}}\t{{.State}}"],
            capture_output=True, text=True, timeout=8,
        ).stdout
    except Exception:
        return prof.project_name, "", NONE
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) != 2:
            continue
        name, st = parts
        if name.startswith(prefix):
            status = RUNNING if st == "running" else STOPPED
            return prof.project_name, name, status
    return prof.project_name, "", NONE


def start_argv(prof: state.Profile) -> list[str]:
    """Build the agent_sandbox_start.py argv for this profile."""
    argv = ["python3", str(START_SCRIPT), "--harness", prof.harness]
    if prof.flags.get("ipv6"):
        argv.append("--ipv6")
    if prof.flags.get("bypass_egress"):
        argv.append("--bypass-egress")
    return argv


def start(prof: state.Profile) -> None:
    """Hand the tty to agent_sandbox_start.py (cwd = project_path)."""
    state.update_last_started(prof.id)
    state.write_handover(start_argv(prof), prof.project_path)


def stop(prof: state.Profile) -> tuple[bool, str]:
    name = _lookup(prof)[1]
    if not name:
        return False, "no running container"
    r = subprocess.run(["podman", "stop", name], capture_output=True, text=True, timeout=30)
    return r.returncode == 0, r.stdout.strip() or r.stderr.strip()


def exec_argv(prof: state.Profile) -> list[str] | None:
    """podman exec -it <container> sh; None if no running container."""
    name = _lookup(prof)[1]
    if not name:
        return None
    return ["podman", "exec", "-it", name, "sh"]


def info(prof: state.Profile) -> dict:
    """Gather container/image/instance info for the info screen."""
    _name, container, status = _lookup(prof)
    data: dict = {
        "profile": prof,
        "container": container,
        "status": status,
        "image": "",
        "instance": "",
        "ip": "",
        "net": "",
        "secrets": "",
        "sessions": "",
        "trust": "",
    }
    if container:
        try:
            r = subprocess.run(
                ["podman", "inspect", "--format",
                 "{{.ImageName}}|{{.NetworkSettings.Networks}}",
                 container],
                capture_output=True, text=True, timeout=8,
            )
            if r.returncode == 0 and r.stdout:
                parts = r.stdout.strip().split("|", 1)
                data["image"] = parts[0]
                nets = parts[1] if len(parts) > 1 else ""
                data["net"] = nets
        except Exception:
            pass
    return data


def remove(prof: state.Profile) -> tuple[bool, str]:
    """Stop (if running), podman rm -f the container, unregister the profile."""
    _name, container, status = _lookup(prof)
    if container:
        if status == RUNNING:
            try:
                subprocess.run(["podman", "stop", container],
                               capture_output=True, text=True, timeout=30)
            except Exception:
                pass
        r = subprocess.run(["podman", "rm", "-f", container],
                           capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            return False, r.stderr.strip() or r.stdout.strip() or "rm failed"
    state.remove(prof.id)
    return True, "removed"
