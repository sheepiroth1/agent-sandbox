#!/usr/bin/env python3
"""Go ↔ helper_scripts bridge.

The Go TUI calls this script to use the repo's shared Python logic
(merge_allowlist, project_image) directly, so the TUI and the egress gateway
never drift. The Go side locates the repo root (dir containing paths.env) and
passes it as argv[1]; helper_scripts is put on sys.path from there.

Commands (argv[2]):
  merge <baseline_dir> <project_dir> <project_id>
      -> {"rules":[{source,kind,raw,host,ports,category}],
          "bounds":[{member_indices,superset_index,id,is_multi}]}
  project_identity <path> -> {"name":..,"id":..}
"""
import json
import os
import sys


def main():
    repo = sys.argv[1]
    cmd = sys.argv[2]
    sys.path.insert(0, os.path.join(repo, "helper_scripts"))

    if cmd == "merge":
        from pathlib import Path
        import merge_allowlist as m
        baseline, project, pid = sys.argv[3], sys.argv[4], sys.argv[5]
        rules = m.load_rules_with_source(Path(baseline), Path(project))
        bounds = m.coverage_bounds(rules)

        def rd(r):
            return {"source": r.source, "kind": r.kind, "raw": r.raw,
                    "host": r.host, "ports": r.ports, "category": r.category}
        print(json.dumps({
            "rules": [rd(r) for r in rules],
            "bounds": [{"member_indices": b.member_indices,
                        "superset_index": b.superset_index,
                        "id": b.id, "is_multi": b.is_multi} for b in bounds],
        }))
    elif cmd == "project_identity":
        import project_image
        name, pid = project_image.project_identity(sys.argv[3])
        print(json.dumps({"name": name, "id": pid}))
    elif cmd == "mounts":
        # Replicates tui/controllers/mounts.py using agent_sandbox_start's
        # constants, so the mount table stays consistent with the launcher.
        from pathlib import Path
        import agent_sandbox_start as s
        prof = json.loads(sys.argv[3])
        env = s.load_paths_env()
        CAD = s.CONTAINER_AGENT_DIR
        NOT_RO = s.AGENT_DIR_NOT_READ_ONLY
        harness = prof["harness"]
        pid = prof["id"]
        root = Path(env["AGENT_SANDBOX_ROOT"])
        pm = Path(env["PROJECT_MOUNTS_DIR"]) / pid
        hproj = pm / harness
        agent_dir = root / harness / "agent"
        home = pm / "home"
        proj_name = prof["project_name"]
        out = []

        def M(container, host, mode, type_, persist):
            out.append({"container": container, "host": host, "mode": mode,
                        "type": type_, "persist": persist})

        M("~", str(home), "rw", "bind", True)
        M(f"~/{proj_name}", prof["project_path"], "rw", "bind", True)
        M(f"~/{proj_name}/.pi", str(hproj / ".pi"), "rw", "bind", True)
        if agent_dir.is_dir():
            for entry in sorted(p.name for p in agent_dir.iterdir()
                                if p.name not in NOT_RO):
                M(f"{CAD}/{entry}", str(agent_dir / entry), "ro", "bind", True)
        M(f"{CAD}/auth.json", str(agent_dir / "auth.json"), "rw", "bind", True)
        M(f"{CAD}/sessions", str(hproj / "sessions"), "rw", "bind", True)
        M(f"{CAD}/trust.json", str(hproj / "trust.json"), "rw", "bind", True)
        conf = root / harness / "persist.conf"
        if conf.is_file():
            for line in conf.read_text().splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split()
                if len(parts) == 2:
                    out.append({"container": parts[1].rstrip("/"),
                                "host": f"-> /harness-store/{parts[0].rstrip('/')}",
                                "mode": "rw", "type": "link", "persist": True})
        flags = prof.get("flags", {}) or {}
        if not flags.get("bypass_egress"):
            gw = Path(env["GATEWAY_DIR"])
            M("/etc/wireguard/wg0.conf",
              str(gw / "instances" / "<instance>" / "wg0.conf"),
              "ro", "bind", False)
            M("/dev/net/tun", "device", "-", "dev", False)
        print(json.dumps(out))
    else:
        print(json.dumps({"error": f"unknown command: {cmd}"}))
        sys.exit(2)


if __name__ == "__main__":
    main()
