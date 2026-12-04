"""Maintenance actions (gateway control, crashed-sandbox cleanup, image prune).

These used to be typed into a `:command` line; they are now plain keys:
  g (anywhere)            gateway popup: start / stop / restart
  c (gateway popup)       clean up crashed sandboxes (gc_sandboxes.py)
  p (Build & Images)      prune dangling images

Builds live in the Build & Images tab.
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass

from .. import reuse

REPO_ROOT = reuse.REPO_ROOT
START_GATEWAY = REPO_ROOT / "egress" / "gateway" / "start_gateway.py"
STOP_GATEWAY = REPO_ROOT / "egress" / "gateway" / "stop_gateway.sh"
GC_SANDBOXES = REPO_ROOT / "egress" / "gc_sandboxes.py"


@dataclass
class AdminCmd:
    argv: list[str]
    description: str = ""
    confirm: bool = False


def gateway_start() -> AdminCmd:
    return AdminCmd(["python3", str(START_GATEWAY)], "gateway start")


def gateway_stop() -> AdminCmd:
    return AdminCmd(["sh", str(STOP_GATEWAY)], "gateway stop", confirm=True)


def gateway_restart() -> AdminCmd:
    return AdminCmd(["sh", "-c", f"{STOP_GATEWAY} && python3 {START_GATEWAY}"],
                    "gateway restart", confirm=True)


def gc_sandboxes() -> AdminCmd:
    return AdminCmd(["python3", str(GC_SANDBOXES)], "clean up crashed sandboxes", confirm=True)


def image_prune() -> AdminCmd:
    return AdminCmd(["podman", "image", "prune", "-f"], "prune dangling images", confirm=True)


def run(cmd: AdminCmd) -> tuple[bool, str]:
    """Run a command (blocking — call from a worker), return (ok, output)."""
    try:
        r = subprocess.run(cmd.argv, capture_output=True, text=True, timeout=120)
        out = (r.stdout + r.stderr).strip()
        return r.returncode == 0, out
    except Exception as e:
        return False, str(e)
