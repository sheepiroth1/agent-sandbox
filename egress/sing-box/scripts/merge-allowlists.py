#!/usr/bin/env python3
"""
Merge baseline and project-specific allowlists into the per-agent merged
directory that controller.py reads.

Usage:
    merge-allowlists.py --baseline-dir /path/to/baseline \
                        --project-dir  /path/to/project-allowlist/<session> \
                        --output-dir   /path/to/merged/<agent-id>

Exit codes:
    0  Merge succeeded (may have printed warnings).
    1  Fatal error (missing files, parse failure).
    2  Conflicts detected that require user resolution.
"""

import ipaddress
import os
import re
import sys
import textwrap

from pathlib import Path


# ── domain helpers ──────────────────────────────────────────────────────────

def normalize_domain(value: str):
    value = value.strip().lower().rstrip(".")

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
            or not re.fullmatch(
                r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?",
                label,
            )
        ):
            raise ValueError(f"Invalid domain: {value}")

    return ("*." + domain) if wildcard else domain


def read_entries(path: Path):
    if not path.exists():
        return []

    entries = []

    for line_number, raw in enumerate(
        path.read_text(encoding="utf-8").splitlines(),
        start=1,
    ):
        value = raw.strip()

        if not value or value.startswith("#"):
            continue

        entries.append((line_number, value))

    return entries


def load_domain_set(path: Path):
    domains = set()

    for line_number, value in read_entries(path):
        try:
            domains.add(normalize_domain(value))
        except ValueError as exc:
            raise ValueError(f"{path}:{line_number}: {exc}") from exc

    return domains


# ── IP:port helpers ─────────────────────────────────────────────────────────

def parse_port_spec(spec: str):
    ports = []

    for part in spec.split(","):
        part = part.strip()

        if "-" in part:
            low_str, high_str = part.split("-", 1)
            low = int(low_str.strip())
            high = int(high_str.strip())

            if not (1 <= low <= 65535 and 1 <= high <= 65535 and low <= high):
                raise ValueError(f"Invalid port range: {part}")

            ports.extend(range(low, high + 1))
        else:
            port = int(part)

            if not 1 <= port <= 65535:
                raise ValueError(f"Port out of range: {port}")

            ports.append(port)

    return frozenset(ports)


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
                return str(addr), None, value
            except ValueError:
                pass

            try:
                network = ipaddress.ip_network(value, strict=False)
                return str(network), None, value
            except ValueError:
                raise ValueError(f"Cannot parse IPv6 entry: {value}")

        if colon_count == 0:
            try:
                network = ipaddress.ip_network(value, strict=False)
                return str(network), None, value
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
                return str(network), None, value
            except ValueError:
                raise ValueError(f"Cannot parse entry: {value}")

        ports = parse_port_spec(port_spec)

    try:
        network = ipaddress.ip_network(addr_str, strict=False)
    except ValueError:
        raise ValueError(f"Invalid IP/CIDR: {addr_str}")

    return str(network), ports, value


def load_ip_port_set(path: Path):
    entries = {}

    for line_number, value in read_entries(path):
        try:
            network, ports, raw = parse_ip_port_entry(value)
            entries[network] = (ports, raw)
        except ValueError as exc:
            raise ValueError(f"{path}:{line_number}: {exc}") from exc

    return entries


# ── conflict detection ──────────────────────────────────────────────────────

def detect_domain_conflicts(baseline: set, project: set):
    conflicts = []

    baseline_exact = {d for d in baseline if not d.startswith("*.")}
    baseline_wild = {d for d in baseline if d.startswith("*.")}
    project_exact = {d for d in project if not d.startswith("*.")}
    project_wild = {d for d in project if d.startswith("*.")}

    for exact in baseline_exact:
        for wild in project_wild:
            suffix = wild[1:]
            if exact.endswith(suffix) or exact == suffix[1:]:
                conflicts.append(
                    f"  baseline exact '{exact}' is covered by "
                    f"project wildcard '{wild}'"
                )

    for exact in project_exact:
        for wild in baseline_wild:
            suffix = wild[1:]
            if exact.endswith(suffix) or exact == suffix[1:]:
                conflicts.append(
                    f"  project exact '{exact}' is already covered by "
                    f"baseline wildcard '{wild}'"
                )

    return conflicts


def detect_ip_conflicts(baseline: dict, project: dict):
    conflicts = []

    for network, (b_ports, b_raw) in baseline.items():
        if network in project:
            p_ports, p_raw = project[network]

            if b_ports is None and p_ports is not None:
                conflicts.append(
                    f"  IP {network}: baseline allows ALL ports, "
                    f"project restricts to specific ports ({p_raw})"
                )
            elif b_ports is not None and p_ports is None:
                conflicts.append(
                    f"  IP {network}: project allows ALL ports, "
                    f"baseline restricts to specific ports ({b_raw})"
                )
            elif b_ports is not None and p_ports is not None:
                if b_ports != p_ports:
                    conflicts.append(
                        f"  IP {network}: different port sets — "
                        f"baseline ({b_raw}) vs project ({p_raw}); "
                        f"merge will union both"
                    )

    b_networks = [
        ipaddress.ip_network(n) for n in baseline
    ]
    p_networks = [
        ipaddress.ip_network(n) for n in project
    ]

    for bn in b_networks:
        for pn in p_networks:
            if str(bn) == str(pn):
                continue
            if bn.overlaps(pn):
                conflicts.append(
                    f"  Overlapping CIDRs: baseline {bn} / project {pn}"
                )

    return conflicts


