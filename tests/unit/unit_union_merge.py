#!/usr/bin/env python3
"""Offline check of the baseline+project union merge and normalization
(controller.py), with no precedence: the effective rule for an overlapping
entry is the UNION of the two port sets, which equals the broader (less
restrictive) side. Disjoint entries are all kept.

Cases covered:
  1. global more restrictive than project  -> merged == project's (broader) ports
  2. project more restrictive than global  -> merged == global's  (broader) ports
  3. no overlap                            -> both rules survive (more rules)
"""
import importlib.util
import os
import sys
import tempfile
import types
from pathlib import Path

# Importing controller.py would leave __pycache__/ in egress/gateway/scripts/,
# which makes image_build/egress/build.sh fail (it copies files only).
sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[2]   # tests/unit -> the repo
tmp = Path(tempfile.mkdtemp(prefix="nrt-union-"))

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

(tmp / "base").mkdir(parents=True)
(tmp / "proj/sandbox1").mkdir(parents=True)
(tmp / "rt/rules").mkdir(parents=True)

# ── baseline (global) rules ────────────────────────────────────────────────
#   Case 1: 10.0.10.0/24 :443            (subset of project -> narrower)
#   Case 2: 10.0.20.0/24 :80,443         (superset of project -> broader)
#   Case 3: 10.0.30.0/24 :443            (disjoint from every project CIDR)
(tmp / "base/allowed_ips.conf").write_text(
    "10.0.10.0/24:443\n"      # case 1: global narrower
    "10.0.20.0/24:80,443\n"   # case 2: global broader
    "10.0.30.0/24:443\n"      # case 3: global-only
)
(tmp / "base/allowed_domains.conf").write_text(
    "api1.nrt.test:443\n"     # case 1: global narrower
    "api2.nrt.test:80,443\n"  # case 2: global broader
    "only-global.nrt.test:443\n"  # case 3: global-only
)

# ── project rules ──────────────────────────────────────────────────────────
#   Case 1: 10.0.10.0/24 :80,443         (broader -> merged == {80,443})
#   Case 2: 10.0.20.0/24 :443            (narrower -> merged == {80,443})
#   Case 3: 10.9.0.0/24  :443            (disjoint, non-adjacent -> kept)
(tmp / "proj/sandbox1/allowed_ips.conf").write_text(
    "10.0.10.0/24:80,443\n"
    "10.0.20.0/24:443\n"
    "10.9.0.0/24:443\n"
)
(tmp / "proj/sandbox1/allowed_domains.conf").write_text(
    "api1.nrt.test:80,443\n"
    "api2.nrt.test:443\n"
    "only-proj.nrt.test:443\n"
)

sandboxes = [{"id": "sandbox1", "project": "sandbox1", "wg_address": "10.100.0.9",
           "wg_public_key": "x", "wg6_address": None}]
policies = c.compile_policies(sandboxes)
pol = policies["sandbox1"]

ip_entries = dict(pol["ip_port_entries"])          # cidr -> sorted port list
exact_domains = pol["exact_domains"]               # domain -> frozenset(ports)


def ip_ports(cidr):
    return ip_entries.get(cidr, [])


def dom_ports(domain):
    return sorted(exact_domains.get(domain, frozenset()))


checks = [
    # Case 1: global more restrictive -> union equals project's (broader) set.
    ("[1] ip 10.0.10.0/24 union == project (broader)", ip_ports("10.0.10.0/24"), [80, 443]),
    ("[1] dom api1.nrt.test union == project (broader)", dom_ports("api1.nrt.test"), [80, 443]),
    # Case 2: project more restrictive -> union equals global's (broader) set.
    ("[2] ip 10.0.20.0/24 union == global (broader)", ip_ports("10.0.20.0/24"), [80, 443]),
    ("[2] dom api2.nrt.test union == global (broader)", dom_ports("api2.nrt.test"), [80, 443]),
    # Case 3: no overlap -> both the global-only and project-only rules survive.
    ("[3] ip global-only 10.0.30.0/24 kept", ip_ports("10.0.30.0/24"), [443]),
    ("[3] ip project-only 10.9.0.0/24 kept", ip_ports("10.9.0.0/24"), [443]),
    ("[3] dom global-only kept", dom_ports("only-global.nrt.test"), [443]),
    ("[3] dom project-only kept", dom_ports("only-proj.nrt.test"), [443]),
    # Counts: 4 distinct IP CIDRs and 4 distinct exact domains survive.
    ("[3] ip entry count (all kept)", sorted(ip_entries), [
        "10.0.10.0/24", "10.0.20.0/24", "10.0.30.0/24", "10.9.0.0/24"]),
    ("[3] domain entry count (all kept)",
     sorted(exact_domains),
     ["api1.nrt.test", "api2.nrt.test", "only-global.nrt.test", "only-proj.nrt.test"]),
]

ok = True
for name, got, want in checks:
    status = "PASS" if got == want else "FAIL"
    ok &= got == want
    print(f"{status}  {name:<46} got={got} expected={want}")

print("\nmerged IPs:\n" + (tmp / "merged/sandbox1/allowed_ips.conf").read_text())
print("merged domains:\n" + (tmp / "merged/sandbox1/allowed_domains.conf").read_text())
sys.exit(0 if ok else 1)
