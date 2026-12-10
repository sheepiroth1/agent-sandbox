"""Destination address check (nftables) and the name rules both DNS filters use.

See allowlist_rework_plan.md. The rules are per project (every sandbox of a
project has the same allowlist), so everything here is per project. A project
with running sandboxes holds a slot N (1-99, see ProjectSlots); its key is pNN.

- A DNS filter answers only names in the project's domain allowlist (others:
  NXDOMAIN), forwards them to sing-box's DNS (127.0.0.1:5300), and adds every
  returned address to the project's nftables address set for the asked name's
  port group (so CNAME chains work). Two implementations, same behaviour:
    dns_filter_dnsmasq.py  one dnsmasq per project, port 5300 + N (DNS_FILTER=dnsmasq, default)
    dns_filter_builtin.py  one Python process for all projects (DNS_FILTER=builtin)
- nftables: all DNS (port 53, any destination, UDP/TCP) from each sandbox is
  redirected to its project's DNS filter; a new connection from a sandbox is
  accepted only if its destination address + protocol + port is in one of its
  project's sets:
    d_pNN_<g>_4/6  addresses the DNS filter returned for allowed names with port group g
    i_pNN_<g>_4/6  the IP allowlist entries with port group g
  Everything else is logged and dropped. sing-box then checks the name in the
  connection.

This module turns a project's merged allowlist into a ProjectPlan and the plan
into nftables scripts. controller.py decides when to apply them.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

# merge_allowlist: a flat sibling in the gateway container, helper_scripts/ on the host.
_HELP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "helper_scripts")
if os.path.isdir(_HELP) and _HELP not in sys.path:
    sys.path.insert(0, _HELP)
import merge_allowlist as ac

TABLE = "egress_gateway"
DNS_UPSTREAM_PORT = 5300          # sing-box's DNS inbound on 127.0.0.1
# Dropped new connections are sent to this NFLOG group (ulogd2 writes them to
# nft-drops.json for the network log), at most DROP_LOG_RATE per project.
NFLOG_GROUP = 1
DROP_LOG_RATE = "50/second burst 100 packets"
# Project slots: N in 1..99 (the dnsmasq DNS filter listens on 5300 + N).
SLOT_MIN, SLOT_MAX = 1, 99

log = logging.getLogger("egress-controller")


class ProjectSlots:
    """Slot N (SLOT_MIN..SLOT_MAX) of every project that has running sandboxes.

    - A project gets a slot when its first sandbox appears and keeps it while
      any of its sandboxes runs; the slot is released after the last one stops.
    - New slots are handed out in turn after the last one given (1, 2, ... 99,
      then 1 again), skipping slots in use, so a released slot is not reused
      at once.
    - The state is saved in `path` (on the host), so a restarted gateway gives
      every project the slot it had."""

    def __init__(self, path):
        self.path = Path(path) if path else None
        self.last = SLOT_MIN - 1
        self.slots = {}           # project -> slot
        self._load()

    def _load(self):
        if not self.path or not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text())
            slots = {str(k): int(v) for k, v in data.get("slots", {}).items()}
            last = int(data.get("last", SLOT_MIN - 1))
        except (OSError, ValueError, TypeError, AttributeError) as e:
            log.warning("Ignoring project slot state %s: %s", self.path, e)
            return
        valid = {k: v for k, v in slots.items() if SLOT_MIN <= v <= SLOT_MAX}
        if len(set(valid.values())) != len(valid):
            log.warning("Ignoring project slot state %s: a slot is used twice", self.path)
            return
        self.slots = valid
        self.last = last if SLOT_MIN - 1 <= last <= SLOT_MAX else SLOT_MIN - 1
        if self.slots:
            log.info("Restored project slots: %s", ", ".join(
                f"{k}={v}" for k, v in sorted(self.slots.items(), key=lambda kv: kv[1])))

    def _save(self):
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f".{self.path.name}.tmp")
        tmp.write_text(json.dumps({"last": self.last, "slots": self.slots}, indent=2,
                                  sort_keys=True) + "\n")
        os.replace(tmp, self.path)

    def _next_free(self, used):
        size = SLOT_MAX - SLOT_MIN + 1
        for step in range(1, size + 1):
            slot = SLOT_MIN + (self.last - SLOT_MIN + step) % size
            if slot not in used:
                return slot
        return None

    def update(self, projects) -> dict:
        """Give every project in `projects` a slot and release the others.
        Returns project -> slot. Released slots are freed only after the new
        ones are given, so one update never moves a slot between projects."""
        changed = False
        used = set(self.slots.values())
        for project in sorted(set(projects) - set(self.slots)):
            slot = self._next_free(used)
            if slot is None:
                log.error("No free project slot (%d projects run sandboxes); "
                          "project %s gets no DNS filter", SLOT_MAX - SLOT_MIN + 1, project)
                continue
            self.slots[project] = self.last = slot
            used.add(slot)
            changed = True
            log.info("Project %s: slot %d", project, slot)
        for project in [p for p in self.slots if p not in projects]:
            log.info("Project %s: slot %d released (no sandbox left)", project,
                     self.slots.pop(project))
            changed = True
        if changed:
            self._save()
        return {p: self.slots[p] for p in projects if p in self.slots}


def group_id(services) -> str:
    """Stable short name for a set of (protocol, port) pairs, so set names
    survive regenerations. A set covering both protocols keeps the name it had
    before rules had protocols."""
    groups = ac.service_groups(services)
    if len(groups) == 1 and groups[0][0] == ac.PROTOCOLS:
        text = ",".join(str(p) for p in sorted(groups[0][1]))
    else:
        text = ",".join(f"{proto}/{port}" for proto, port in sorted(services))
    return hashlib.sha1(text.encode()).hexdigest()[:8]


def nft_match(services) -> list:
    """nftables matches for a set of (protocol, port) pairs, one per protocol
    group: ['meta l4proto { tcp, udp } th dport { 443 }', 'meta l4proto tcp th dport { 80 }']."""
    out = []
    for protocols, ports in ac.service_groups(services):
        proto = protocols[0] if len(protocols) == 1 else "{ " + ", ".join(protocols) + " }"
        out.append(f"meta l4proto {proto} th dport {nft_ports(ports)}")
    return out


def nft_ports(ports) -> str:
    """{ 22, 443, 9450-9452 } for nftables."""
    ports = sorted(ports)
    parts, start, end = [], ports[0], ports[0]
    for p in ports[1:]:
        if p == end + 1:
            end = p
            continue
        parts.append(str(start) if start == end else f"{start}-{end}")
        start = end = p
    parts.append(str(start) if start == end else f"{start}-{end}")
    return "{ " + ", ".join(parts) + " }"


def is_under(name: str, parent: str) -> bool:
    return name.endswith("." + parent)


@dataclass
class ProjectPlan:
    """What the sandboxes of one project may resolve and reach. Built by build_plan()."""
    project: str
    slot: int
    # Tunnel addresses of the project's sandboxes: [(sandbox id, wg4, wg6 or None)].
    sources: list = field(default_factory=list)
    # Name resolution: an exact name resolves; a wildcard *.p resolves p's
    # subdomains (not p itself, unless p is also exact).
    resolve_exact: set = field(default_factory=set)
    resolve_suffix: set = field(default_factory=set)
    # Address sets: a key k covers k and its subdomains, the most specific key
    # wins (the same rule as dnsmasq's --nftset /k/). key -> port group.
    key_groups: dict = field(default_factory=dict)
    dns_groups: dict = field(default_factory=dict)     # g -> services ((protocol, port) pairs)
    ip_groups: dict = field(default_factory=dict)      # g -> (services, [v4 nets], [v6 nets])

    @property
    def key(self) -> str:
        """pNN: names the project's chain, sets, dnsmasq config and DNS log."""
        return f"p{self.slot:02d}"

    @property
    def chain(self) -> str:
        return f"sb_{self.key}"

    def dns_set(self, g, v):
        return f"d_{self.key}_{g}_{v}"

    def ip_set(self, g, v):
        return f"i_{self.key}_{g}_{v}"

    def addresses(self, has_ipv6=True):
        """[(family, tunnel address)] of every sandbox of the project."""
        out = []
        for _, wg4, wg6 in self.sources:
            out.append(("ip", wg4))
            if wg6 and has_ipv6:
                out.append(("ip6", wg6))
        return out

    def all_sets(self, has_ipv6):
        versions = ("4", "6") if has_ipv6 else ("4",)
        names = {self.dns_set(g, v) for g in self.dns_groups for v in versions}
        names |= {self.ip_set(g, v) for g in self.ip_groups for v in versions}
        return names

    def resolves(self, name: str) -> bool:
        return name in self.resolve_exact or any(is_under(name, s) for s in self.resolve_suffix)

    def group_for(self, name: str):
        best = None
        for key in self.key_groups:
            if (name == key or is_under(name, key)) and (best is None or len(key) > len(best)):
                best = key
        return self.key_groups.get(best) if best else None


