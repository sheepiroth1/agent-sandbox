#!/usr/bin/env python3
"""Offline check of controller.py allowlist parsing and rule-set generation (no containers).

Ports are required: an entry without ports must allow nothing.
"""
import importlib.util
import json
import os
import re
import sys
import tempfile
import types
from pathlib import Path

# Importing controller.py would leave __pycache__/ in egress/gateway/scripts/,
# which makes image_build/egress/build.sh fail (it copies files only).
sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[2]   # tests/unit -> the repo
tmp = Path(tempfile.mkdtemp(prefix="nrt-unit-"))

# controller.py imports watchdog at module level; stub it so this runs on the host.
for name in ("watchdog", "watchdog.observers", "watchdog.events"):
    sys.modules[name] = types.ModuleType(name)
sys.modules["watchdog.observers"].Observer = object
sys.modules["watchdog.events"].FileSystemEventHandler = object

os.environ.update({
    "BASELINE_DIR": str(tmp / "base"), "PROJECT_DIR": str(tmp / "proj"),
    "MERGED_DIR": str(tmp / "merged"), "RUNTIME_DIR": str(tmp / "rt"),
    "WSL_HOST_IP": "172.20.192.1", "WSL_HOST_NAME": "wsl.nrt.local",
})
spec = importlib.util.spec_from_file_location("controller", ROOT / "egress/gateway/scripts/controller.py")
c = importlib.util.module_from_spec(spec)
spec.loader.exec_module(c)

(tmp / "base").mkdir()
(tmp / "proj/sandbox1").mkdir(parents=True)
(tmp / "rt/rules").mkdir(parents=True)
(tmp / "base/allowed_domains.conf").write_text("github.com:443/tcp\n*.npmjs.org:443/tcp\nnoport.nrt.test\n")
(tmp / "base/allowed_ips.conf").write_text("@wsl-host:8080/tcp\n192.0.2.7\n[2001:db8::7]\n")
(tmp / "proj/sandbox1/allowed_domains.conf").write_text(
    "single.nrt.test:9443/tcp\nrange.nrt.test:9450-9452/tcp\nmulti.nrt.test:9460,9462/tcp\n"
    "*.wild.nrt.test:9470/tcp\ngithub.com:8443/tcp\n*.noport-wild.nrt.test\n"
    "udp.nrt.test:9480/udp\ntcp.nrt.test:9490/tcp\nboth.nrt.test:9495/tcp,udp\n"
    "noproto.nrt.test:9496\n")
(tmp / "proj/sandbox1/allowed_ips.conf").write_text(
    "198.51.100.1:22/tcp\n198.51.100.1\n198.51.100.9:5353/udp\n")
# Category files: *.conf is loaded; anything else (.conf.off, .txt, hidden) is ignored.
for kind in ("domains", "ips"):
    (tmp / f"base/allowed_{kind}.d").mkdir()
    (tmp / f"proj/sandbox1/allowed_{kind}.d").mkdir()
(tmp / "base/allowed_domains.d/cat-on.conf").write_text("cat-on.nrt.test:443/tcp\ngithub.com:8080/tcp\n")
(tmp / "base/allowed_domains.d/cat-off.conf.off").write_text("cat-off.nrt.test:443/tcp\n")
(tmp / "base/allowed_domains.d/cat-txt.txt").write_text("cat-txt.nrt.test:443/tcp\n")
# The old main file name (.txt) is no longer read.
(tmp / "base/allowed_domains.txt").write_text("legacy-txt.nrt.test:443/tcp\n")
(tmp / "base/allowed_domains.d/.cat-hidden.conf").write_text("cat-hidden.nrt.test:443/tcp\n")
(tmp / "proj/sandbox1/allowed_domains.d/proj-cat.conf").write_text("*.proj-cat.nrt.test:9443/tcp\n")
(tmp / "base/allowed_ips.d/cat-ip.conf").write_text("203.0.113.5:53/tcp\n@wsl-host:8081/tcp\n")
(tmp / "base/allowed_ips.d/cat-ip-off.conf.off").write_text("203.0.113.6:53/tcp\n")
(tmp / "proj/sandbox1/allowed_ips.d/proj-ip.conf").write_text("198.51.100.1:2222/tcp\n")

