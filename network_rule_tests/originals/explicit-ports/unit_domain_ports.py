#!/usr/bin/env python3
"""Offline check of controller.py domain:port parsing and rule-set generation (no containers)."""
import importlib.util
import json
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
tmp = Path(tempfile.mkdtemp(prefix="nrt-unit-"))

# controller.py imports watchdog at module level; stub it so this runs on the host.
for name in ("watchdog", "watchdog.observers", "watchdog.events"):
    sys.modules[name] = types.ModuleType(name)
sys.modules["watchdog.observers"].Observer = object
sys.modules["watchdog.events"].FileSystemEventHandler = object

import os
os.environ.update({
    "BASELINE_DIR": str(tmp / "base"), "PROJECT_DIR": str(tmp / "proj"),
    "MERGED_DIR": str(tmp / "merged"), "RUNTIME_DIR": str(tmp / "rt"),
})
spec = importlib.util.spec_from_file_location("controller", ROOT / "egress/gateway/scripts/controller.py")
c = importlib.util.module_from_spec(spec)
spec.loader.exec_module(c)

(tmp / "base").mkdir()
(tmp / "proj/agent1").mkdir(parents=True)
(tmp / "rt/rules").mkdir(parents=True)
(tmp / "base/allowed_domains.txt").write_text("github.com\n*.npmjs.org\n")
(tmp / "base/allowed_ips.txt").write_text("")
(tmp / "proj/agent1/allowed_domains.txt").write_text(
    "single.nrt.test:9443\nrange.nrt.test:9450-9452\nmulti.nrt.test:9460,9462\n*.wild.nrt.test:9470\ngithub.com:8443\n")
(tmp / "proj/agent1/allowed_ips.txt").write_text("")

agents = [{"id": "agent1", "wg_address": "10.100.0.9", "wg_public_key": "x", "wg6_address": None}]
c.write_combined_rule_set(agents, c.compile_policies(agents))
rules = json.loads((tmp / "rt/rules/agent-allow.json").read_text())["rules"]
for r in rules:
    print(json.dumps(r))

def ports_for(domain):
    """Ports the rule set allows for a domain; "all" if a matching rule has no port condition."""
    ports = set()
    for r in rules:
        if domain in r.get("domain", []) or any(domain.endswith(s) for s in r.get("domain_suffix", [])):
            if "port" not in r:
                return "all"
            ports.update(r["port"])
    return sorted(ports)

checks = {
    "github.com": "all",            # "github.com" (all ports) + "github.com:8443" -> all
    "x.npmjs.org": "all",
    "single.nrt.test": [9443],
    "range.nrt.test": [9450, 9451, 9452],
    "multi.nrt.test": [9460, 9462],
    "a.wild.nrt.test": [9470],
}
ok = True
for domain, want in checks.items():
    got = ports_for(domain)
    status = "PASS" if got == want else "FAIL"
    ok &= got == want
    print(f"{status}  {domain:<18} ports={got} expected={want}")
print("merged file:\n" + (tmp / "merged/agent1/allowed_domains.txt").read_text())
sys.exit(0 if ok else 1)