# ── merge logic ─────────────────────────────────────────────────────────────

def format_port_spec(ports):
    if ports is None:
        return ""

    sorted_ports = sorted(ports)

    ranges = []
    start = sorted_ports[0]
    end = start

    for p in sorted_ports[1:]:
        if p == end + 1:
            end = p
        else:
            ranges.append((start, end))
            start = p
            end = p

    ranges.append((start, end))

    parts = []
    for s, e in ranges:
        if s == e:
            parts.append(str(s))
        else:
            parts.append(f"{s}-{e}")

    return ",".join(parts)


def merge_domains(baseline: set, project: set):
    return sorted(baseline | project)


def merge_ip_ports(baseline: dict, project: dict):
    merged = dict(baseline)

    for network, (p_ports, p_raw) in project.items():
        if network in merged:
            b_ports, b_raw = merged[network]

            if b_ports is None or p_ports is None:
                merged_ports = None
            else:
                merged_ports = b_ports | p_ports

            merged[network] = (merged_ports, p_raw)
        else:
            merged[network] = (p_ports, p_raw)

    return merged


def write_merged_domains(domains, output_path: Path):
    output_path.parent.mkdir(parents=True, exist_ok=True)

    lines = [
        "# Merged allowlist (baseline + project). Auto-generated.\n"
    ]

    for domain in domains:
        lines.append(domain + "\n")

    output_path.write_text("".join(lines), encoding="utf-8")


def write_merged_ip_ports(entries: dict, output_path: Path):
    output_path.parent.mkdir(parents=True, exist_ok=True)

    lines = [
        "# Merged allowlist (baseline + project). Auto-generated.\n"
    ]

    for network, (ports, _raw) in sorted(entries.items()):
        addr = ipaddress.ip_network(network)
        port_spec = format_port_spec(ports)

        if addr.version == 6:
            if port_spec:
                lines.append(f"[{network}]:{port_spec}\n")
            else:
                lines.append(f"{network}\n")
        else:
            if port_spec:
                lines.append(f"{network}:{port_spec}\n")
            else:
                lines.append(f"{network}\n")

    output_path.write_text("".join(lines), encoding="utf-8")


# ── main ────────────────────────────────────────────────────────────────────

def main():
    import argparse

    parser = argparse.ArgumentParser(
        description="Merge baseline and project allowlists."
    )

    parser.add_argument(
        "--baseline-dir", required=True,
        help="Directory containing baseline allowed_domains.conf and allowed_ips.conf",
    )
    parser.add_argument(
        "--project-dir", required=True,
        help="Directory containing project-specific allowlists",
    )
    parser.add_argument(
        "--output-dir", required=True,
        help="Output directory for merged allowlists",
    )
    parser.add_argument(
        "--strict", action="store_true",
        help="Exit with code 2 on any conflict instead of warning",
    )

    args = parser.parse_args()

    baseline_dir = Path(args.baseline_dir)
    project_dir = Path(args.project_dir)
    output_dir = Path(args.output_dir)

    errors = []

    try:
        baseline_domains = load_domain_set(
            baseline_dir / "allowed_domains.conf"
        )
    except ValueError as exc:
        errors.append(f"Baseline domains: {exc}")
        baseline_domains = set()

    try:
        project_domains = load_domain_set(
            project_dir / "allowed_domains.conf"
        )
    except ValueError as exc:
        errors.append(f"Project domains: {exc}")
        project_domains = set()

    try:
        baseline_ips = load_ip_port_set(
            baseline_dir / "allowed_ips.conf"
        )
    except ValueError as exc:
        errors.append(f"Baseline IPs: {exc}")
        baseline_ips = {}

    try:
        project_ips = load_ip_port_set(
            project_dir / "allowed_ips.conf"
        )
    except ValueError as exc:
        errors.append(f"Project IPs: {exc}")
        project_ips = {}

    if errors:
        print("ERRORS parsing allowlists:", file=sys.stderr)
        for err in errors:
            print(f"  {err}", file=sys.stderr)
        sys.exit(1)

    domain_conflicts = detect_domain_conflicts(
        baseline_domains, project_domains,
    )

    ip_conflicts = detect_ip_conflicts(
        baseline_ips, project_ips,
    )

    all_conflicts = domain_conflicts + ip_conflicts

    if all_conflicts:
        print("CONFLICTS detected between baseline and project allowlists:")
        for conflict in all_conflicts:
            print(conflict)
        print()

        if args.strict:
            print(
                "Strict mode: resolve the conflicts above and re-run.",
                file=sys.stderr,
            )
            sys.exit(2)
        else:
            print(
                "Proceeding with union merge. "
                "Review the conflicts above."
            )

    merged_domains = merge_domains(baseline_domains, project_domains)
    merged_ips = merge_ip_ports(baseline_ips, project_ips)

    write_merged_domains(merged_domains, output_dir / "allowed_domains.conf")
    write_merged_ip_ports(merged_ips, output_dir / "allowed_ips.conf")

    total_domains = len(merged_domains)
    total_ips = len(merged_ips)
    overlap_domains = len(baseline_domains & project_domains)

    print(f"Merged allowlists written to {output_dir}")
    print(f"  Domains: {total_domains} ({overlap_domains} duplicates removed)")
    print(f"  IP entries: {total_ips}")

    if all_conflicts:
        sys.exit(0)


if __name__ == "__main__":
    main()