sandboxes = [{"id": "sandbox1", "project": "sandbox1", "wg_address": "10.100.0.9", "wg_public_key": "x", "wg6_address": None}]
policies = c.compile_policies(sandboxes)
c.sl.write_rule_set(sandboxes, policies, tmp / "rt" / "rules")
domain_rules = json.loads((tmp / f"rt/rules/{c.sl.DOMAIN_RULE_SET}.json").read_text())["rules"]
# The IP allowlist is enforced by nftables (address_check.py): read it from the plan.
# Project "sandbox1" in slot 9 (its DNS filter port is 5309).
plan = c.addr.build_plan(
    "sandbox1", 9, sandboxes, policies["sandbox1"], host_names_by_network=c.host_names_by_network(),
    stand_in_by_real={})
ip_rules = [{"ip_cidr": [n if "/" in n else f"{n}/32" for n in v4 + v6],
             "port": sorted({port for _, port in svcs})}
            for svcs, v4, v6 in plan.ip_groups.values()]
rules = domain_rules + ip_rules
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
    # Separate checks: no IP condition in a domain rule; no IP rule set file for sing-box.
    ("domain rule set has no ip_cidr", any("ip_cidr" in r for r in domain_rules), False),
    ("no sing-box IP rule set file", (tmp / "rt/rules/sandbox-allow-ip.json").exists(), False),
    # @wsl-host:8080 also allows the WSL host name (clients connect by name).
    ("@wsl-host name allowed as a domain", domain_ports("wsl.nrt.local"), [8080, 8081]),
    # Names are rejected when not allowed; IP literals sniffed from HTTP Host are not names.
    ("regex: name", bool(re.fullmatch(c.DOMAIN_NAME_REGEX, "example.com")), True),
    ("regex: IPv4 literal", bool(re.fullmatch(c.DOMAIN_NAME_REGEX, "10.89.77.10")), False),
    ("regex: IPv6 literal", bool(re.fullmatch(c.DOMAIN_NAME_REGEX, "fd00::10")), False),
    ("regex: name with digits", bool(re.fullmatch(c.DOMAIN_NAME_REGEX, "1password.com")), True),
]

# ── shared plan, dnsmasq config, built-in filter, nftables script ─────────
sys.path.insert(0, str(ROOT / "egress/gateway/scripts"))
import dns_filter_dnsmasq as fd
import dns_filter_builtin as fb
conf = fd.dnsmasq_conf(plan, listen4="10.100.0.1", listen6=None, has_ipv6=False).splitlines()
up = f"127.0.0.1#{c.addr.DNS_UPSTREAM_PORT}"


def key_ports(key):
    g = plan.key_groups.get(key)
    return sorted({port for _, port in plan.dns_groups[g]}) if g else []


def group_ports(name):
    g = plan.group_for(name)
    return sorted({port for _, port in plan.dns_groups[g]}) if g else []


def singbox_rule(domain):
    return next((r for r in domain_rules if domain in r.get("domain", [])), {})


