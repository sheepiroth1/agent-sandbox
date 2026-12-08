"""Destination address check (nftables) and the name rules both DNS filters use.

See allowlist_rework_plan.md. For each sandbox:

- A DNS filter answers only names in the sandbox's domain allowlist (others:
  NXDOMAIN), forwards them to sing-box's DNS (127.0.0.1:5300), and adds every
  returned address to the sandbox's nftables address set for the asked name's
  port group (so CNAME chains work). Two implementations, same behaviour:
    dns_filter_dnsmasq.py  one dnsmasq per sandbox (DNS_FILTER=dnsmasq, default)
    dns_filter_builtin.py    one Python process for all sandboxes (DNS_FILTER=builtin)
- nftables: all DNS (port 53, any destination, UDP/TCP) from the sandbox is
  redirected to the DNS filter; a new connection from the sandbox is accepted
  only if its destination address + port is in one of the sandbox's sets:
    d_<id>_<g>_4/6  addresses the DNS filter returned for allowed names with port group g
    i_<id>_<g>_4/6  its IP allowlist entries with port group g
  Everything else is dropped. sing-box then checks the name in the connection.

This module is pure: it turns a sandbox's merged allowlist into a SandboxPlan
and the plan into nftables scripts. controller.py decides when to apply them.
"""
from __future__ import annotations

import hashlib
import ipaddress
import subprocess
from dataclasses import dataclass, field

TABLE = "egress_gateway"
DNS_UPSTREAM_PORT = 5300          # sing-box's DNS inbound on 127.0.0.1
# Dropped new connections are sent to this NFLOG group (ulogd2 writes them to
# nft-drops.json for the network log), at most DROP_LOG_RATE per sandbox.
NFLOG_GROUP = 1
DROP_LOG_RATE = "50/second burst 100 packets"


def group_id(ports) -> str:
    """Stable short name for a port set, so set names survive regenerations."""
    text = ",".join(str(p) for p in sorted(ports))
    return hashlib.sha1(text.encode()).hexdigest()[:8]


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
class SandboxPlan:
    """What one sandbox may resolve and reach. Built by build_plan()."""
    sandbox_id: str
    wg4: str
    wg6: str | None
    # Name resolution: an exact name resolves; a wildcard *.p resolves p's
    # subdomains (not p itself, unless p is also exact).
    resolve_exact: set = field(default_factory=set)
    resolve_suffix: set = field(default_factory=set)
    # Address sets: a key k covers k and its subdomains, the most specific key
    # wins (the same rule as dnsmasq's --nftset /k/). key -> port group.
    key_groups: dict = field(default_factory=dict)
    dns_groups: dict = field(default_factory=dict)     # g -> frozenset(ports)
    ip_groups: dict = field(default_factory=dict)      # g -> (ports, [v4 nets], [v6 nets])

    def dns_set(self, g, v):
        return f"d_{self.sandbox_id}_{g}_{v}"

    def ip_set(self, g, v):
        return f"i_{self.sandbox_id}_{g}_{v}"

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