def build_plan(project, slot, sandboxes, policy, *, host_names_by_network,
               stand_in_by_real) -> ProjectPlan:
    """policy: singbox_loader.policy_dict() of the project's merged allowlist;
    sandboxes: the project's running sandboxes (sandboxes.json entries)."""
    exact = {d: frozenset(p) for d, p in policy["exact_domains"].items()}
    suffix = {d: frozenset(p) for d, p in policy["domain_suffixes"].items()}
    ip_entries = [(net, frozenset(ports)) for net, ports in policy["ip_port_entries"]]

    # Names of @container-host / @wsl-host: an IP entry for their address also
    # allows the name (clients connect by name, e.g. http://<host>.local:8080).
    for net, ports in ip_entries:
        for name in host_names_by_network.get(net, []):
            exact[name] = exact.get(name, frozenset()) | ports

    plan = ProjectPlan(project, slot, [(s["id"], s["wg_address"], s.get("wg6_address"))
                                       for s in sorted(sandboxes, key=lambda s: s["wg_address"])])
    plan.resolve_exact = {d for d, p in exact.items() if p}
    plan.resolve_suffix = {s for s, p in suffix.items() if p}

    # A key gets the ports of every rule that a name matched by it can be
    # allowed under: its exact entry, its own wildcard, and wildcards above it.
    for k in sorted(set(exact) | set(suffix)):
        ports = exact.get(k, frozenset()) | suffix.get(k, frozenset())
        for p, pp in suffix.items():
            if is_under(k, p):
                ports |= pp
        if not ports:
            continue
        g = group_id(ports)
        plan.dns_groups[g] = ports
        plan.key_groups[k] = g

    # IP allowlist. The container host's link-local address is stored as its
    # stand-in: that is the address the sandbox connects to.
    for net, ports in ip_entries:
        network = ipaddress.ip_network(net, strict=False)
        if network.prefixlen == network.max_prefixlen:
            real = str(network.network_address)
            if real in stand_in_by_real:
                network = ipaddress.ip_network(stand_in_by_real[real])
        g = group_id(ports)
        entry = plan.ip_groups.setdefault(g, (ports, [], []))
        entry[1 if network.version == 4 else 2].append(str(network))
    return plan


