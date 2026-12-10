"""Shared allowlist merge core (sing-box-agnostic).

The single implementation of allowlist parsing, loading, union-merging and
conflict detection. Pure UNION (most-permissive) — no restrictive override, no
specificity precedence. Imported by:

- ``egress/gateway/scripts/controller.py`` (the gateway daemon) via
  ``egress/sing-box/scripts/singbox_loader.py`` — the loader turns a
  ``MergedResult`` into sing-box's rule format; the daemon watches the allowlist
  dirs and reruns merge → load on change.
- the TUI — imports this module directly (``tui-python/tui/reuse.py`` puts
  ``helper_scripts`` on ``sys.path``) and calls ``write_json`` / ``merge`` /
  ``merged_to_json`` for its source-of-truth view. No CLI subprocess.

Because the gateway and the TUI share this one module, they cannot drift.

The accounting API (``Rule``, ``Bound``, ``load_rules_with_source``,
``coverage_bounds``) retains the original source-tagged rules that the union
merge destroys, so the TUI can show collapsable bound units with source
attribution. It does NOT change the merged output sing-box receives.

This module is not sing-box- or egress-specific, so it lives in
``helper_scripts/`` (the gateway image build copies it flat into
``/opt/gateway/scripts/`` alongside ``controller.py`` and ``singbox_loader.py``).
"""
from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

# Domain validation prefers the `idna` + `validators` libraries (pinned in the
# gateway image and the TUI venv). When they are not importable (e.g. running
# tests/network with bare host python3), fall back to stdlib equivalents so
# the merge logic — and the union-semantics oracle — stays host-runnable. The
# fallback matches the original controller.py semantics.
try:
    import idna as _idna

    _IDNAError = _idna.IDNAError

    def _idna_encode(domain: str) -> str:
        return _idna.encode(domain).decode("ascii")
except ImportError:  # pragma: no cover - exercised only on bare host python3
    _IDNAError = UnicodeError

    def _idna_encode(domain: str) -> str:
        return domain.encode("idna").decode("ascii")

try:
    import validators as _validators

    def _domain_valid(domain: str) -> bool:
        return bool(_validators.domain(domain))