def build_plan(sandbox, policy, *, host_names_by_network, stand_in_by_real) -> SandboxPlan:
    """policy: singbox_loader.policy_dict() of the sandbox's merged allowlist."""
    exact = {d: frozenset(p) for d, p in policy["exact_domains"].items()}
    suffix = {d: frozenset(p) for d, p in policy["domain_suffixes"].items()}
    ip_entries = [(net, frozenset(ports)) for net, ports in policy["ip_port_entries"]]

    # Names of @container-host / @wsl-host: an IP entry for their address also
    # allows the name (clients connect by name, e.g. http://<host>.local:8080).
    for net, ports in ip_entries:
        for name in host_names_by_network.get(net, []):
            exact[name] = exact.get(name, frozenset()) | ports

    plan = SandboxPlan(sandbox["id"], sandbox["wg_address"], sandbox.get("wg6_address"))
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
        # Sandboxes may only reach their DNS filter (rules in sandbox_input).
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

    # Address check, per sandbox (sb_<id> chains). Unknown source: drop.
    chain sandboxes {{
    }}

    chain output {{
        type filter hook output priority 0;
        policy accept;

        oifname "wg0" ct state new drop
    }}
}}
"""


def sandbox_script(plan: SandboxPlan, previous: SandboxPlan | None, *, has_ipv6,
                   set_timeout) -> str:
    """Create or update one sandbox's sets and chain (one transaction)."""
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

    chain = f"sb_{plan.sandbox_id}"
    out.append(f"add chain {t} {chain}")
    out.append(f"flush chain {t} {chain}")
    for g, ports in sorted(plan.dns_groups.items()):
        for v in versions:
            fam = "ip" if v == "4" else "ip6"
            s = plan.dns_set(g, v)
            out.append(f"add rule {t} {chain} {fam} daddr @{s} th dport {nft_ports(ports)} "
                       f"update @{s} {{ {fam} daddr }} accept")
    for g, (ports, v4, v6) in sorted(plan.ip_groups.items()):
        for v in versions:
            fam = "ip" if v == "4" else "ip6"
            out.append(f"add rule {t} {chain} {fam} daddr @{plan.ip_set(g, v)} "
                       f"th dport {nft_ports(ports)} accept")
    # Network log: record the drop (prefix "D <sandbox id> "), then drop.
    out.append(f"add rule {t} {chain} meta l4proto {{ tcp, udp }} ct state new "
               f"limit rate {DROP_LOG_RATE} "
               f"log group {NFLOG_GROUP} prefix \"D {plan.sandbox_id} \"")
    out.append(f"add rule {t} {chain} drop")

    # Sets no longer used by this sandbox.
    if previous:
        for name in sorted(previous.all_sets(has_ipv6) - plan.all_sets(has_ipv6)):
            out.append(f"delete set {t} {name}")
    return "\n".join(out) + "\n"


def dispatch_script(plans: dict, dns_ports: dict, *, has_ipv6) -> str:
    """Rebuild the per-source dispatch, the DNS redirects and the input rules for
    every current sandbox. dns_ports: sandbox id -> local port of its DNS filter.
    Applied after the sandbox chains exist."""
    t = f"inet {TABLE}"
    out = [f"flush chain {t} sandboxes", f"flush chain {t} prerouting",
           f"flush chain {t} sandbox_input"]
    v4 = [f"{p.wg4} : jump sb_{p.sandbox_id}" for p in plans.values()]
    v6 = [f"{p.wg6} : jump sb_{p.sandbox_id}" for p in plans.values() if p.wg6 and has_ipv6]
    if v4:
        out.append(f"add rule {t} sandboxes ip saddr vmap {{ {', '.join(v4)} }}")
    if v6:
        out.append(f"add rule {t} sandboxes ip6 saddr vmap {{ {', '.join(v6)} }}")
    for p in plans.values():
        port = dns_ports[p.sandbox_id]
        sources = [("ip", p.wg4)] + ([("ip6", p.wg6)] if p.wg6 and has_ipv6 else [])
        for fam, addr in sources:
            # All DNS from the sandbox, to any address, goes to its DNS filter.
            out.append(f"add rule {t} prerouting iifname \"wg0\" {fam} saddr {addr} "
                       f"meta l4proto {{ tcp, udp }} th dport 53 redirect to :{port}")
            # And it may reach only that port on the gateway.
            out.append(f"add rule {t} sandbox_input {fam} saddr {addr} "
                       f"meta l4proto {{ tcp, udp }} th dport {port} accept")
    return "\n".join(out) + "\n"


def remove_script(plan: SandboxPlan, *, has_ipv6) -> str:
    """Delete a sandbox's chain and sets. Apply after dispatch_script without it."""
    t = f"inet {TABLE}"
    out = [f"flush chain {t} sb_{plan.sandbox_id}", f"delete chain {t} sb_{plan.sandbox_id}"]
    out += [f"delete set {t} {name}" for name in sorted(plan.all_sets(has_ipv6))]
    return "\n".join(out) + "\n"


def nft_apply(script: str):
    result = subprocess.run(["nft", "-f", "-"], input=script, text=True, capture_output=True)
    if result.returncode != 0:
        raise RuntimeError(f"nft failed: {result.stderr.strip()}\n--- script ---\n{script}")
