#!/usr/bin/env python3
"""Offline check of controller.py allowlist parsing and rule-set generation (no containers).

Ports are required: an entry without ports must allow nothing.
"""
import importlib.util
import json
import os
import sys
import tempfile
import types
from pathlib import Path

# Importing controller.py would leave __pycache__/ in egress/gateway/scripts/,
# which makes image_build/egress/build.sh fail (it copies files only).
sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parent.parent
tmp = Path(tempfile.mkdtemp(prefix="nrt-unit-"))

# controller.py imports watchdog at module level; stub it so this runs on the host.
for name in ("watchdog", "watchdog.observers", "watchdog.events"):
    sys.modules[name] = types.ModuleType(name)
sys.modules["watchdog.observers"].Observer = object
sys.modules["watchdog.events"].FileSystemEventHandler = object

os.environ.update({
    "BASELINE_DIR": str(tmp / "base"), "PROJECT_DIR": str(tmp / "proj"),
    "MERGED_DIR": str(tmp / "merged"), "RUNTIME_DIR": str(tmp / "rt"),
    "WSL_HOST_IP": "172.20.192.1",
})
spec = importlib.util.spec_from_file_location("controller", ROOT / "egress/gateway/scripts/controller.py")
c = importlib.util.module_from_spec(spec)
spec.loader.exec_module(c)

(tmp / "base").mkdir()
(tmp / "proj/sandbox1").mkdir(parents=True)
(tmp / "rt/rules").mkdir(parents=True)
(tmp / "base/allowed_domains.conf").write_text("github.com:443\n*.npmjs.org:443\nnoport.nrt.test\n")
(tmp / "base/allowed_ips.conf").write_text("@wsl-host:8080\n192.0.2.7\n[2001:db8::7]\n")
(tmp / "proj/sandbox1/allowed_domains.conf").write_text(
    "single.nrt.test:9443\nrange.nrt.test:9450-9452\nmulti.nrt.test:9460,9462\n"
    "*.wild.nrt.test:9470\ngithub.com:8443\n*.noport-wild.nrt.test\n")
(tmp / "proj/sandbox1/allowed_ips.conf").write_text("198.51.100.1:22\n198.51.100.1\n")
# Category files: *.conf is loaded; anything else (.conf.off, .txt, hidden) is ignored.
for kind in ("domains", "ips"):
    (tmp / f"base/allowed_{kind}.d").mkdir()
    (tmp / f"proj/sandbox1/allowed_{kind}.d").mkdir()
(tmp / "base/allowed_domains.d/cat-on.conf").write_text("cat-on.nrt.test:443\ngithub.com:8080\n")
(tmp / "base/allowed_domains.d/cat-off.conf.off").write_text("cat-off.nrt.test:443\n")
(tmp / "base/allowed_domains.d/cat-txt.txt").write_text("cat-txt.nrt.test:443\n")
# The old main file name (.txt) is no longer read.
(tmp / "base/allowed_domains.txt").write_text("legacy-txt.nrt.test:443\n")
(tmp / "base/allowed_domains.d/.cat-hidden.conf").write_text("cat-hidden.nrt.test:443\n")
(tmp / "proj/sandbox1/allowed_domains.d/proj-cat.conf").write_text("*.proj-cat.nrt.test:9443\n")
(tmp / "base/allowed_ips.d/cat-ip.conf").write_text("203.0.113.5:53\n@wsl-host:8081\n")
(tmp / "base/allowed_ips.d/cat-ip-off.conf.off").write_text("203.0.113.6:53\n")
(tmp / "proj/sandbox1/allowed_ips.d/proj-ip.conf").write_text("198.51.100.1:2222\n")

sandboxes = [{"id": "sandbox1", "project": "sandbox1", "wg_address": "10.100.0.9", "wg_public_key": "x", "wg6_address": None}]
policies = c.compile_policies(sandboxes)
c.sl.write_rule_set(sandboxes, policies, tmp / "rt" / "rules")
rules = json.loads((tmp / "rt/rules/sandbox-allow.json").read_text())["rules"]
for r in rules:
    print(json.dumps(r))


def domain_ports(domain):
    ports = set()
    for r in rules:
        if domain in r.get("domain", []) or any(domain.endswith(s) for s in r.get("domain_suffix", [])):
            if "port" not in r:
                return "ALL (rule without port)"
            ports.update(r["port"])
    return sorted(ports)


def ip_ports(cidr):
    ports = set()
    for r in rules:
        if cidr in r.get("ip_cidr", []):
            if "port" not in r:
                return "ALL (rule without port)"
            ports.update(r["port"])
    return sorted(ports)


checks = [
    ("domain github.com (443 + 8443 + category 8080)", domain_ports("github.com"), [443, 8080, 8443]),
    ("category .conf loaded (baseline)", domain_ports("cat-on.nrt.test"), [443]),
    ("category .conf loaded (project, wildcard)", domain_ports("a.proj-cat.nrt.test"), [9443]),
    ("category .conf.off ignored", domain_ports("cat-off.nrt.test"), []),
    ("category .txt in .d/ ignored", domain_ports("cat-txt.nrt.test"), []),
    ("old allowed_domains.txt ignored", domain_ports("legacy-txt.nrt.test"), []),
    ("category hidden file ignored", domain_ports("cat-hidden.nrt.test"), []),
    ("ip category .conf loaded", ip_ports("203.0.113.5/32"), [53]),
    ("ip category .conf.off ignored", ip_ports("203.0.113.6/32"), []),
    ("ip @wsl-host in category adds 8081", ip_ports("172.20.192.1/32"), [8080, 8081]),
    ("ip project category adds 2222 to 22", ip_ports("198.51.100.1/32"), [22, 2222]),
    ("domain x.npmjs.org", domain_ports("x.npmjs.org"), [443]),
    ("domain single.nrt.test", domain_ports("single.nrt.test"), [9443]),
    ("domain range.nrt.test", domain_ports("range.nrt.test"), [9450, 9451, 9452]),
    ("domain multi.nrt.test", domain_ports("multi.nrt.test"), [9460, 9462]),
    ("domain a.wild.nrt.test", domain_ports("a.wild.nrt.test"), [9470]),
    ("domain noport.nrt.test (no port -> nothing)", domain_ports("noport.nrt.test"), []),
    ("domain a.noport-wild.nrt.test (no port -> nothing)", domain_ports("a.noport-wild.nrt.test"), []),
    ("ip 192.0.2.7 (no port -> nothing)", ip_ports("192.0.2.7/32"), []),
    ("ip [2001:db8::7] (no port -> nothing)", ip_ports("2001:db8::7/128"), []),
    ("every rule has a port condition", all("port" in r for r in rules), True),
]
ok = True
for name, got, want in checks:
    status = "PASS" if got == want else "FAIL"
    ok &= got == want
    print(f"{status}  {name:<52} got={got} expected={want}")
print("merged domains:\n" + (tmp / "merged/sandbox1/allowed_domains.conf").read_text())
print("merged IPs:\n" + (tmp / "merged/sandbox1/allowed_ips.conf").read_text())
sys.exit(0 if ok else 1)