except ImportError:  # pragma: no cover
    import re as _re

    _LABEL = _re.compile(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?")

    def _domain_valid(domain: str) -> bool:
        if not domain or len(domain) > 253:
            return False
        labels = domain.split(".")
        if any(not l or len(l) > 63 for l in labels):
            return False
        return all(_LABEL.fullmatch(l) for l in labels)

log = logging.getLogger("allowlist-core")

# ---- local-host keywords (@container-host / @wsl-host) ----
# Addresses are set by start_gateway.py in the gateway container; empty when
# unknown (e.g. when merge_allowlist.py runs on the host without them set).
CONTAINER_HOST_IP = os.getenv("CONTAINER_HOST_IP", "")
WSL_HOST_IP = os.getenv("WSL_HOST_IP", "")
WSL_HOST_NAME = os.getenv("WSL_HOST_NAME", "")

LOCAL_HOSTS = [
    ("@container-host", CONTAINER_HOST_IP,
     ["host.containers.internal", "host.docker.internal"]),
    ("@wsl-host", WSL_HOST_IP, [WSL_HOST_NAME] if WSL_HOST_NAME else []),
]
LOCAL_HOST_KEYWORDS = tuple(k for k, _, _ in LOCAL_HOSTS)


# ---- line reading ----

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


# Alias matching merge_allowlist.py's older name.
def read_entries(path: Path):
    return read_lines(path)


# ---- parsers ----

def normalize_domain(value: str):
    """Return (kind, domain) where kind is 'exact' or 'suffix' (wildcard *.X).

    Validation uses the ``idna`` library (RFC 3490) for internationalization and
    ``validators.domain`` for label format, instead of a hand-rolled label regex.
    Semantics match the previous implementation for the existing allowlists
    (verified against the full baseline corpus)."""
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
        domain = _idna_encode(domain)
    except _IDNAError:
        raise ValueError(f"Invalid internationalized domain: {value}")
    if len(domain) > 253:
        raise ValueError(f"Domain too long: {value}")
    if not _domain_valid(domain):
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


# ---- protocols ----
# A rule's ports end in /tcp, /udp or /tcp,udp (e.g. example.com:443/tcp). The
# protocol is required, like the ports: a rule without it allows nothing.
# Merged rules carry "services": a frozenset of (protocol, port) pairs, so a
# union keeps each protocol's ports apart.

PROTOCOLS = ("tcp", "udp")
ALL_PROTOCOLS = ",".join(PROTOCOLS)


def parse_protocol(text: str) -> tuple:
    """'tcp' / 'udp' / 'tcp,udp' (any order, any case) -> protocols in PROTOCOLS order."""
    names = {p.strip().lower() for p in text.split(",")}
    unknown = names - set(PROTOCOLS)
    if unknown or not names:
        raise ValueError(f"Unknown protocol '{text}' (use tcp, udp or tcp,udp)")
    return tuple(p for p in PROTOCOLS if p in names)


def split_protocol(spec: str):
    """'443/tcp' -> ('443', ('tcp',)); '443' (no protocol) -> ('443', ())."""
    ports, sep, proto = spec.rpartition("/")
    if not sep:
        return spec, ()
    return ports, parse_protocol(proto)


def services(ports, protocols=PROTOCOLS) -> frozenset:
    return frozenset((proto, port) for proto in protocols for port in ports)


def parse_service_spec(spec: str) -> frozenset:
    """'80,443/tcp' -> {('tcp', 80), ('tcp', 443)}. No protocol -> empty."""
    port_spec, protocols = split_protocol(spec)
    return services(parse_port_spec(port_spec), protocols)


def service_groups(svcs) -> list:
    """Split services into (protocols, ports) groups: ports both protocols
    share, then the ports only one has. [(('tcp', 'udp'), {443}), (('tcp',), {80})]"""
    by_proto = {p: frozenset(port for proto, port in svcs if proto == p) for p in PROTOCOLS}
    common = frozenset.intersection(*by_proto.values())
    groups = [(PROTOCOLS, common)] if common else []
    for p in PROTOCOLS:
        only = by_proto[p] - common
        if only:
            groups.append(((p,), only))
    return groups


def format_service_specs(svcs) -> list:
    """Services as rule-style port specs: ['443/tcp,udp', '80/tcp']."""
    return [f"{format_port_spec(ports)}/{','.join(protos)}"
            for protos, ports in service_groups(svcs)]


def format_service_spec(svcs) -> str:
    return " ".join(format_service_specs(svcs))


def parse_ip_port_entry(value: str):
    if value.startswith("["):
        bracket_end = value.find("]")
        if bracket_end == -1:
            raise ValueError(f"Unclosed bracket in: {value}")
        addr_str = value[1:bracket_end]
        rest = value[bracket_end + 1:]
        if rest.startswith(":"):
            ports = parse_service_spec(rest[1:])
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
            int(split_protocol(port_spec)[0].replace(",", "").replace("-", ""))
        except ValueError:
            try:
                network = ipaddress.ip_network(value, strict=False)
                return str(network), None
            except ValueError:
                raise ValueError(f"Cannot parse entry: {value}")
        ports = parse_service_spec(port_spec)
    try:
        network = ipaddress.ip_network(addr_str, strict=False)
    except ValueError:
        raise ValueError(f"Invalid IP/CIDR: {addr_str}")
    return str(network), ports


def parse_domain_entry(value: str):
    """'example.com:443', 'example.com:9000-9005,9100/udp' -> (kind, domain, services).
    No ports -> None."""
    name, sep, port_spec = value.partition(":")
    ports = parse_service_spec(port_spec) if sep else None
    kind, domain = normalize_domain(name)
    return kind, domain, ports


def format_port_spec(ports):
    if not ports:
        return ""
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


def skip_without_ports(path, line_number, value):
    log.warning("%s:%d: '%s' has no port and allows nothing; add ports, e.g. '%s:443/tcp'",
                path, line_number, value, value)


def skip_without_protocol(path, line_number, value):
    log.warning("%s:%d: '%s' has no protocol and allows nothing; add /tcp, /udp or "
                "/tcp,udp, e.g. '%s/tcp'", path, line_number, value, value)


# ---- loaders (gateway-exact) ----

def load_domain_set(path: Path):
    """Returns two dicts, exact and suffix, each mapping domain -> services."""
    exact, suffix = {}, {}
    for line_number, value in read_lines(path):
        try:
            kind, domain, ports = parse_domain_entry(value)
        except ValueError as exc:
            raise ValueError(f"{path}:{line_number}: {exc}") from exc
        if ports is None:
            skip_without_ports(path, line_number, value)
            continue
        if not ports:
            skip_without_protocol(path, line_number, value)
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
        if ports is None:
            skip_without_ports(path, line_number, value)
            continue
        if not ports:
            skip_without_protocol(path, line_number, value)
            continue
        entries[network] = entries.get(network, frozenset()) | ports
    return entries


def allowlist_files(directory: Path, name: str):
    legacy = directory / f"{name}.txt"
    if legacy.exists():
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


# ---- merge (pure union, most-permissive) ----

def union_port_maps(a: dict, b: dict):
    merged = dict(a)
    for key, ports in b.items():
        merged[key] = merged.get(key, frozenset()) | ports
    return merged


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


# ---- formatting / conflict detection ----

def _fmt_domain_rule(domain, ports, kind):
    port_spec = format_service_spec(ports)
    label = f"*.{domain}" if kind == "suffix" else domain
    return f"{label}:{port_spec}" if port_spec else f"{label}:(no ports)"


def _fmt_ip_rule(network, ports):
    port_spec = format_service_spec(ports)
    body = f"[{network}]" if ipaddress.ip_network(network).version == 6 else network
    return f"{body}:{port_spec}" if port_spec else f"{body}:(no ports)"


def _ip_target_dim(network_str):
    net = ipaddress.ip_network(network_str)
    max_prefix = 128 if net.version == 6 else 32
    return "ip" if net.prefixlen == max_prefix else "cidr"


def detect_conflicts(base_exact, base_suffix, proj_exact, proj_suffix,
                     base_ips, proj_ips):
    """Return a table of overlapping rule pairs as a string (one row per
    pair), or "" if none. Columns: global, project, overlap."""
    rows = []

    def label(target_dim, a_ports, b_ports):
        dims = [target_dim]
        if a_ports & b_ports:
            dims.append("port")
        return ", ".join(dims)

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

    for net in set(base_ips) & set(proj_ips):
        dim = _ip_target_dim(net)
        rows.append((_fmt_ip_rule(net, base_ips[net]),
                     _fmt_ip_rule(net, proj_ips[net]),
                     label(dim, base_ips[net], proj_ips[net])))
    for bn in (ipaddress.ip_network(n) for n in base_ips):
        for pn in (ipaddress.ip_network(n) for n in proj_ips):
            if str(bn) == str(pn):
                continue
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


# =====================================================================
# Accounting: source-tagged originals + coverage bound grouping.
# The union merge above destroys source and per-rule identity; this API
# retains them so the TUI can display collapsable bound units with source.
# It does NOT change the merged output sing-box receives.
# =====================================================================

@dataclass
class Rule:
    """A single original allowlist line, tagged with its source."""
    source: str          # "baseline" | "project"
    kind: str            # "domain" | "ip"
    raw: str             # the original line (host:ports / ip:ports / @keyword:ports)
    host: str            # normalized host (domain as written, or IP/CIDR, or @keyword)
    ports: str           # formatted port spec (e.g. "443", "80,443", "8000-8010"), "" if none
    category: str = ""   # baseline .d category slug, or "" for catch-all / project
    protocol: str = ""   # "tcp", "udp", "tcp,udp"; "" = none given (allows nothing)


def _category_files(kind: str, directory: Path):
    """(category_slug, path) for each baseline file of this kind; catch-all first."""
    files = []
    main = directory / ("allowed_domains.conf" if kind == "domain" else "allowed_ips.conf")
    if main.is_file():
        files.append(("", main))
    ddir = directory / ("allowed_domains.d" if kind == "domain" else "allowed_ips.d")
    if ddir.is_dir():
        for p in sorted(ddir.glob("*.conf")):
            files.append((p.stem, p))
    return files


def _rule_ports(spec: str):
    """'80,443/tcp' -> ('80,443', 'tcp'); '443' -> ('443', '')."""
    port_spec, protocols = split_protocol(spec)
    return format_port_spec(frozenset(parse_port_spec(port_spec))), ",".join(protocols)


def _parse_rule_line(value: str, source: str, category: str) -> Rule | None:
    """Parse one allowlist line into a Rule. Returns None on a portless/skipped line.
    Tolerant: @keyword lines keep the keyword as host (kind 'ip')."""
    raw = value
    # @keyword?
    keyword = next((k for k in LOCAL_HOST_KEYWORDS
                    if value == k or value.startswith(k + ":")), None)
    if keyword:
        rest = value[len(keyword):]
        ports, protocol = "", ""
        if rest.startswith(":"):
            try:
                ports, protocol = _rule_ports(rest[1:])
            except ValueError:
                ports, protocol = "", ""
        return Rule(source, "ip", raw, keyword, ports, category, protocol)
    # domain first
    name, sep, port_spec = value.partition(":")
    try:
        kind_tag, domain = normalize_domain(name)
        ports, protocol = _rule_ports(port_spec) if sep else ("", "")
        host = f"*.{domain}" if kind_tag == "suffix" else domain
        return Rule(source, "domain", raw, host, ports, category, protocol)
    except ValueError:
        pass
    # ip / cidr
    try:
        network, _ = parse_ip_port_entry(value)
        if value.startswith("["):
            port_spec = value[value.find("]") + 1:].removeprefix(":")
        elif value.count(":") == 1:
            port_spec = value.partition(":")[2]
        else:
            port_spec = ""            # bare IPv6 address/CIDR, no ports
        ports, protocol = _rule_ports(port_spec) if port_spec else ("", "")
        return Rule(source, "ip", raw, str(network), ports, category, protocol)
    except ValueError:
        return None


def load_rules_with_source(baseline_dir, project_dir) -> list[Rule]:
    """Load baseline + project rules, each tagged with source (and category for
    baseline). Portless lines are skipped (they allow nothing). Bad lines are
    skipped with a warning rather than raising, so the TUI never crashes on a
    malformed entry."""
    bdir = Path(baseline_dir)
    pdir = Path(project_dir)
    rules: list[Rule] = []
    for kind in ("domain", "ip"):
        for cat, path in _category_files(kind, bdir):
            for _, value in read_lines(path):
                r = _parse_rule_line(value, "baseline", cat)
                if r is not None:
                    rules.append(r)
    for kind, fname in (("domain", "allowed_domains.conf"), ("ip", "allowed_ips.conf")):
        for _, value in read_lines(pdir / fname):
            r = _parse_rule_line(value, "project", "")
            if r is not None:
                rules.append(r)
    return rules


@dataclass
class Bound:
    members: list[Rule]
    superset: Rule
    superset_index: int = -1
    member_indices: list[int] = field(default_factory=list)

    @property
    def id(self) -> str:
        return "|".join(sorted(f"{m.source}:{m.kind}:{m.host}:{m.ports}/{m.protocol}"
                               for m in self.members))

    @property
    def is_multi(self) -> bool:
        return len(self.members) > 1


def _port_overlap(a: Rule, b: Rule) -> bool:
    """True if the two rules' port sets overlap. An empty port spec means "all
    ports", which overlaps anything. Disjoint ports (e.g. :443 vs :80 on the
    same host) do NOT overlap — such rules match different traffic and must not
    be grouped as a parent/child bound. Nor do rules for different protocols
    (a rule without a protocol allows nothing and overlaps nothing)."""
    if not set(a.protocol.split(",")) & set(b.protocol.split(",")):
        return False
    if not a.ports or not b.ports:
        return True
    try:
        pa = set(parse_port_spec(a.ports))
        pb = set(parse_port_spec(b.ports))
        return not pa.isdisjoint(pb)
    except Exception:
        return True


def _host_overlap(a: Rule, b: Rule) -> bool:
    if a.kind != b.kind:
        return False
    if a.kind == "domain":
        if a.host == b.host:
            return _port_overlap(a, b)
        for x, y in ((a, b), (b, a)):
            if x.host.startswith("*."):
                base = x.host[1:]  # ".github.com"
                if base and y.host.endswith(base) and y.host != base[1:]:
                    return _port_overlap(a, b)
        return False
    # ip / cidr / @keyword
    if a.host.startswith("@") or b.host.startswith("@"):
        return a.host == b.host and _port_overlap(a, b)
    try:
        na = ipaddress.ip_network(a.host, strict=False)
        nb = ipaddress.ip_network(b.host, strict=False)
        if na.overlaps(nb):
            return _port_overlap(a, b)
        return False
    except Exception:
        return a.host == b.host and _port_overlap(a, b)


def _permissiveness(r: Rule) -> tuple:
    """Lower = more permissive. Wildcard > exact; broader CIDR > narrower;
    more ports > fewer; baseline wins ties."""
    if r.kind == "domain":
        base = r.host[2:] if r.host.startswith("*.") else r.host
        wild = 0 if r.host.startswith("*.") else 1
        labels = base.count(".") + 1 if base else 0
        host_key = (wild, labels)
    elif r.host.startswith("@"):
        host_key = (0, 0)
    else:
        try:
            host_key = (ipaddress.ip_network(r.host, strict=False).prefixlen,)
        except Exception:
            host_key = (128,)
    try:
        nports = len(parse_port_spec(r.ports)) if r.ports else 0
    except Exception:
        nports = 0
    ports_key = (0 if not r.ports else 1, -nports, -len([p for p in r.protocol.split(",") if p]))
    src_key = 0 if r.source == "baseline" else 1
    return (host_key, ports_key, src_key)


def coverage_bounds(rules: list[Rule]) -> list[Bound]:
    """Group rules into overlapping bound units by host coverage (union-find):
    wildcard `*.X` covers exact subdomains of X; overlapping IP CIDRs; same
    host/keyword. The superset is the most-permissive member."""
    n = len(rules)
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    for i in range(n):
        for j in range(i + 1, n):
            if _host_overlap(rules[i], rules[j]):
                union(i, j)
    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    out = []
    for idxs in groups.values():
        members = [rules[i] for i in idxs]
        sup_local = min(range(len(members)), key=lambda k: _permissiveness(members[k]))
        sup = members[sup_local]
        out.append(Bound(members=members, superset=sup,
                         superset_index=idxs[sup_local], member_indices=list(idxs)))
    return out


# =====================================================================
# MergedResult: the one canonical merge output.
# Sing-box-agnostic: the merged maps (union, most-permissive) PLUS the
# source-tagged original rules and coverage bounds (accounting — the merge
# destroys source/identity, so it is retained alongside). singbox_loader turns
# the merged maps into sing-box's rule format; the TUI reads the JSON form.
# =====================================================================

@dataclass
class MergedResult:
    exact_domains: dict       # domain -> services (frozenset of (protocol, port))
    suffix_domains: dict      # domain -> services
    ip_port_entries: dict     # network -> services, normalized
    rules: list               # source-tagged original Rules (accounting)
    bounds: list              # coverage Bounds over `rules` (accounting)
    conflicts: str = ""       # conflict-report string ("" if none)


def merge(baseline_dir, project_dir) -> MergedResult:
    """Pure union merge (most-permissive) + source-tagged accounting. The single
    entry point used by the gateway (via singbox_loader) and the CLI/TUI."""
    bdir, pdir = Path(baseline_dir), Path(project_dir)
    be, bs = load_domain_dir(bdir)
    bi = load_ip_dir(bdir)
    pe, ps = load_domain_dir(pdir)
    pi = load_ip_dir(pdir)
    conflicts = detect_conflicts(be, bs, pe, ps, bi, pi)
    me, ms = merge_domain_sets(be, bs, pe, ps)
    mip = normalize_ip_entries(merge_ip_port_maps(bi, pi))
    rules = load_rules_with_source(bdir, pdir)
    bounds = coverage_bounds(rules)
    return MergedResult(me, ms, mip, rules, bounds, conflicts)


def merged_to_json(result: MergedResult, project_id: str = "") -> dict:
    """The one JSON representation: merged maps + source-tagged rules + bounds.
    Consumed by the TUI as truth; singbox_loader consumes the MergedResult
    directly for sing-box outputs."""
    return {
        "project_id": project_id,
        "exact_domains": {d: format_service_spec(p) for d, p in result.exact_domains.items()},
        "suffix_domains": {d: format_service_spec(p) for d, p in result.suffix_domains.items()},
        "ip_port_entries": {n: format_service_spec(p) for n, p in result.ip_port_entries.items()},
        "rules": [
            {"source": r.source, "kind": r.kind, "raw": r.raw,
             "host": r.host, "ports": r.ports, "protocol": r.protocol,
             "category": r.category}
            for r in result.rules
        ],
        "bounds": [
            {"superset_index": b.superset_index, "member_indices": b.member_indices,
             "id": b.id, "is_multi": b.is_multi}
            for b in result.bounds
        ],
        "conflicts": result.conflicts,
    }


def write_json(baseline_dir, project_dir, project_id: str = "", out_path=None) -> dict:
    """Merge and write the canonical JSON to ``out_path`` (a path or '-' for
    stdout), returning the dict. The TUI calls this directly as its source of
    truth — no CLI subprocess. If ``out_path`` is None, no file is written."""
    result = merge(baseline_dir, project_dir)
    data = merged_to_json(result, project_id)
    if out_path is None:
        return data
    import json as _json
    text = _json.dumps(data, indent=2)
    if out_path == "-":
        print(text)
    else:
        out = Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
    return data

