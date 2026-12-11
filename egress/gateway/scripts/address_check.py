"""Destination address check (nftables) and the name rules both DNS filters use.

See allowlist_rework_plan.md. The rules are per project (every sandbox of a
project has the same allowlist), so everything here is per project. A project
with running sandboxes holds a slot N (1-99, see ProjectSlots); its key is pNN.

- A DNS filter answers only names in the project's domain allowlist (others:
  NXDOMAIN), forwards them to sing-box's DNS (127.0.0.1:5300), and adds every
  returned address to the project's nftables address set for the asked name's
  port group (so CNAME chains work). Two implementations, same behaviour:
    dns_filter_builtin.py  one Python process for all projects (DNS_FILTER=builtin, default)
    dns_filter_dnsmasq.py  one dnsmasq per project, port 5300 + N (DNS_FILTER=dnsmasq)
- nftables: all DNS (port 53, any destination, UDP/TCP) from each sandbox is
  redirected to its project's DNS filter; traffic from a sandbox is accepted
  only if its destination address + protocol + port is in one of its project's
  sets:
    d_pNN_<g>_4/6  addresses the DNS filter returned for allowed names with port group g
    i_pNN_<g>_4/6  the IP allowlist entries with port group g
  Everything else is logged and dropped. sing-box then checks the name in the
  connection.
- An address in a d_ set expires when the DNS answer that returned it does
  (builtin filter: its TTL + TTL_GRACE_SECONDS; a later answer renews it).
  dnsmasq cannot: it adds addresses without a timeout, so they get the set's
  fixed timeout, and adding one again does not renew it (nftables keeps the
  running timer). In dnsmasq mode a new connection to the address renews it
  instead (refresh_on_new).
- A connection accepted through a d_ set is stamped with its group's
  connection mark (ct mark) and keeps passing while its mark is current, even
  after the address expired. When an update narrows a group (a name removed),
  the group gets a new mark: its open connections are cut at their next
  packet. IP-allowlist traffic is checked on every packet against i_ sets.

This module turns a project's merged allowlist into a ProjectPlan and the plan
into nftables scripts. controller.py decides when to apply them.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import os
import re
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


class UpdateError(RuntimeError):
    """A step of a policy update failed. problems: [(project or None, text)];
    None: the failure is not tied to one project."""

    def __init__(self, problems):
        super().__init__("; ".join(text for _, text in problems))
        self.problems = problems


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

    def update(self, projects, in_use=(), blocked=()) -> dict:
        """Give every project in `projects` a slot and release the others.
        Returns project -> slot. Released slots are freed only after the new
        ones are given, so one update never moves a slot between projects.
        `in_use`: slots still applied in nftables (never given to a new project).
        `blocked`: projects left out because they are blocked (for the log)."""
        changed = False
        used = set(self.slots.values()) | set(in_use)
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
            log.info("Project %s: slot %d released (%s)", project, self.slots.pop(project),
                     "project blocked" if project in blocked else "no sandbox left")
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

# The table's own chains: name -> chain spec ("" for a regular chain).
BASE_CHAINS = {
    "prerouting": "type nat hook prerouting priority dstnat;",
    "input": "type filter hook input priority 0; policy drop;",
    # Sandboxes may only reach their project's DNS filter (rules from dispatch_script).
    "sandbox_input": "",
    "forward": "type filter hook forward priority 0; policy drop;",
    # Address check: source address -> its project's chain (sb_pNN). Unknown source: drop.
    "sandboxes": "",
    "output": "type filter hook output priority 0; policy accept;",
}


def base_script(wg_listen_port) -> str:
    """The table and its own chains and rules. Creates the table at gateway
    start and is part of every update: it rewrites these chains, so a rule
    changed or added by hand is gone after the next update."""
    t = f"inet {TABLE}"
    out = [f"add table {t}"]
    for name, spec in BASE_CHAINS.items():
        out.append(f"add chain {t} {name} {{ {spec} }}" if spec else f"add chain {t} {name}")
    out += [f"flush chain {t} {name}" for name in BASE_CHAINS]
    rules = [
        ("input", 'iifname "lo" accept'),
        ("input", "ct state established,related accept"),
        ("input", 'iifname "wg0" jump sandbox_input'),
        # sing-box's TUN stack re-injects sandbox connections via tun0 to its local listener.
        ("input", 'iifname "tun0" accept'),
        ("input", f"udp dport {wg_listen_port} accept"),
        ("input", "ip protocol icmp accept"),
        ("input", "ip6 nexthdr icmpv6 accept"),
        # Sandbox traffic may only pass between wg0 and sing-box's tun0. Anything
        # else (wg0 -> wg0, wg0 -> sandbox networks, wg0 -> host network) would
        # let one sandbox reach another sandbox or bypass sing-box.
        # Every packet from a sandbox is checked against its project's rules,
        # not only the first one of a connection: a rule removed by an update
        # stops connections that are already open, at once. Only ICMP errors
        # belonging to a connection (related) skip the check.
        ("forward", 'iifname "wg0" oifname "tun0" ct state related accept'),
        ("forward", 'iifname "wg0" oifname "tun0" jump sandboxes'),
        ("forward", 'iifname "tun0" oifname "wg0" accept'),
        ("output", 'oifname "wg0" ct state new drop'),
    ]
    out += [f"add rule {t} {chain} {rule}" for chain, rule in rules]
    return "\n".join(out) + "\n"


class ConnectionMarks:
    """Connection marks (ct mark) of the DNS-learned groups: one per (project,
    slot, group), unique while the gateway runs (counting from 1, so 0, the
    mark of every unstamped connection, never lets anything through). renew()
    gives a group a new mark, so connections stamped with the old one no
    longer pass."""

    def __init__(self):
        self.next = 1
        self.marks = {}            # (project, slot, group) -> mark

    def get(self, key, renew=False) -> int:
        if renew or key not in self.marks:
            self.marks[key] = self.next
            self.next += 1
        return self.marks[key]

    def keep(self, keys):
        """Forget the marks of groups that no longer exist."""
        self.marks = {k: v for k, v in self.marks.items() if k in keys}


def narrowed_groups(plan: ProjectPlan, previous: ProjectPlan | None) -> set:
    """DNS groups of `plan` that lost a name since `previous`: their addresses
    may belong to that name, so the set is emptied (learned again by the names
    that still use it) and its open connections are cut (new mark)."""
    if not previous:
        return set()
    out = set()
    for g in plan.dns_groups:
        old_keys = {k for k, og in previous.key_groups.items() if og == g}
        new_keys = {k for k, ng in plan.key_groups.items() if ng == g}
        if old_keys - new_keys:
            out.add(g)
    return out


def project_script(plan: ProjectPlan, previous: ProjectPlan | None, *, has_ipv6,
                   set_timeout, marks: dict, refresh_on_new: bool = False) -> str:
    """Create or update one project's sets and chain (one transaction).
    marks: DNS group -> its connection mark (ConnectionMarks).
    refresh_on_new: a new connection renews the address's timer (dnsmasq
    mode, where a repeated DNS answer cannot); otherwise only DNS answers do."""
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
    for g in sorted(narrowed_groups(plan, previous)):
        for v in versions:
            out.append(f"flush set {t} {plan.dns_set(g, v)}")

    chain = plan.chain
    out.append(f"add chain {t} {chain}")
    out.append(f"flush chain {t} {chain}")
    # Open connections of a DNS group: they pass while the mark they were
    # stamped with is the group's current one, whether or not the address is
    # still in the set (it expires with the DNS answer).
    for g in sorted(plan.dns_groups):
        out.append(f"add rule {t} {chain} ct mark {marks[g]:#x} accept")
    # New connections: the address must be in the set; stamp the connection.
    for g, ports in sorted(plan.dns_groups.items()):
        for v in versions:
            fam = "ip" if v == "4" else "ip6"
            s = plan.dns_set(g, v)
            renew = f"update @{s} {{ {fam} daddr }} " if refresh_on_new else ""
            for match in nft_match(ports):
                out.append(f"add rule {t} {chain} ct state new {fam} daddr @{s} {match} "
                           f"{renew}ct mark set {marks[g]:#x} accept")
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
    # Sets no longer used by this project are deleted by cleanup_script (from
    # the live table): deleting one here too would delete it twice, which
    # nftables refuses for the whole transaction.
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


def table_objects(listing) -> tuple:
    """(chain names, set names) of the gateway table in an `nft -j` listing."""
    chains, sets = set(), set()
    for item in (listing or {}).get("nftables", []):
        if "chain" in item and item["chain"].get("table") == TABLE:
            chains.add(item["chain"]["name"])
        elif "set" in item and item["set"].get("table") == TABLE:
            sets.add(item["set"]["name"])
    return chains, sets


def cleanup_script(listing, keep_chains, keep_sets) -> str:
    """Delete every chain and set of the live table (`listing`) that is not
    kept: projects that left, and anything added by hand. Apply after
    dispatch_script, which no longer jumps to them."""
    chains, sets = table_objects(listing)
    t = f"inet {TABLE}"
    gone = sorted(chains - set(BASE_CHAINS) - set(keep_chains))
    out = [f"flush chain {t} {c}" for c in gone]        # first: they may jump to each other
    out += [f"delete chain {t} {c}" for c in gone]
    out += [f"delete set {t} {name}" for name in sorted(sets - set(keep_sets))]
    return "\n".join(out) + "\n" if out else ""


def used_slots(listing) -> set:
    """Slots of the project chains (sb_pNN) in the live table."""
    chains, _ = table_objects(listing)
    return {int(m.group(1)) for c in chains if (m := re.fullmatch(r"sb_p(\d\d)", c))}


def owner(name, plans) -> str | None:
    """The project whose chain or set `name` is (sb_pNN, d_pNN_*, i_pNN_*), if
    it is one of `plans`."""
    m = re.match(r"(?:sb|d|i)_(p\d\d)(?:_|$)", name)
    if not m:
        return None
    return next((pr for pr, p in plans.items() if p.key == m.group(1)), None)


def table_state(listing) -> dict:
    """The gateway table as compared between checks: every chain, set (with its
    elements, except the DNS-learned d_ sets, which change all the time) and
    rule, without handles."""
    state, count = {}, {}
    for item in (listing or {}).get("nftables", []):
        (kind, body), = item.items()
        if kind == "metainfo":
            continue
        if kind == "table":
            if body.get("name") != TABLE:
                continue
            key = ("table", TABLE)
        elif body.get("table") != TABLE:
            continue
        elif kind == "rule":
            n = count[body["chain"]] = count.get(body["chain"], 0) + 1
            key = ("rule", body["chain"], n)
        else:
            key = (kind, body.get("name"))
        body = {k: v for k, v in body.items() if k != "handle"}
        if kind == "set" and str(body.get("name", "")).startswith("d_"):
            body.pop("elem", None)
        state[key] = json.dumps(body, sort_keys=True)
    return state


def state_changes(old: dict, new: dict, plans: dict) -> list:
    """[(project or None, text)] for each chain or set that differs between two
    table_state()s (a rule counts as a change of its chain)."""
    objects = set()
    for key in old.keys() | new.keys():
        if old.get(key) != new.get(key):
            objects.add(("chain", key[1]) if key[0] == "rule" else (key[0], key[1]))
    return [(owner(name, plans), f"nftables: {kind} {name} changed outside the controller")
            for kind, name in sorted(objects, key=str)]


def table_problems(listing: dict, plans: dict, dns_ports: dict, *, has_ipv6) -> list:
    """[(project or None, text)]: what the live table (`nft -j list table`,
    parsed) has that differs from `plans`: the table's own chains, each
    project's chain and address sets, no other ones, and for every sandbox
    address its dispatch to the project's chain and its DNS redirect to the
    project's DNS filter port."""
    chains, sets = table_objects(listing)
    rules = {}
    for item in listing.get("nftables", []):
        if "rule" in item and item["rule"].get("table") == TABLE:
            rules.setdefault(item["rule"]["chain"], []).append(json.dumps(item["rule"]))
    if not set(BASE_CHAINS) <= chains:
        return [(None, f"nftables: table {TABLE} is missing or incomplete")]
    want_chains = {p.chain: pr for pr, p in plans.items()}
    want_sets = {name: pr for pr, p in plans.items() for name in p.all_sets(has_ipv6)}
    problems = [(want_chains[c], f"nftables: chain {c} missing")
                for c in sorted(set(want_chains) - chains)]
    problems += [(None, f"nftables: chain {c} is not the gateway's")
                 for c in sorted(chains - set(want_chains) - set(BASE_CHAINS))]
    problems += [(want_sets[n], f"nftables: set {n} missing") for n in sorted(set(want_sets) - sets)]
    problems += [(None, f"nftables: set {n} is not the gateway's") for n in sorted(sets - set(want_sets))]
    dispatch = " ".join(rules.get("sandboxes", []))
    redirects = rules.get("prerouting", [])
    for project, plan in plans.items():
        port = dns_ports[project]
        for _, address in plan.addresses(has_ipv6):
            if json.dumps([address, {"jump": {"target": plan.chain}}]) not in dispatch:
                problems.append((project, f"nftables: {address} not dispatched to {plan.chain}"))
            if not any(f'"right": "{address}"' in r and f'"redirect": {{"port": {port}}}' in r
                       for r in redirects):
                problems.append((project, f"nftables: DNS of {address} not redirected to port {port}"))
    return problems


