#!/usr/bin/env python3
"""Garbage-collect stale sandboxes.

Each sandbox container creates a sandbox directory under egress/gateway/sandboxes/{sandbox_id}/ with a cidfile and metadata.
On normal exit the cleanup in agent_sandbox_start.py removes the directory, its network and its registration.
If the process is killed or the host crashes, stale entries remain. This script finds and removes them.

Run manually — it does not poll.

Usage: gc_sandboxes.py [--dry-run]
"""

import json
import shutil
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parent
PATHS_ENV = ROOT / "paths.env"


def load_paths_env() -> dict:
    result = subprocess.run(
        ["bash", "-c", 'set -a; source "$1"; env -0', "_", str(PATHS_ENV)],
        capture_output=True, check=True,
    )
    env = {}
    for entry in result.stdout.split(b"\0"):
        if b"=" in entry:
            key, value = entry.split(b"=", 1)
            env[key.decode()] = value.decode()
    return env


def container_running(cid: str) -> bool:
    result = subprocess.run(
        ["podman", "ps", "--filter", f"id={cid}", "--format", "{{.ID}}"],
        capture_output=True, text=True,
    )
    return bool(result.stdout.strip())


def network_users(net_name: str) -> set:
    result = subprocess.run(
        ["podman", "ps", "-a", "--filter", f"network={net_name}", "--format", "{{.Names}}"],
        capture_output=True, text=True,
    )
    return set(result.stdout.split())


def main():
    dry_run = "--dry-run" in sys.argv

    env = load_paths_env()
    gateway_dir = Path(env["GATEWAY_DIR"])
    gateway_container = env.get("GATEWAY_CONTAINER", "egress-gateway")
    sandboxes_dir = gateway_dir / "sandboxes"
    sandboxes_file = gateway_dir / "sandboxes.json"

    if (gateway_dir / "instances").is_dir() or (gateway_dir / "agents.json").exists():
        print(f"NOTE: {gateway_dir} still has instances/ or agents.json (names before the "
              "rename to sandboxes); run egress/migrate_agent_to_sandbox.py first.")

    if not sandboxes_dir.is_dir():
        print("No sandboxes directory found — nothing to do.")
        return 0

    stale = []
    for entry in sorted(sandboxes_dir.iterdir()):
        if not entry.is_dir():
            continue
        sandbox_id = entry.name
        cidfile = entry / "cidfile"
        meta_file = entry / "sandbox.json"

        # cidfile present → podman thinks the container is still alive
        if cidfile.exists():
            cid = cidfile.read_text().strip()
            if container_running(cid):
                print(f"  ALIVE  {sandbox_id}  (container {cid[:12]})")
                continue
            print(f"  STALE  {sandbox_id}  (cidfile exists but container {cid[:12]} is gone)")
        else:
            print(f"  STALE  {sandbox_id}  (no cidfile)")

        meta = {}
        if meta_file.exists():
            try:
                meta = json.loads(meta_file.read_text())
            except (json.JSONDecodeError, OSError):
                pass
        stale.append((sandbox_id, entry, meta))

    if not stale:
        print("No stale sandboxes found.")
        return 0

    print(f"\n{len(stale)} stale sandbox(es) to clean up" + (" (dry run)" if dry_run else "") + ":")
    for sandbox_id, path, meta in stale:
        project = meta.get("project", "?")
        addr = meta.get("wg_address", "?")
        net = meta.get("net_name", "?")
        print(f"  {sandbox_id}  project={project}  wg={addr}  net={net}")

    if dry_run:
        return 0

    # Remove from sandboxes.json
    if sandboxes_file.exists():
        sandboxes = json.loads(sandboxes_file.read_text())
        stale_ids = {s[0] for s in stale}
        cleaned = [s for s in sandboxes if s.get("id") not in stale_ids]
        removed = len(sandboxes) - len(cleaned)
        if removed:
            sandboxes_file.write_text(json.dumps(cleaned, indent=2) + "\n")
            print(f"Removed {removed} entry/entries from sandboxes.json")

    # Remove sandbox directories
    for sandbox_id, path, meta in stale:
        shutil.rmtree(path, ignore_errors=True)
        print(f"Removed sandbox directory: {sandbox_id}")

    # Remove the stale sandboxes' networks that no live sandbox uses. The
    # gateway is detached first; never rm -f (it would remove containers).
    stale_nets = {m.get("net_name") for _, _, m in stale if m.get("net_name")}
    if stale_nets and sandboxes_file.exists():
        live_nets = {s.get("net_name") for s in json.loads(sandboxes_file.read_text())}
        for net in sorted(stale_nets - live_nets):
            if subprocess.run(["podman", "network", "exists", net],
                              capture_output=True).returncode != 0:
                continue
            if gateway_container in network_users(net):
                subprocess.run(["podman", "network", "disconnect", net, gateway_container],
                               capture_output=True)
            result = subprocess.run(
                ["podman", "network", "rm", net],
                capture_output=True, text=True,
            )
            if result.returncode == 0:
                print(f"Removed orphaned network: {net}")
            else:
                print(f"Could not remove network {net}: {result.stderr.strip()}")

    print("Done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
