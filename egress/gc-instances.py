#!/usr/bin/env python3
"""Garbage-collect stale agent instances.

Each agent container creates an instance directory under egress/gateway/instances/{instance_id}/ with a cidfile and metadata.
On normal exit the cleanup in agent-sandbox-start.py removes the directory and unregisters the agent.
If the process is killed or the host crashes, stale entries remain. This script finds and removes them.

Run manually — it does not poll.

Usage: gc-instances.py [--dry-run]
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


def main():
    dry_run = "--dry-run" in sys.argv

    env = load_paths_env()
    gateway_dir = Path(env["GATEWAY_DIR"])
    instances_dir = gateway_dir / "instances"
    agents_file = gateway_dir / "agents.json"

    if not instances_dir.is_dir():
        print("No instances directory found — nothing to do.")
        return 0

    stale = []
    for entry in sorted(instances_dir.iterdir()):
        if not entry.is_dir():
            continue
        instance_id = entry.name
        cidfile = entry / "cidfile"
        meta_file = entry / "instance.json"

        # cidfile present → podman thinks the container is still alive
        if cidfile.exists():
            cid = cidfile.read_text().strip()
            if container_running(cid):
                print(f"  ALIVE  {instance_id}  (container {cid[:12]})")
                continue
            print(f"  STALE  {instance_id}  (cidfile exists but container {cid[:12]} is gone)")
        else:
            print(f"  STALE  {instance_id}  (no cidfile)")

        meta = {}
        if meta_file.exists():
            try:
                meta = json.loads(meta_file.read_text())
            except (json.JSONDecodeError, OSError):
                pass
        stale.append((instance_id, entry, meta))

    if not stale:
        print("No stale instances found.")
        return 0

    print(f"\n{len(stale)} stale instance(s) to clean up" + (" (dry run)" if dry_run else "") + ":")
    for instance_id, path, meta in stale:
        project = meta.get("project", "?")
        addr = meta.get("wg_address", "?")
        print(f"  {instance_id}  project={project}  wg={addr}")

    if dry_run:
        return 0

    # Remove from agents.json
    if agents_file.exists():
        agents = json.loads(agents_file.read_text())
        stale_ids = {s[0] for s in stale}
        cleaned = [a for a in agents if a.get("id") not in stale_ids]
        removed = len(agents) - len(cleaned)
        if removed:
            agents_file.write_text(json.dumps(cleaned, indent=2) + "\n")
            print(f"Removed {removed} entry/entries from agents.json")

    # Remove instance directories
    for instance_id, path, meta in stale:
        shutil.rmtree(path, ignore_errors=True)
        print(f"Removed instance directory: {instance_id}")

    # Check for orphaned agent networks
    stale_nets = {m.get("net_name") for _, _, m in stale if m.get("net_name")}
    if stale_nets and agents_file.exists():
        live_agents = json.loads(agents_file.read_text())
        live_addrs = {a["wg_address"] for a in live_agents if "wg_address" in a}
        net_prefix = env.get("AGENT_NET_PREFIX", "10.90")
        live_nets = set()
        for addr in live_addrs:
            idx = int(addr.rsplit(".", 1)[-1])
            live_nets.add(f"agent-net-{idx}")
        orphan_nets = stale_nets - live_nets
        for net in sorted(orphan_nets):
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