def nft_list() -> dict | None:
    """`nft -j list table` of the gateway table, parsed; None if it does not exist."""
    result = subprocess.run(["nft", "-j", "list", "table", "inet", TABLE],
                            capture_output=True, text=True)
    if result.returncode != 0:
        return None
    return json.loads(result.stdout)


def nft_apply(script: str):
    result = subprocess.run(["nft", "-f", "-"], input=script, text=True, capture_output=True)
    if result.returncode != 0:
        raise RuntimeError(f"nft failed: {result.stderr.strip()}\n--- script ---\n{script}")


def nft_check(script: str) -> bool:
    """Whether nftables would accept `script` now (`nft -c`: checked, not applied)."""
    return subprocess.run(["nft", "-c", "-f", "-"], input=script, text=True,
                          capture_output=True).returncode == 0


def nft_errors(message: str) -> str:
    """nft's error lines with the statement each one is about:
    'Error: No such file or directory (at: delete set inet egress_gateway x)'."""
    lines = (message or "").split("\n--- script ---")[0].splitlines()
    out = []
    for i, line in enumerate(lines):
        if "Error:" in line:
            text = line[line.index("Error:"):].strip()
            statement = next((l.strip() for l in lines[i + 1:i + 3] if l.strip()
                              and not set(l.strip()) <= {"^", "~"}), "")
            out.append(f"{text} (at: {statement})" if statement else text)
    return "; ".join(out) or (lines[0] if lines else "nft failed")


def nft_failure(base: str, parts: dict, message: str) -> list:
    """[(project or None, text)] after the update transaction failed: each
    project's part (parts: project -> script) is checked alone on top of the
    table's own part. Projects whose part fails are to blame; if none does (or
    the table's own part fails), the failure is not tied to a project."""
    first = "nft refused the update: " + nft_errors(message)
    if not nft_check(base):
        return [(None, first)]
    bad = [pr for pr, script in parts.items() if not nft_check(base + script)]
    return [(pr, f"nftables: project {pr}'s rules are refused: {first}") for pr in bad] \
        or [(None, first)]