# ── nftables scripts ────────────────────────────────────────────────────

def base_table_script(wg_listen_port) -> str:
    """The whole table, created once at gateway start (the caller deletes any old one)."""
    return f"""
table inet {TABLE} {{
    chain prerouting {{
        type nat hook prerouting priority dstnat;
    }}

    chain input {{
        type filter hook input priority 0;
        policy drop;

        iifname "lo" accept
        ct state established,related accept
        # Sandboxes may only reach their project's DNS filter (rules in sandbox_input).
        iifname "wg0" jump sandbox_input
        # sing-box's TUN stack re-injects sandbox connections via tun0 to its local listener.
        iifname "tun0" accept
        udp dport {wg_listen_port} accept

        ip protocol icmp accept
        ip6 nexthdr icmpv6 accept
    }}

    chain sandbox_input {{
    }}

    chain forward {{
        type filter hook forward priority 0;
        policy drop;

        # Sandbox traffic may only pass between wg0 and sing-box's tun0. Anything
        # else (wg0 -> wg0, wg0 -> sandbox networks, wg0 -> host network) would
        # let one sandbox reach another sandbox or bypass sing-box.
        iifname "wg0" oifname "tun0" ct state established,related accept
        iifname "wg0" oifname "tun0" jump sandboxes
        iifname "tun0" oifname "wg0" accept
    }}

    # Address check: source address -> its project's chain (sb_pNN). Unknown source: drop.
    chain sandboxes {{
    }}

    chain output {{
        type filter hook output priority 0;
        policy accept;

        oifname "wg0" ct state new drop
    }}
}}
"""


