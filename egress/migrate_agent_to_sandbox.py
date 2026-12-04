#!/usr/bin/env python3
"""One-time migration of the gateway's live state from the "agent" names to the
"sandbox" names. Idempotent: running it again after it is done changes nothing.

  egress/gateway/instances/<id>/         -> egress/gateway/sandboxes/<id>/
      instance.json (key instance_id)    ->     sandbox.json (key sandbox_id,
                                                net_name sandbox-net-<id>)
  egress/gateway/agents.json             -> egress/gateway/sandboxes.json
                                            (each entry gets "net_name")
  egress/gateway/.agents.lock            -> removed (.sandboxes.lock is created on use)
  egress/sing-box/runtime/rules/agent-allow.json -> removed (the gateway now
                                            writes sandbox-allow.json at start)
  podman networks agent-net-<N>          -> removed when no container uses them
                                            (podman cannot rename a network; each
                                            sandbox now creates sandbox-net-<id>)

Refuses to apply while the gateway or any sandbox container is running: stop
them first (sandboxes: exit them; gateway: egress/gateway/stop_gateway.sh).

Usage: migrate_agent_to_sandbox.py [--dry-run | --apply]   (default: --dry-run)
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PATHS_ENV = ROOT / "paths.env"
OLD_NET = re.compile(r"agent-net-\d+")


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


def podman(*args) -> subprocess.CompletedProcess:
    return subprocess.run(["podman", *args], capture_output=True, text=True)


def running_containers() -> set:
    return set(podman("ps", "--format", "{{.Names}}").stdout.split())


def network_users(net: str) -> set:
    """All containers (any state) attached to the network."""
    return set(podman("ps", "-a", "--filter", f"network={net}", "--format", "{{.Names}}").stdout.split())


def cid_running(cid: str) -> bool:
    return bool(podman("ps", "--filter", f"id={cid}", "--format", "{{.ID}}").stdout.strip())


def net_name(sandbox_id: str) -> str:
    return f"sandbox-net-{sandbox_id}"


def write_private(path: Path, content: str):
    tmp = path.with_name(path.name + ".migrate-tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(content)
    os.replace(tmp, path)


def with_net_names(entries: list) -> list:
    return [{**e, "net_name": e.get("net_name") or net_name(e["id"])} if "id" in e else e
            for e in entries]


def main() -> int:
    args = sys.argv[1:]
    if any(a not in ("--dry-run", "--apply") for a in args) or len(set(args)) > 1:
        print(__doc__.strip())
        return 2
    apply = args == ["--apply"]

    env = load_paths_env()
    gateway_dir = Path(env["GATEWAY_DIR"])
    gateway = env.get("GATEWAY_CONTAINER", "egress-gateway")
    old_dir, new_dir = gateway_dir / "instances", gateway_dir / "sandboxes"
    old_file, new_file = gateway_dir / "agents.json", gateway_dir / "sandboxes.json"
    old_lock = gateway_dir / ".agents.lock"
    old_rules = Path(env["SINGBOX_DIR"]) / "runtime" / "rules" / "agent-allow.json"

    print(f"Migration agent -> sandbox ({'APPLY' if apply else 'dry run; pass --apply to do it'})")
    print(f"Gateway dir: {gateway_dir}\n")

    # ── blockers ──────────────────────────────────────────────────────────
    blockers = []
    running = running_containers()
    if gateway in running:
        blockers.append(f"the gateway container {gateway} is running "
                        f"(stop it: {gateway_dir}/stop_gateway.sh)")
    for state_dir in (old_dir, new_dir):
        if not state_dir.is_dir():
            continue
        for d in sorted(p for p in state_dir.iterdir() if p.is_dir()):
            cidfile = d / "cidfile"
            if cidfile.is_file() and cidfile.read_text().strip() and cid_running(cidfile.read_text().strip()):
                blockers.append(f"sandbox {d.name} is running (container "
                                f"{cidfile.read_text().strip()[:12]}); exit it")
    old_nets = sorted((n for n in podman("network", "ls", "--format", "{{.Name}}").stdout.split()
                       if OLD_NET.fullmatch(n)), key=lambda n: int(n.rsplit("-", 1)[1]))
    net_users = {n: network_users(n) for n in old_nets}
    for n, users in net_users.items():
        for c in sorted(users & running - {gateway}):
            blockers.append(f"container {c} is running on {n}; exit it")

    # ── plan ──────────────────────────────────────────────────────────────
    steps = []   # (description, callable)

    # 1. instances/ -> sandboxes/
    if old_dir.is_dir():
        if not new_dir.exists():
            steps.append((f"rename {old_dir.name}/ -> {new_dir.name}/",
                          lambda: old_dir.rename(new_dir)))
        else:
            for d in sorted(old_dir.iterdir()):
                target = new_dir / d.name
                if target.exists():
                    blockers.append(f"{d} and {target} both exist; move one away by hand")
                else:
                    steps.append((f"move {old_dir.name}/{d.name} -> {new_dir.name}/{d.name}",
                                  lambda d=d, target=target: d.rename(target)))
            steps.append((f"remove the empty {old_dir.name}/", lambda: old_dir.rmdir()))
    # 1b. instance.json -> sandbox.json inside each dir (in its new place).
    ids = set()
    for state_dir in (old_dir, new_dir):
        if state_dir.is_dir():
            ids |= {p.name for p in state_dir.iterdir() if p.is_dir()}
    for sid in sorted(ids):
        def fix_meta(sid=sid):
            d = new_dir / sid
            old_meta, new_meta = d / "instance.json", d / "sandbox.json"
            meta = json.loads(old_meta.read_text()) if old_meta.is_file() else \
                json.loads(new_meta.read_text())
            if "instance_id" in meta:
                meta["sandbox_id"] = meta.pop("instance_id")
            meta["net_name"] = net_name(sid)
            new_meta.write_text(json.dumps(meta, indent=2) + "\n")
            if old_meta.is_file():
                old_meta.unlink()
        for state_dir in (old_dir, new_dir):
            d = state_dir / sid
            meta_file = d / "instance.json" if (d / "instance.json").is_file() else d / "sandbox.json"
            if not meta_file.is_file():
                continue
            try:
                meta = json.loads(meta_file.read_text())
            except ValueError:
                blockers.append(f"{meta_file} is not valid JSON")
                break
            if (meta_file.name == "instance.json" or "instance_id" in meta
                    or meta.get("net_name") != net_name(sid)):
                steps.append((f"{new_dir.name}/{sid}: {meta_file.name} -> sandbox.json "
                              f"(instance_id -> sandbox_id, net_name {meta.get('net_name')} -> "
                              f"{net_name(sid)})", fix_meta))
            break

    # 2. agents.json -> sandboxes.json
    def read_list(path):
        try:
            data = json.loads(path.read_text())
        except ValueError as exc:
            blockers.append(f"{path} is not valid JSON: {exc}")
            return None
        if not isinstance(data, list):
            blockers.append(f"{path} is not a JSON array")
            return None
        return data
    if old_file.exists():
        old_entries = read_list(old_file)
        new_entries = read_list(new_file) if new_file.exists() else []
        if old_entries is not None and new_entries is not None:
            clash = {e.get("id") for e in old_entries} & {e.get("id") for e in new_entries}
            if clash:
                blockers.append(f"ids {sorted(clash)} are in both {old_file.name} and {new_file.name}")
            merged = with_net_names(new_entries + old_entries)
            ids_text = ", ".join(f"{e.get('id')} -> {e.get('net_name')}" for e in merged) or "no entries"
            steps.append((f"{old_file.name} -> {new_file.name} ({len(old_entries)} entries"
                          f"{', merged with the existing ' + new_file.name if new_file.exists() else ''}"
                          f"; net_name: {ids_text})",
                          lambda merged=merged: (write_private(new_file, json.dumps(merged, indent=2) + "\n"),
                                                 old_file.unlink())))
    elif new_file.exists():
        entries = read_list(new_file)
        if entries is not None and with_net_names(entries) != entries:
            steps.append((f"{new_file.name}: add the missing net_name entries",
                          lambda entries=entries: write_private(
                              new_file, json.dumps(with_net_names(entries), indent=2) + "\n")))

    # 3. leftovers
    if old_lock.exists():
        steps.append((f"remove {old_lock.name} (the lock is now .sandboxes.lock)", old_lock.unlink))
    if old_rules.exists():
        steps.append((f"remove {old_rules} (now sandbox-allow.json, written by the gateway)",
                      old_rules.unlink))

    # 4. agent-net-<N> networks
    kept_nets = []
    for n in old_nets:
        others = net_users[n] - {gateway}
        if others:
            kept_nets.append(f"{n} (used by {', '.join(sorted(others))}; not removed)")
            continue
        def rm_net(n=n):
            if gateway in network_users(n):
                podman("network", "disconnect", n, gateway)
            r = podman("network", "rm", n)
            if r.returncode != 0:
                raise RuntimeError(f"podman network rm {n}: {r.stderr.strip()}")
        via = f" (disconnect {gateway} first)" if gateway in net_users[n] else ""
        steps.append((f"remove podman network {n}{via}", rm_net))

    # ── report ────────────────────────────────────────────────────────────
    print(f"Old-style podman networks found: {', '.join(old_nets) or 'none'}")
    for k in kept_nets:
        print(f"  kept: {k}")
    if steps:
        print("\nSteps:")
        for i, (text, _) in enumerate(steps, 1):
            print(f"  {i}. {text}")
    else:
        print("\nNothing to migrate (already done).")
    if blockers:
        print("\nCannot apply yet:")
        for b in blockers:
            print(f"  - {b}")
    print("\nAfter the migration, rebuild the gateway image (its scripts now read "
          "/etc/egress/sandboxes.json):\n  image_build/egress/build.sh\n"
          "and start the gateway again: egress/gateway/start_gateway.py")

    if not apply:
        return 0
    if blockers:
        print("\nNot applied. Fix the items above and run again with --apply.")
        return 1
    print()
    for i, (text, action) in enumerate(steps, 1):
        try:
            action()
        except Exception as exc:
            print(f"  FAILED step {i}: {text}\n    {exc}\nFix it and run again (the steps done so far are kept).")
            return 1
        print(f"  done {i}. {text}")
    print("Migration complete." if steps else "Nothing to do.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as exc:
        print(f"ERROR: command failed ({exc.returncode}): {' '.join(map(str, exc.cmd))}", file=sys.stderr)
        sys.exit(1)