checks += [
    # Name rules the built-in filter uses (plan.resolves) - same as the dnsmasq lines below.
    ("plan: exact name resolves", plan.resolves("github.com"), True),
    ("plan: subdomain of exact-only name does not", plan.resolves("a.single.nrt.test"), False),
    ("plan: wildcard subdomain resolves", plan.resolves("a.wild.nrt.test"), True),
    ("plan: deeper wildcard subdomain resolves", plan.resolves("x.a.wild.nrt.test"), True),
    ("plan: wildcard apex does not", plan.resolves("wild.nrt.test"), False),
    ("plan: no-port entry does not", plan.resolves("noport.nrt.test"), False),
    ("plan: unlisted does not", plan.resolves("example.com"), False),
    ("plan: @wsl-host name resolves", plan.resolves("wsl.nrt.local"), True),
    ("plan: set for a wildcard subdomain", group_ports("a.wild.nrt.test"), [9470]),
    ("plan: set for an exact name", group_ports("github.com"), [443, 8080, 8443]),
    ("dnsmasq: port 5300 + project slot", fd.dns_port(plan), 5309),
    ("dnsmasq: cache off (every lookup re-adds)", "cache-size=0" in conf, True),
    ("dnsmasq: everything else NXDOMAIN, last line", conf[-1], "address=/#/"),
    ("dnsmasq: exact name forwarded", f"server=/github.com/{up}" in conf, True),
    ("dnsmasq: exact-only name refuses subdomains", "address=/*.single.nrt.test/" in conf, True),
    ("dnsmasq: wildcard forwards subdomains only", f"server=/*.wild.nrt.test/{up}" in conf, True),
    ("dnsmasq: wildcard apex not forwarded", any(l.startswith("server=/wild.nrt.test/") for l in conf), False),
    ("dnsmasq: no-port entry not forwarded", any("noport.nrt.test" in l for l in conf), False),
    ("dnsmasq: @wsl-host name forwarded", f"server=/wsl.nrt.local/{up}" in conf, True),
    ("nftset ports github.com", key_ports("github.com"), [443, 8080, 8443]),
    ("nftset ports wildcard key wild.nrt.test", key_ports("wild.nrt.test"), [9470]),
    ("nftset ports @wsl-host name", key_ports("wsl.nrt.local"), [8080, 8081]),
    ("nftset line per key, both into the group's set",
     sum(1 for l in conf if l.startswith("nftset=/")), len(plan.key_groups)),
]
marks = {g: i + 1 for i, g in enumerate(sorted(plan.dns_groups))}
script = c.addr.project_script(plan, None, has_ipv6=False, set_timeout=3600, marks=marks)
script_dnsmasq = c.addr.project_script(plan, None, has_ipv6=False, set_timeout=3600, marks=marks,
                                       refresh_on_new=True)
dispatch = c.addr.dispatch_script({"sandbox1": plan}, {"sandbox1": 5309}, has_ipv6=False)
builtin_dispatch = c.addr.dispatch_script({"sandbox1": plan}, {"sandbox1": fb.BUILTIN_PORT},
                                        has_ipv6=False)


def dns_msg(name, qtype=1, qid=0x1234):
    import struct as _s
    q = _s.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0)
    q += b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\x00"
    return q + _s.pack(">HH", qtype, 1)


def cname_reply(query, cname_target, address):
    """Reply: CNAME to target, then target's A record (owner = target)."""
    import struct as _s
    def enc(n):
        return b"".join(bytes([len(p)]) + p.encode() for p in n.split(".")) + b"\x00"
    head = query[:2] + b"\x81\x80" + _s.pack(">HHHH", 1, 2, 0, 0) + query[12:]
    rr1 = b"\xc0\x0c" + _s.pack(">HHIH", 5, 1, 60, len(enc(cname_target))) + enc(cname_target)
    rr2 = enc(cname_target) + _s.pack(">HHIH", 1, 1, 60, 4) + bytes(map(int, address.split(".")))
    return head + rr1 + rr2


