#!/usr/bin/env python3

import ipaddress
import json
import logging
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time

from pathlib import Path

from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler


AGENTS_FILE = Path(os.getenv("AGENTS_FILE", "/etc/egress/agents.json"))
BASELINE_DIR = Path(os.getenv("BASELINE_DIR", "/etc/egress/baseline-allowlist"))
PROJECT_DIR = Path(os.getenv("PROJECT_DIR", "/etc/egress/project-allowlist"))
MERGED_DIR = Path(os.getenv("MERGED_DIR", "/etc/egress/merged"))
RUNTIME_DIR = Path(os.getenv("RUNTIME_DIR", "/var/lib/egress"))
WG_KEYS_DIR = Path(os.getenv("WG_KEYS_DIR", "/etc/egress/wg-keys"))
RULE_DIR = RUNTIME_DIR / "rules"
CONFIG_FILE = RUNTIME_DIR / "config.json"

WG_LISTEN_PORT = int(os.getenv("WG_LISTEN_PORT", "51820"))
WG_GATEWAY_IP = os.getenv("WG_GATEWAY_IP", "10.100.0.1")
WG_SUBNET = os.getenv("WG_SUBNET", "10.100.0.0/24")
WG6_GATEWAY_IP = os.getenv("WG6_GATEWAY_IP", "fd10:100::1")
WG6_SUBNET = os.getenv("WG6_SUBNET", "fd10:100::/64")
SINGBOX_DNS_SERVER = os.getenv("SINGBOX_DNS_SERVER", "tls://1.1.1.1")
AGENT_NET_PREFIX = os.getenv("AGENT_NET_PREFIX", "10.90")
# Local hosts the agents may reach, all set by start-gateway.py (empty when unknown).
# Each has an allowlist keyword (replaced by the address) and DNS names the gateway
# answers. Agents run with --no-hosts, so these answers are the only mapping.
# CONTAINER_HOST: ip or domain name of the host running the container (the podman
# host). Platform-independent: WSL Linux side on WSL, the box itself on plain Linux.
CONTAINER_HOST_IP = os.getenv("CONTAINER_HOST_IP", "")
# WSL_HOST: ip or domain name of the WSL host (the Windows machine hosting WSL).
# WSL-only: not detected on plain Linux.
WSL_HOST_IP = os.getenv("WSL_HOST_IP", "")
WSL_HOST_NAME = os.getenv("WSL_HOST_NAME", "")      # "<hostname>.local"
# sing-box's TUN drops link-local destinations (169.254.0.0/16) before routing, so
# agents cannot use the container host address (pasta's 169.254.1.2) directly. They
# get this stand-in address instead (RFC 2544 benchmark range, never on a real
# network); the allowlist matches it, then a route rule rewrites it to the real
# address.
CONTAINER_HOST_AGENT_IP = os.getenv("CONTAINER_HOST_AGENT_IP", "198.18.0.2")


def agent_address(real):
    return CONTAINER_HOST_AGENT_IP if real and ipaddress.ip_address(real).is_link_local else real


LOCAL_HOSTS = [
    # (allowlist keyword, real address, DNS names). DNS answers with agent_address().
    ("@container-host", CONTAINER_HOST_IP, ["host.containers.internal", "host.docker.internal"]),
    ("@wsl-host", WSL_HOST_IP, [WSL_HOST_NAME] if WSL_HOST_NAME else []),
]
# Stand-in address -> real address. sing-box rewrites the destination first; the
# allowlist then matches the real address, so keywords expand to the real address.
ADDRESS_OVERRIDES = {agent_address(real): real for real in (CONTAINER_HOST_IP, WSL_HOST_IP)
                     if real and agent_address(real) != real}
# The container shares the host kernel, so this reflects whether the host has IPv6.
HAS_IPV6 = Path("/proc/sys/net/ipv6").is_dir()

DEBOUNCE_SECONDS = 0.5
AGENT_POLL_SECONDS = 2.0

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)

log = logging.getLogger("egress-controller")

running = True
singbox_process = None
boringtun_process = None


def stop_handler(signum, frame):
    global running
    running = False


signal.signal(signal.SIGTERM, stop_handler)
signal.signal(signal.SIGINT, stop_handler)


