"""Admin commands run via the `:` command line."""
from __future__ import annotations

import subprocess
from dataclasses import dataclass

from .. import paths, reuse

REPO_ROOT = reuse.REPO_ROOT
BUILD_SCRIPT = REPO_ROOT / "image_build" / "build_sandbox_image.py"
START_GATEWAY = REPO_ROOT / "egress" / "gateway" / "start_gateway.py"
STOP_GATEWAY = REPO_ROOT / "egress" / "gateway" / "stop_gateway.sh"
GC_INSTANCES = REPO_ROOT / "egress" / "gc_instances.py"


@dataclass
class AdminCmd:
    argv: list[str]
    confirm: bool = False
    description: str = ""
    # For build commands, stream via the build-log popup instead of a notify.
    stream: bool = False


def parse(line: str) -> AdminCmd | None:
    """Parse a `:command` line. Returns None if unrecognized."""
    line = line.strip()
    if line.startswith(":"):
        line = line[1:].strip()
    parts = line.split()
    if not parts:
        return None
    cmd = parts[0]
    args = parts[1:]

    if cmd == "build":
        if not args:
            return None
        target = args[0]
        if target == "sandbox-base":
            return AdminCmd(["python3", str(BUILD_SCRIPT), "--sandbox-base"], stream=True,
                            description="build sandbox-base")
        if target == "harness" and len(args) >= 2:
            return AdminCmd(["python3", str(BUILD_SCRIPT), "--harness", args[1]], stream=True,
                            description=f"build harness {args[1]}")
        if target == "project" and len(args) >= 2:
            return AdminCmd(["python3", str(BUILD_SCRIPT), "--harness", "pi", "--project", args[1]],
                            stream=True, description=f"build project {args[1]}")
        return None
    if cmd == "gateway":
        if not args:
            return None
        sub = args[0]
        if sub == "start":
            return AdminCmd(["python3", str(START_GATEWAY)], description="gateway start")
        if sub == "stop":
            return AdminCmd(["sh", str(STOP_GATEWAY)], confirm=True, description="gateway stop")
        if sub == "restart":
            return AdminCmd(["sh", "-c", f"{STOP_GATEWAY} && python3 {START_GATEWAY}"],
                            confirm=True, description="gateway restart")
        return None
    if cmd == "gc_instances":
        return AdminCmd(["python3", str(GC_INSTANCES)], confirm=True, description="gc_instances")
    if cmd == "image" and args and args[0] == "prune":
        return AdminCmd(["podman", "image", "prune", "-f"], confirm=True, description="image prune")
    if cmd == "status":
        return AdminCmd(["true"], description="status (see summary)")
    return None


def run(cmd: AdminCmd) -> tuple[bool, str]:
    """Run a command synchronously, return (ok, output)."""
    try:
        r = subprocess.run(cmd.argv, capture_output=True, text=True, timeout=60)
        out = (r.stdout + r.stderr).strip()
        return r.returncode == 0, out
    except Exception as e:
        return False, str(e)