def project_script(plan: ProjectPlan, previous: ProjectPlan | None, *, has_ipv6,
                   set_timeout) -> str:
    """Create or update one project's sets and chain (one transaction)."""
    t = f"inet {TABLE}"
    versions = ("4", "6") if has_ipv6 else ("4",)
    addr_type = {"4": "ipv4_addr", "6": "ipv6_addr"}
    out = []
    for g in plan.dns_groups:
        for v in versions:
            out.append(f"add set {t} {plan.dns_set(g, v)} "
                       f"{{ type {addr_type[v]}; flags dynamic,timeout; timeout {set_timeout}s; }}")
    for g in plan.ip_groups:
        for v in versions:
            name = plan.ip_set(g, v)
            out.append(f"add set {t} {name} {{ type {addr_type[v]}; flags interval; }}")
            out.append(f"flush set {t} {name}")
            nets = plan.ip_groups[g][1 if v == "4" else 2]
            if nets:
                out.append(f"add element {t} {name} {{ {', '.join(nets)} }}")
    # A DNS group that lost a name: its addresses may belong to that name, so
    # they must be learned again (by the names that still use it).
    if previous:
        for g in plan.dns_groups:
            old_keys = {k for k, og in previous.key_groups.items() if og == g}
            new_keys = {k for k, ng in plan.key_groups.items() if ng == g}
            if old_keys - new_keys:
                for v in versions:
                    out.append(f"flush set {t} {plan.dns_set(g, v)}")

    chain = plan.chain
    out.append(f"add chain {t} {chain}")
    out.append(f"flush chain {t} {chain}")
    for g, ports in sorted(plan.dns_groups.items()):
        for v in versions:
            fam = "ip" if v == "4" else "ip6"
            s = plan.dns_set(g, v)
            for match in nft_match(ports):
                out.append(f"add rule {t} {chain} {fam} daddr @{s} {match} "
                           f"update @{s} {{ {fam} daddr }} accept")
    for g, (ports, v4, v6) in sorted(plan.ip_groups.items()):
        for v in versions:
            fam = "ip" if v == "4" else "ip6"
            for match in nft_match(ports):
                out.append(f"add rule {t} {chain} {fam} daddr @{plan.ip_set(g, v)} "
                           f"{match} accept")
    # Network log: record the drop (prefix "D <pNN> "; netlog.py finds the
    # project from the source address), then drop.
    out.append(f"add rule {t} {chain} meta l4proto {{ tcp, udp }} ct state new "
               f"limit rate {DROP_LOG_RATE} "
               f"log group {NFLOG_GROUP} prefix \"D {plan.key} \"")
    out.append(f"add rule {t} {chain} drop")

    # Sets no longer used by this project.
    if previous:
        for name in sorted(previous.all_sets(has_ipv6) - plan.all_sets(has_ipv6)):
            out.append(f"delete set {t} {name}")
    return "\n".join(out) + "\n"


def dispatch_script(plans: dict, dns_ports: dict, *, has_ipv6) -> str:
    """Rebuild the per-source dispatch, the DNS redirects and the input rules for
    every sandbox of every current project. dns_ports: project -> local port of
    its DNS filter. Applied after the project chains exist."""
    t = f"inet {TABLE}"
    out = [f"flush chain {t} sandboxes", f"flush chain {t} prerouting",
           f"flush chain {t} sandbox_input"]
    v4 = [f"{a} : jump {p.chain}" for p in plans.values()
          for fam, a in p.addresses(has_ipv6) if fam == "ip"]
    v6 = [f"{a} : jump {p.chain}" for p in plans.values()
          for fam, a in p.addresses(has_ipv6) if fam == "ip6"]
    if v4:
        out.append(f"add rule {t} sandboxes ip saddr vmap {{ {', '.join(v4)} }}")
    if v6:
        out.append(f"add rule {t} sandboxes ip6 saddr vmap {{ {', '.join(v6)} }}")
    for p in plans.values():
        port = dns_ports[p.project]
        for fam, addr in p.addresses(has_ipv6):
            # All DNS from the sandbox, to any address, goes to its project's DNS filter.
            out.append(f"add rule {t} prerouting iifname \"wg0\" {fam} saddr {addr} "
                       f"meta l4proto {{ tcp, udp }} th dport 53 redirect to :{port}")
            # And it may reach only that port on the gateway.
            out.append(f"add rule {t} sandbox_input {fam} saddr {addr} "
                       f"meta l4proto {{ tcp, udp }} th dport {port} accept")
    return "\n".join(out) + "\n"


def remove_script(plan: ProjectPlan, *, has_ipv6) -> str:
    """Delete a project's chain and sets. Apply after dispatch_script without it."""
    t = f"inet {TABLE}"
    out = [f"flush chain {t} {plan.chain}", f"delete chain {t} {plan.chain}"]
    out += [f"delete set {t} {name}" for name in sorted(plan.all_sets(has_ipv6))]
    return "\n".join(out) + "\n"


def nft_apply(script: str):
    result = subprocess.run(["nft", "-f", "-"], input=script, text=True, capture_output=True)
    if result.returncode != 0:
        raise RuntimeError(f"nft failed: {result.stderr.strip()}\n--- script ---\n{script}")