q = dns_msg("files.example.test")
qname, qtype, qend = fb.parse_question(q)
nx = fb.nxdomain(q, qend)
checks += [
    ("builtin: parse question", (qname, qtype), ("files.example.test", 1)),
    ("builtin: NXDOMAIN keeps id and question", (nx[:2], nx[3] & 0x0F, nx[12:]), (q[:2], 3, q[12:])),
    ("builtin: CNAME chain addresses",
     fb.answer_addresses(cname_reply(q, "edge.cdn.test", "151.101.0.223")), ["151.101.0.223"]),
    ("nft: builtin mode redirects to the shared port",
     f"th dport 53 redirect to :{fb.BUILTIN_PORT}" in builtin_dispatch, True),
]
checks += [
    ("nft: chain ends with drop", script.strip().splitlines()[-1], "add rule inet egress_gateway sb_p09 drop"),
    ("nft: open connections of each DNS group pass on their mark",
     sum(l.endswith(f"ct mark {m:#x} accept") for l in script.splitlines() for m in marks.values()),
     len(marks)),
    ("nft: new connections need the set and get the mark",
     all("ct state new ip daddr @d_p09_" in l and "ct mark set 0x" in l
         for l in script.splitlines() if "daddr @d_p09_" in l), True),
    ("nft: traffic never renews an address (builtin: only DNS answers)", "update @" in script, False),
    ("nft: dnsmasq mode: a new connection renews it", "update @d_p09_" in script_dnsmasq, True),
    ("nft: DNS sets dynamic,timeout", "flags dynamic,timeout; timeout 3600s" in script, True),
    ("nft: IP set holds 198.51.100.1", "198.51.100.1" in script, True),
    ("nft: no-port IP entry absent", "192.0.2.7" in script, False),
    ("nft: DNS redirect to the sandbox's dnsmasq",
     'ip saddr 10.100.0.9 meta l4proto { tcp, udp } th dport 53 redirect to :5309' in dispatch, True),
    ("nft: sandbox dispatch by source", "10.100.0.9 : jump sb_p09" in dispatch, True),
    # Protocols: no suffix = both; /udp or /tcp limits the rule to that protocol.
    ("proto: no protocol -> no sing-box rule", singbox_rule("noproto.nrt.test"), {}),
    ("proto: no protocol -> does not resolve", plan.resolves("noproto.nrt.test"), False),
    ("proto: no protocol -> not in nftables", "9496" in script, False),
    ("proto: sing-box rule /tcp only", singbox_rule("github.com").get("network"), ["tcp"]),
    ("proto: sing-box rule /udp", singbox_rule("udp.nrt.test").get("network"), ["udp"]),
    ("proto: sing-box rule /tcp", singbox_rule("tcp.nrt.test").get("network"), ["tcp"]),
    ("proto: sing-box rule /tcp,udp has no network", "network" in singbox_rule("both.nrt.test"), False),
    ("proto: nft tcp", "meta l4proto tcp th dport { 443, 8080, 8443 }" in script, True),
    ("proto: nft both protocols", "meta l4proto { tcp, udp } th dport { 9495 }" in script, True),
    ("proto: nft DNS set udp only", "meta l4proto udp th dport { 9480 } ct mark set" in script, True),
    ("proto: nft DNS set tcp only", "meta l4proto tcp th dport { 9490 } ct mark set" in script, True),
    ("proto: nft IP set udp only", "meta l4proto udp th dport { 5353 } accept" in script, True),
    ("proto: tcp and udp rules get different sets",
     plan.group_for("udp.nrt.test") != plan.group_for("tcp.nrt.test"), True),
    ("proto: merged file keeps the suffix",
     "udp.nrt.test:9480/udp" in (tmp / "merged/sandbox1/allowed_domains.conf").read_text(), True),
    ("proto: merged file writes tcp,udp", "both.nrt.test:9495/tcp,udp" in
     (tmp / "merged/sandbox1/allowed_domains.conf").read_text(), True),
]
ok = True
for name, got, want in checks:
    status = "PASS" if got == want else "FAIL"
    ok &= got == want
    print(f"{status}  {name:<52} got={got} expected={want}")
print("merged domains:\n" + (tmp / "merged/sandbox1/allowed_domains.conf").read_text())
print("merged IPs:\n" + (tmp / "merged/sandbox1/allowed_ips.conf").read_text())
sys.exit(0 if ok else 1)
