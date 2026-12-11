"""Sandbox lifecycle: list, podman status, start/stop/exec/info.

All actions shell out to existing scripts / podman. start/exec hand the tty over
via state.write_handover + exit code 42 (see state.py).
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .. import podman, reuse, state
from . import gateway

REPO_ROOT = reuse.REPO_ROOT
START_SCRIPT = REPO_ROOT / "agent_sandbox_start.py"

# Status constants + glyphs.
PENDING = "pending"   # · grey (status not loaded yet)
RUNNING = "running"   # ▶ green
STOPPED = "stopped"   # ■ red
CREATING = "creating" # ● yellow
NONE = "none"         # no container (treat as stopped)

GLYPH = {PENDING: "·", RUNNING: "▶", STOPPED: "■", CREATING: "●", NONE: "■"}


@dataclass
class SandboxRow:
    profile: state.Profile
    status: str = NONE
    container: str = ""
    # The gateway blocked this sandbox's project: it runs, without network
    # (the gateway popup `g` says why).
    blocked: bool = False


def rows_pending() -> list[SandboxRow]:
    """Rows from the profile cache only (no podman) — instant first paint;
    the real status arrives from list_rows() in a worker."""
    return [SandboxRow(profile=prof, status=PENDING) for prof in state.load()]


def _match(prof: state.Profile, cont: dict[str, str]) -> tuple[str, str]:
    """(container_name, status) for a profile given {name: state}."""
    prefix = _container_prefix(prof.project_name, prof.harness)
    name = next((n for n in sorted(cont) if n.startswith(prefix)), "")
    if not name:
        return "", NONE
    return name, RUNNING if cont[name] == "running" else STOPPED


def list_rows() -> list[SandboxRow]:
    """All profiles with their container status — ONE podman query for all
    (API when available, else one `podman ps -a`). Blocking: call from a
    worker."""
    cont = podman.containers()
    blocked = gateway.report().blocked if cont.get("egress-gateway") == "running" else {}
    rows: list[SandboxRow] = []
    for prof in state.load():
        name, status = _match(prof, cont)
        rows.append(SandboxRow(profile=prof, status=status, container=name,
                               blocked=status == RUNNING and prof.id in blocked))
    return rows



def _container_prefix(project_name: str, harness: str) -> str:
    # agent_sandbox_start.py: container = f"{project_name}-{harness}-{sandbox_id}"
    return f"{project_name}-{harness}-"


def _lookup(prof: state.Profile) -> tuple[str, str, str]:
    """Return (project_name, container_name, status)."""
    name, status = _match(prof, podman.containers())
    return prof.project_name, name, status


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
    _p, name, status = _lookup(prof)
    if not name or status != RUNNING:
        return False, "no running container"
    ok, msg = podman.stop(name)
    return ok, msg or ("stopped " + name if ok else "stop failed")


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
        d = podman.inspect_container(container) or {}
        data["image"] = d.get("ImageName") or ""
        nets = ((d.get("NetworkSettings") or {}).get("Networks") or {})
        data["net"] = ", ".join(sorted(nets)) if isinstance(nets, dict) else str(nets)
    return data


def remove(prof: state.Profile) -> tuple[bool, str]:
    """Stop (if running), podman rm -f the container, unregister the profile."""
    _name, container, status = _lookup(prof)
    if container:
        if status == RUNNING:
            podman.stop(container)
        ok, msg = podman.rm_force(container)
        if not ok:
            return False, msg or "rm failed"
    state.remove(prof.id)
    return True, "removed"