def atomic_write(path: Path, content: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def atomic_json(path: Path, data):
    atomic_write(path, json.dumps(data, indent=2) + "\n")


def write_watched_json(path: Path, data):
    """Rewrites a file that sing-box watches, in place.

    sing-box (1.14.4) inotify-watches the directory, but in testing it never
    reloaded a rule set that was replaced by rename; an in-place write is picked
    up within ~1 s. One write() keeps the window for a partial read small.
    """
    content = (json.dumps(data, indent=2) + "\n").encode()
    if not path.exists():
        atomic_write(path, content.decode())
        return
    with open(path, "r+b") as handle:
        handle.write(content)
        handle.truncate()
        handle.flush()
        os.fsync(handle.fileno())


def read_lines(path: Path):
    if not path.exists():
        return []
    values = []
    for line_number, raw in enumerate(
        path.read_text(encoding="utf-8").splitlines(), start=1,
    ):
        value = raw.strip()
        if not value or value.startswith("#"):
            continue
        values.append((line_number, value))
    return values


def normalize_domain(value: str):
    value = value.strip().lower().rstrip(".")
    if value == "*":
        raise ValueError("Catch-all domain '*' is not allowed; list specific domains "
                         "or '*.example.com'-style wildcards")
    wildcard = value.startswith("*.")
    if "*" in value and not wildcard:
        raise ValueError(f"Unsupported wildcard syntax: {value}")
    domain = value[2:] if wildcard else value
    if not domain:
        raise ValueError("Empty domain")
    try:
        domain = domain.encode("idna").decode("ascii")
    except UnicodeError:
        raise ValueError(f"Invalid internationalized domain: {value}")
    if len(domain) > 253:
        raise ValueError(f"Domain too long: {value}")
    labels = domain.split(".")
    for label in labels:
        if (
            not label
            or len(label) > 63
            or not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", label)
        ):
            raise ValueError(f"Invalid domain: {value}")
    return ("suffix" if wildcard else "exact", domain)


def parse_port_spec(spec: str):
    ports = []
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            low_str, high_str = part.split("-", 1)
            low, high = int(low_str.strip()), int(high_str.strip())
            if not (1 <= low <= 65535 and 1 <= high <= 65535 and low <= high):
                raise ValueError(f"Invalid port range: {part}")
            ports.extend(range(low, high + 1))
        else:
            port = int(part)
            if not 1 <= port <= 65535:
                raise ValueError(f"Port out of range: {port}")
            ports.append(port)
    return sorted(set(ports))


def parse_ip_port_entry(value: str):
    if value.startswith("["):
        bracket_end = value.find("]")
        if bracket_end == -1:
            raise ValueError(f"Unclosed bracket in: {value}")
        addr_str = value[1:bracket_end]
        rest = value[bracket_end + 1:]
        if rest.startswith(":"):
            ports = parse_port_spec(rest[1:])
        elif rest == "":
            ports = None
        else:
            raise ValueError(f"Invalid format after bracket: {value}")
    else:
        colon_count = value.count(":")
        if colon_count > 1:
            try:
                addr = ipaddress.ip_address(value)
                return str(addr), None
            except ValueError:
                pass
            try:
                network = ipaddress.ip_network(value, strict=False)
                return str(network), None
            except ValueError:
                raise ValueError(f"Cannot parse IPv6 entry: {value}")
        if colon_count == 0:
            try:
                network = ipaddress.ip_network(value, strict=False)
                return str(network), None
            except ValueError:
                raise ValueError(f"Cannot parse IP entry: {value}")
        last_colon = value.rfind(":")
        addr_str = value[:last_colon]
        port_spec = value[last_colon + 1:]
        try:
            int(port_spec.replace(",", "").replace("-", ""))
        except ValueError:
            try:
                network = ipaddress.ip_network(value, strict=False)
                return str(network), None
            except ValueError:
                raise ValueError(f"Cannot parse entry: {value}")
        ports = parse_port_spec(port_spec)
    try:
        network = ipaddress.ip_network(addr_str, strict=False)
    except ValueError:
        raise ValueError(f"Invalid IP/CIDR: {addr_str}")
    return str(network), ports


def skip_without_ports(path: Path, line_number: int, value: str):
    # Ports are mandatory: an entry without ports allows nothing (default deny).
    log.warning("%s:%d: '%s' has no port and allows nothing; add ports, e.g. '%s:443'",
                path, line_number, value, value)


def parse_domain_entry(value: str):
    """'example.com:443', 'example.com:9000-9005,9100' -> (kind, domain, ports). No ports -> None."""
    name, sep, port_spec = value.partition(":")
    ports = frozenset(parse_port_spec(port_spec)) if sep else None
    kind, domain = normalize_domain(name)
    return kind, domain, ports


def load_domain_set(path: Path):
    """Returns two dicts, exact and suffix, each mapping domain -> port set."""
    exact, suffix = {}, {}
    for line_number, value in read_lines(path):
        try:
            kind, domain, ports = parse_domain_entry(value)
        except ValueError as exc:
            raise ValueError(f"{path}:{line_number}: {exc}") from exc
        if ports is None:
            skip_without_ports(path, line_number, value)
            continue
        target = exact if kind == "exact" else suffix
        target[domain] = target.get(domain, frozenset()) | ports
    return exact, suffix


def load_ip_port_map(path: Path):
    entries = {}
    for line_number, value in read_lines(path):
        keyword = next((k for k, _, _ in LOCAL_HOSTS
                        if value == k or value.startswith(k + ":")), None)
        if keyword:
            address = next(a for k, a, _ in LOCAL_HOSTS if k == keyword)
            if not address:
                log.warning("%s:%d: %s skipped; its address is unknown", path, line_number, keyword)
                continue
            value = address + value[len(keyword):]
        elif value.startswith("@"):
            raise ValueError(f"{path}:{line_number}: unknown keyword in '{value}' "
                             f"(known: {', '.join(k for k, _, _ in LOCAL_HOSTS)})")
        try:
            network, ports = parse_ip_port_entry(value)
        except ValueError as exc:
            raise ValueError(f"{path}:{line_number}: {exc}") from exc
        if ipaddress.ip_network(network).prefixlen == 0:
            raise ValueError(
                f"{path}:{line_number}: catch-all network '{network}' is not allowed; "
                f"use specific CIDRs (0.0.0.0/0 and ::/0 would allow everything)")
        if not ports:
            skip_without_ports(path, line_number, value)
            continue
        # Several lines for one network add up.
        entries[network] = entries.get(network, frozenset()) | frozenset(ports)
    return entries


def union_port_maps(a: dict, b: dict):
    merged = dict(a)
    for key, ports in b.items():
        merged[key] = merged.get(key, frozenset()) | ports
    return merged


def allowlist_files(directory: Path, name: str):
    """<name>.conf, then every <name>.d/*.conf in name order.

    The drop-in folder holds one file per category. A category is disabled by
    renaming its file so it no longer ends in .conf (e.g. 'x.conf.off').
    Hidden files (editor swap files etc.) are ignored.
    """
    legacy = directory / f"{name}.txt"
    if legacy.exists():
        # The main files were renamed from .txt to .conf; an old file allows nothing.
        log.warning("%s is ignored; rename it to %s.conf", legacy, name)
    files = [directory / f"{name}.conf"]
    drop_in = directory / f"{name}.d"
    if drop_in.is_dir():
        files += sorted(p for p in drop_in.iterdir()
                        if p.is_file() and p.suffix == ".conf" and not p.name.startswith("."))
    return files


def load_domain_dir(directory: Path):
    exact, suffix = {}, {}
    for path in allowlist_files(directory, "allowed_domains"):
        e, s = load_domain_set(path)
        exact, suffix = union_port_maps(exact, e), union_port_maps(suffix, s)
    return exact, suffix


def load_ip_dir(directory: Path):
    entries = {}
    for path in allowlist_files(directory, "allowed_ips"):
        entries = union_port_maps(entries, load_ip_port_map(path))
    return entries


def merge_domain_sets(base_exact, base_suffix, proj_exact, proj_suffix):
    return union_port_maps(base_exact, proj_exact), union_port_maps(base_suffix, proj_suffix)


def merge_ip_port_maps(baseline: dict, project: dict):
    return union_port_maps(baseline, project)


def normalize_ip_entries(entries: dict) -> dict:
    """Collapse adjacent/overlapping CIDRs that share the same port set.

    Pure dedup/normalization — no specificity-based precedence. A rule whose
    address space is already covered by another rule with the identical port
    set is dropped, and contiguous CIDRs with identical ports are merged into
    their minimal covering CIDRs. Rules with different port sets are kept
    separate: their union is the effective allowlist for the overlap, and
    neither overrides the other."""
    by_ports: dict = {}
    for network, ports in entries.items():
        by_ports.setdefault(frozenset(ports), []).append(ipaddress.ip_network(network))
    normalized: dict = {}
    for ports, nets in by_ports.items():
        for version in (4, 6):
            version_nets = [n for n in nets if n.version == version]
            for collapsed in ipaddress.collapse_addresses(version_nets):
                normalized[str(collapsed)] = ports
    return normalized


def _fmt_domain_rule(domain, ports, kind):
    port_spec = format_port_spec(ports)
    label = f"*.{domain}" if kind == "suffix" else domain
    return f"{label}:{port_spec}" if port_spec else f"{label}:(no ports)"


def _fmt_ip_rule(network, ports):
    port_spec = format_port_spec(ports)
    body = f"[{network}]" if ipaddress.ip_network(network).version == 6 else network
    return f"{body}:{port_spec}" if port_spec else f"{body}:(no ports)"


def _ip_target_dim(network_str):
    """'ip' for a single host (/32 or /128), 'cidr' for a network."""
    net = ipaddress.ip_network(network_str)
    max_prefix = 128 if net.version == 6 else 32
    return "ip" if net.prefixlen == max_prefix else "cidr"


def detect_conflicts(base_exact, base_suffix, proj_exact, proj_suffix,
                     base_ips, proj_ips):
    """Return a table of overlapping rule pairs as a string (one row per
    pair), or "" if none. Columns: global, project, overlap.

    The overlap column lists the dimensions that apply to the pair:
      domain - the domain targets overlap (same exact, exact under a
               wildcard, or the same wildcard).
      ip     - both rules are single hosts (/32 or /128) at the same address.
      cidr   - at least one rule is a network and the IP/CIDR ranges overlap.
      port   - the two rules' port sets intersect (share at least one port).

    Pure duplicates (same target, same ports) are reported too, surfacing as
    `domain, port` / `cidr, port` since identical port sets intersect. Rows
    are sorted by overlap type, then by the global rule."""
    rows = []  # (global_str, project_str, overlap_label)

    def label(target_dim, a_ports, b_ports):
        dims = [target_dim]
        if a_ports & b_ports:
            dims.append("port")
        return ", ".join(dims)

    # --- domain pairs ---
    for d in set(base_exact) & set(proj_exact):
        rows.append((_fmt_domain_rule(d, base_exact[d], "exact"),
                     _fmt_domain_rule(d, proj_exact[d], "exact"),
                     label("domain", base_exact[d], proj_exact[d])))
    for d in set(base_suffix) & set(proj_suffix):
        rows.append((_fmt_domain_rule(d, base_suffix[d], "suffix"),
                     _fmt_domain_rule(d, proj_suffix[d], "suffix"),
                     label("domain", base_suffix[d], proj_suffix[d])))
    for exact in base_exact:
        for sfx in proj_suffix:
            if exact.endswith("." + sfx) or exact == sfx:
                rows.append((_fmt_domain_rule(exact, base_exact[exact], "exact"),
                             _fmt_domain_rule(sfx, proj_suffix[sfx], "suffix"),
                             label("domain", base_exact[exact], proj_suffix[sfx])))
    for exact in proj_exact:
        for sfx in base_suffix:
            if exact.endswith("." + sfx) or exact == sfx:
                rows.append((_fmt_domain_rule(sfx, base_suffix[sfx], "suffix"),
                             _fmt_domain_rule(exact, proj_exact[exact], "exact"),
                             label("domain", base_suffix[sfx], proj_exact[exact])))

    # --- ip pairs ---
    for net in set(base_ips) & set(proj_ips):
        dim = _ip_target_dim(net)
        rows.append((_fmt_ip_rule(net, base_ips[net]),
                     _fmt_ip_rule(net, proj_ips[net]),
                     label(dim, base_ips[net], proj_ips[net])))
    for bn in (ipaddress.ip_network(n) for n in base_ips):
        for pn in (ipaddress.ip_network(n) for n in proj_ips):
            if str(bn) == str(pn):
                continue  # same CIDR: handled above
            if bn.overlaps(pn):
                bs, ps = str(bn), str(pn)
                dim = "ip" if (_ip_target_dim(bs) == "ip"
                               and _ip_target_dim(ps) == "ip") else "cidr"
                rows.append((_fmt_ip_rule(bs, base_ips[bs]),
                             _fmt_ip_rule(ps, proj_ips[ps]),
                             label(dim, base_ips[bs], proj_ips[ps])))

    if not rows:
        return ""
    rows.sort(key=lambda r: (r[2], r[0], r[1]))
    gw = max(len("global"), max(len(r[0]) for r in rows))
    pw = max(len("project"), max(len(r[1]) for r in rows))
    lines = [f"{'global'.ljust(gw)}  {'project'.ljust(pw)}  overlap"]
    for g, p, ov in rows:
        lines.append(f"{g.ljust(gw)}  {p.ljust(pw)}  {ov}")
    return "\n".join(lines)


def format_port_spec(ports):
    sorted_ports = sorted(ports)
    ranges, start, end = [], sorted_ports[0], sorted_ports[0]
    for p in sorted_ports[1:]:
        if p == end + 1:
            end = p
        else:
            ranges.append((start, end))
            start = end = p
    ranges.append((start, end))
    return ",".join(str(s) if s == e else f"{s}-{e}" for s, e in ranges)


def write_merged_output(agent_id, exact_domains, suffix_domains, ip_entries):
    out_dir = MERGED_DIR / agent_id
    out_dir.mkdir(parents=True, exist_ok=True)
    domain_lines = ["# Merged allowlist (baseline + project). Auto-generated.\n"]
    for prefix, domains in (("", exact_domains), ("*.", suffix_domains)):
        for d in sorted(domains):
            domain_lines.append(f"{prefix}{d}:{format_port_spec(domains[d])}\n")
    atomic_write(out_dir / "allowed_domains.conf", "".join(domain_lines))
    ip_lines = ["# Merged allowlist (baseline + project). Auto-generated.\n"]
    for network, ports in sorted(ip_entries.items()):
        ps = format_port_spec(ports)
        if ipaddress.ip_network(network).version == 6:
            ip_lines.append(f"[{network}]:{ps}\n")
        else:
            ip_lines.append(f"{network}:{ps}\n")
    atomic_write(out_dir / "allowed_ips.conf", "".join(ip_lines))


def load_agents():
    if not AGENTS_FILE.exists():
        return []
    data = json.loads(AGENTS_FILE.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("agents.json must contain an array")
    agents, seen_ids, seen_addrs = [], set(), set()
    for item in data:
        if "wg_address" not in item or "wg_public_key" not in item:
            logging.warning("Skipping agents.json entry without wg_address/wg_public_key: %s", item.get("id", "<unknown>"))
            continue
        agent_id = item["id"]
        project = item.get("project", agent_id)
        wg_address = item["wg_address"]
        wg_public_key = item["wg_public_key"]
        wg6_address = item.get("wg6_address")
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", agent_id):
            raise ValueError(f"Invalid agent ID: {agent_id}")
        if agent_id in seen_ids:
            raise ValueError(f"Duplicate agent ID: {agent_id}")
        if wg_address in seen_addrs:
            raise ValueError(f"Duplicate WireGuard address: {wg_address}")
        try:
            ipaddress.ip_address(wg_address)
        except ValueError:
            raise ValueError(f"Invalid WireGuard address for {agent_id}: {wg_address}")
        if wg6_address:
            if wg6_address in seen_addrs:
                raise ValueError(f"Duplicate WireGuard IPv6 address: {wg6_address}")
            try:
                ipaddress.ip_address(wg6_address)
            except ValueError:
                raise ValueError(f"Invalid WireGuard IPv6 for {agent_id}: {wg6_address}")
            seen_addrs.add(wg6_address)
        if not wg_public_key:
            raise ValueError(f"Missing WireGuard public key for {agent_id}")
        seen_ids.add(agent_id)
        seen_addrs.add(wg_address)
        agents.append({
            "id": agent_id,
            "project": project,
            "wg_address": wg_address,
            "wg_public_key": wg_public_key,
            "wg6_address": wg6_address,
        })
    return agents


def compile_project_policy(project):
    base_exact, base_suffix = load_domain_dir(BASELINE_DIR)
    base_ips = load_ip_dir(BASELINE_DIR)
    proj_dir = PROJECT_DIR / project
    proj_exact, proj_suffix = load_domain_dir(proj_dir)
    proj_ips = load_ip_dir(proj_dir)
    conflicts = detect_conflicts(base_exact, base_suffix, proj_exact, proj_suffix, base_ips, proj_ips)
    if conflicts:
        log.warning("Project %s: network rule conflicts:\n%s", project, conflicts)
    merged_exact, merged_suffix = merge_domain_sets(base_exact, base_suffix, proj_exact, proj_suffix)
    merged_ips = normalize_ip_entries(merge_ip_port_maps(base_ips, proj_ips))
    write_merged_output(project, merged_exact, merged_suffix, merged_ips)
    return {
        "exact_domains": merged_exact,
        "domain_suffixes": merged_suffix,
        "ip_port_entries": [(net, sorted(ports)) for net, ports in sorted(merged_ips.items())],
    }


def compile_policies(agents):
    cache = {}
    result = {}
    for agent in agents:
        project = agent["project"]
        if project not in cache:
            cache[project] = compile_project_policy(project)
        result[agent["id"]] = cache[project]
    return result


def agent_source_cidrs(agent):
    cidrs = [f"{agent['wg_address']}/32"]
    if agent.get("wg6_address"):
        cidrs.append(f"{agent['wg6_address']}/128")
    return cidrs


def write_combined_rule_set(agents, policies):
    all_rules = []
    for agent in agents:
        policy = policies[agent["id"]]
        source = agent_source_cidrs(agent)
        # One rule per distinct port set, so each entry only gets its own ports.
        # Every rule has a port condition: entries without ports were dropped.
        domain_groups = {}
        for d, ports in policy["exact_domains"].items():
            domain_groups.setdefault(tuple(sorted(ports)), ([], []))[0].append(d)
        for d, ports in policy["domain_suffixes"].items():
            domain_groups.setdefault(tuple(sorted(ports)), ([], []))[1].append("." + d)
        for ports, (exact, suffixes) in sorted(domain_groups.items()):
            rule = {"source_ip_cidr": source, "port": list(ports)}
            if exact:
                rule["domain"] = sorted(exact)
            if suffixes:
                rule["domain_suffix"] = sorted(suffixes)
            all_rules.append(rule)
        port_groups = {}
        for network, ports in policy["ip_port_entries"]:
            port_groups.setdefault(tuple(ports), []).append(network)
        for ports, networks in sorted(port_groups.items()):
            all_rules.append({"source_ip_cidr": source, "ip_cidr": sorted(networks), "port": list(ports)})
    write_watched_json(RULE_DIR / "agent-allow.json", {"version": 3, "rules": all_rules})


def dns_server_config(spec):
    """Turn 'tls://1.1.1.1', 'udp://10.88.0.1:53', '1.1.1.1' etc. into a sing-box 1.12+ server object."""
    scheme, sep, rest = spec.partition("://")
    if not sep:
        scheme, rest = "udp", spec
    if scheme not in ("udp", "tcp", "tls", "https", "quic", "h3"):
        raise ValueError(f"Unsupported SINGBOX_DNS_SERVER scheme: {spec}")
    hostport, _, path = rest.partition("/")
    server = {"type": scheme, "tag": "default-dns"}
    if hostport.startswith("["):
        host, _, port = hostport[1:].partition("]")
        port = port.lstrip(":")
    elif hostport.count(":") == 1:
        host, port = hostport.split(":")
    else:
        host, port = hostport, ""
    server["server"] = host
    if port:
        server["server_port"] = int(port)
    if path and scheme in ("https", "h3"):
        server["path"] = "/" + path
    return server


def generate_static_config():
    tun_addresses = ["172.19.0.1/30"]
    if HAS_IPV6:
        tun_addresses.append("fd19::1/126")
    exclude = [f"{AGENT_NET_PREFIX}.0.0/16", WG_SUBNET]
    if HAS_IPV6:
        exclude.append(WG6_SUBNET)
    dns = {"servers": [dns_server_config(SINGBOX_DNS_SERVER)], "final": "default-dns"}
    # Agents resolve the local host names through the gateway's DNS (hijack-dns).
    # Resolving a name grants nothing: the IP allowlist still decides access.
    predefined = {name: [agent_address(address)]
                  for _, address, names in LOCAL_HOSTS if address for name in names}
    if predefined:
        dns["servers"].append({"type": "hosts", "tag": "local-hosts", "predefined": predefined})
        dns["rules"] = [{"domain": sorted(predefined), "server": "local-hosts"}]
    # Stand-in -> real address. route-options only rewrites; it does not route. The
    # allowlist rule right after sees the real address and still decides.
    allowed_rules = [{"ip_cidr": [f"{stand_in}/32"], "action": "route-options",
                      "override_address": real}
                     for stand_in, real in ADDRESS_OVERRIDES.items()]
    # The agents' nameserver is the gateway's tunnel address. Traffic to the
    # gateway itself does not pass through the TUN, so a separate inbound listens
    # there; its queries reach the same hijack-dns rule as all other DNS.
    dns_inbounds = [{"type": "direct", "tag": "dns-in",
                     "listen": WG_GATEWAY_IP, "listen_port": 53, "network": "udp"}]
    if HAS_IPV6:
        dns_inbounds.append({"type": "direct", "tag": "dns-in-v6",
                             "listen": WG6_GATEWAY_IP, "listen_port": 53, "network": "udp"})
    return {
        "log": {"level": "info", "timestamp": True},
        "dns": dns,
        "inbounds": [*dns_inbounds, {
            "type": "tun",
            "tag": "tun-in",
            "interface_name": "tun0",
            "address": tun_addresses,
            "auto_route": True,
            "strict_route": True,
            # Replies to agents (WG_SUBNET via wg0) and boringtun's UDP to the
            # agent networks must use the main table, not loop back into the TUN.
            "route_exclude_address": exclude,
        }],
        "outbounds": [{"type": "direct", "tag": "direct"}],
        "route": {
            "auto_detect_interface": True,
            "default_domain_resolver": "default-dns",
            "rule_set": [{
                "type": "local", "tag": "agent-allow",
                "format": "source", "path": str(RULE_DIR / "agent-allow.json"),
            }],
            "rules": [
                {"inbound": [i["tag"] for i in dns_inbounds], "action": "hijack-dns"},
                {"action": "sniff"},
                {"protocol": "dns", "action": "hijack-dns"},
                *allowed_rules,
                {"rule_set": ["agent-allow"], "action": "route", "outbound": "direct"},
                {"action": "reject"},
            ],
        },
    }


# ── WireGuard setup (userspace via boringtun) ──────────────────────────

def setup_wireguard(agents):
    global boringtun_process

    boringtun_log = Path("/var/log/egress/boringtun.log")
    # --foreground keeps boringtun as our child so we can supervise it; its
    # output goes to the log file because an unread pipe would eventually block it.
    with boringtun_log.open("ab") as log_fh:
        boringtun_process = subprocess.Popen(
            ["boringtun-cli", "wg0", "--foreground", "--disable-drop-privileges"],
            stdout=log_fh,
            stderr=subprocess.STDOUT,
        )

    for _ in range(50):
        if boringtun_process.poll() is not None:
            tail = boringtun_log.read_text(errors="replace")[-2000:]
            raise RuntimeError(f"boringtun exited (rc={boringtun_process.returncode}). Log tail:\n{tail}")
        if Path("/sys/class/net/wg0").exists():
            break
        time.sleep(0.1)
    else:
        raise RuntimeError("wg0 interface did not appear after boringtun start")

    subprocess.run(["ip", "addr", "add", f"{WG_GATEWAY_IP}/24", "dev", "wg0"], check=True)
    if HAS_IPV6:
        subprocess.run(["ip", "-6", "addr", "add", f"{WG6_GATEWAY_IP}/64", "dev", "wg0"], check=True)
    else:
        log.info("IPv6 is not enabled on the host; gateway runs IPv4 only")

    gateway_private_key = (WG_KEYS_DIR / "gateway.key").read_text().strip()
    if not gateway_private_key:
        raise RuntimeError(f"{WG_KEYS_DIR / 'gateway.key'} is empty; delete it and run image-build/egress/build.sh to generate a new key")
    wg_conf_lines = [
        "[Interface]",
        f"PrivateKey = {gateway_private_key}",
        f"ListenPort = {WG_LISTEN_PORT}",
        "",
    ]
    for agent in agents:
        allowed = agent["wg_address"] + "/32"
        if agent.get("wg6_address") and HAS_IPV6:
            allowed += ", " + agent["wg6_address"] + "/128"
        wg_conf_lines.extend([
            "[Peer]",
            f"PublicKey = {agent['wg_public_key']}",
            f"AllowedIPs = {allowed}",
            "",
        ])

    conf_path = Path("/tmp/wg0.conf")
    conf_path.write_text("\n".join(wg_conf_lines) + "\n")
    subprocess.run(["wg", "setconf", "wg0", str(conf_path)], check=True)
    subprocess.run(["ip", "link", "set", "wg0", "up"], check=True)

    # /proc/sys is read-only in the container; start-gateway.py sets these via --sysctl.
    knobs = ["/proc/sys/net/ipv4/ip_forward"]
    if HAS_IPV6:
        knobs.append("/proc/sys/net/ipv6/conf/all/forwarding")
    for knob in knobs:
        if Path(knob).read_text().strip() != "1":
            raise RuntimeError(f"{knob} is not 1; start the gateway with start-gateway.py (sets --sysctl)")

    conf_path.unlink()
    log.info("WireGuard interface wg0 (boringtun) configured with %d peer(s)", len(agents))


def add_wg_peer(agent):
    allowed = agent["wg_address"] + "/32"
    if agent.get("wg6_address") and HAS_IPV6:
        allowed += "," + agent["wg6_address"] + "/128"
    subprocess.run(
        ["wg", "set", "wg0", "peer", agent["wg_public_key"], "allowed-ips", allowed],
        check=True,
    )
    log.info("Added WireGuard peer %s (%s)", agent["id"], agent["wg_address"])


def remove_wg_peer(agent):
    subprocess.run(
        ["wg", "set", "wg0", "peer", agent["wg_public_key"], "remove"],
        check=True,
    )
    log.info("Removed WireGuard peer %s", agent["id"])


def sync_wg_peers(old_agents, new_agents):
    old_map = {a["id"]: a for a in old_agents}
    new_map = {a["id"]: a for a in new_agents}
    for aid in set(old_map) - set(new_map):
        remove_wg_peer(old_map[aid])
    for aid in set(new_map) - set(old_map):
        add_wg_peer(new_map[aid])
    for aid in set(old_map) & set(new_map):
        old, new = old_map[aid], new_map[aid]
        if (old["wg_public_key"] != new["wg_public_key"]
                or old["wg_address"] != new["wg_address"]
                or old.get("wg6_address") != new.get("wg6_address")):
            remove_wg_peer(old)
            add_wg_peer(new)


# ── nftables (simplified — agent isolation is structural) ──────────────

def apply_nftables():
    rules = f"""
table inet egress_gateway {{
    chain input {{
        type filter hook input priority 0;
        policy drop;

        iifname "lo" accept
        ct state established,related accept

        iifname "wg0" accept
        # sing-box's TUN stack re-injects agent connections via tun0 to its local listener.
        iifname "tun0" accept
        udp dport {WG_LISTEN_PORT} accept

        ip protocol icmp accept
        ip6 nexthdr icmpv6 accept
    }}

    chain forward {{
        type filter hook forward priority 0;
        policy drop;

        # Agent traffic may only pass between wg0 and sing-box's tun0. Anything
        # else (wg0 -> wg0, wg0 -> agent networks, wg0 -> host network) would
        # let one agent reach another agent or bypass sing-box.
        iifname "wg0" oifname "tun0" accept
        iifname "tun0" oifname "wg0" accept
    }}

    chain output {{
        type filter hook output priority 0;
        policy accept;

        oifname "wg0" ct state new drop
    }}
}}
"""
    subprocess.run(
        ["nft", "delete", "table", "inet", "egress_gateway"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
    )
    subprocess.run(["nft", "-f", "-"], input=rules, text=True, check=True)
    log.info("Installed nftables gateway rules")


# ── filesystem watcher ──────────────────────────────────────────────────

class PolicyChangeHandler(FileSystemEventHandler):
    def __init__(self):
        self._event = threading.Event()

    def on_any_event(self, event):
        # Reading the allowlists fires inotify open/close events; reacting to
        # them makes every policy reload trigger the next one.
        if event.event_type in ("opened", "closed_no_write"):
            return
        self._event.set()

    def wait(self, timeout=None):
        return self._event.wait(timeout=timeout)

    def clear(self):
        self._event.clear()


def start_watcher():
    # The whole project-allowlist folder is watched, not one folder per project:
    # a watch on a project folder stops working when that folder is removed and
    # created again, and new projects need no new watch.
    handler = PolicyChangeHandler()
    observer = Observer()
    # Recursive so the allowed_*.d/ category folders are watched too.
    observer.schedule(handler, str(BASELINE_DIR), recursive=True)
    observer.schedule(handler, str(PROJECT_DIR), recursive=True)
    observer.daemon = True
    observer.start()
    return observer, handler


def start_singbox():
    subprocess.run(["sing-box", "check", "-c", str(CONFIG_FILE)], check=True)
    log.info("Starting sing-box")
    return subprocess.Popen(["sing-box", "run", "-c", str(CONFIG_FILE)])


# ── main ────────────────────────────────────────────────────────────────

def main():
    global singbox_process

    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    RULE_DIR.mkdir(parents=True, exist_ok=True)
    MERGED_DIR.mkdir(parents=True, exist_ok=True)

    agents = load_agents()
    setup_wireguard(agents)

    policies = compile_policies(agents)
    write_combined_rule_set(agents, policies)

    config = generate_static_config()
    atomic_json(CONFIG_FILE, config)

    apply_nftables()

    singbox_process = start_singbox()
    observer, handler = start_watcher()

    try:
        agents_mtime = AGENTS_FILE.stat().st_mtime
    except FileNotFoundError:
        agents_mtime = 0
    last_agent_poll = time.monotonic()

    log.info("Gateway started with %d agent(s) — DNS upstream: %s", len(agents), SINGBOX_DNS_SERVER)

    while running:
        if singbox_process.poll() is not None:
            raise RuntimeError("sing-box exited unexpectedly")
        if boringtun_process and boringtun_process.poll() is not None:
            raise RuntimeError("boringtun exited unexpectedly")

        need_policy_update = False
        agents_changed = False

        now = time.monotonic()
        if now - last_agent_poll >= AGENT_POLL_SECONDS:
            last_agent_poll = now
            try:
                current_mtime = AGENTS_FILE.stat().st_mtime
            except FileNotFoundError:
                current_mtime = agents_mtime
            if current_mtime != agents_mtime:
                agents_mtime = current_mtime
                agents_changed = True
                need_policy_update = True

        if handler.wait(timeout=0):
            time.sleep(DEBOUNCE_SECONDS)
            handler.clear()
            need_policy_update = True

        if need_policy_update:
            try:
                if agents_changed:
                    new_agents = load_agents()
                    sync_wg_peers(agents, new_agents)
                    old_ids = {a["id"] for a in agents}
                    for a in new_agents:
                        if a["id"] not in old_ids:
                            proj_dir = PROJECT_DIR / a["project"]
                            proj_dir.mkdir(parents=True, exist_ok=True)
                            for name in ("allowed_domains.conf", "allowed_ips.conf"):
                                f = proj_dir / name
                                if not f.exists():
                                    f.touch()
                    agents = new_agents
                    log.info("Agent list updated (%d agents)", len(agents))

                policies = compile_policies(agents)
                write_combined_rule_set(agents, policies)
                log.info("Combined rule set updated; sing-box will reload automatically")
            except Exception:
                log.exception("Update rejected; previous policy remains active")

        if not need_policy_update:
            handler.wait(timeout=1.0)

    log.info("Stopping gateway")
    observer.stop()
    observer.join(timeout=5)

    if singbox_process:
        singbox_process.terminate()
        try:
            singbox_process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            singbox_process.kill()

    if boringtun_process:
        boringtun_process.terminate()
        try:
            boringtun_process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            boringtun_process.kill()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        log.exception("Gateway startup/runtime failure")
        if singbox_process:
            singbox_process.terminate()
        if boringtun_process:
            boringtun_process.terminate()
        sys.exit(1)
