"""sing-box output formatting + writing.

The only module that knows sing-box's rule/file schema. Turns a
``merge_allowlist.MergedResult`` into:
- the merged allowlist ``.conf`` files (``write_merged_files``), and
- the ``sandbox-allow.json`` rule set sing-box watches (``write_rule_set``).

Sing-box-agnostic merge logic lives in ``merge_allowlist``; if another stack
were used it would get its own loader. ``controller.py`` (the daemon) calls
``merge_allowlist.merge`` then this module to regenerate outputs on a change.
"""
from __future__ import annotations

import ipaddress
import json
import os
import sys
import tempfile
from pathlib import Path

# merge_allowlist lives in helper_scripts/ (host) and is a flat sibling in the
# gateway container (/opt/gateway/scripts/). Add both to sys.path.
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
_REPO = os.path.dirname(os.path.dirname(os.path.dirname(_HERE)))
_HELP = os.path.join(_REPO, "helper_scripts")
if os.path.isdir(_HELP) and _HELP not in sys.path:
    sys.path.insert(0, _HELP)
import merge_allowlist as ac


# ---- file-write helpers (used for sing-box watched outputs) ----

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
    """Rewrite a file sing-box fsnotify-watches, atomically.

    Per the sing-box rule-set documentation (>= 1.10.0 reloads local
    rule-sets on file change): do NOT edit the live JSON in place. Write a
    complete replacement to a temp file in the SAME directory (hence the
    same filesystem, so the rename is atomic), then rename it over the
    target. sing-box watches the file and reloads after the rename.

    The temp file must be on the same filesystem as the target —
    tempfile.mkstemp(dir=path.parent) guarantees that."""
    atomic_write(path, json.dumps(data, indent=2) + "\n")


# ---- merged .conf output ----

def write_merged_files(project_id, result: ac.MergedResult, merged_dir: Path):
    """Write the merged allowlist .conf files (the union, most-permissive)."""
    out_dir = Path(merged_dir) / project_id
    out_dir.mkdir(parents=True, exist_ok=True)
    domain_lines = ["# Merged allowlist (baseline + project). Auto-generated.\n"]
    for d in sorted(result.exact_domains):
        domain_lines.append(f"{d}:{ac.format_port_spec(result.exact_domains[d])}\n")
    for d in sorted(result.suffix_domains):
        domain_lines.append(f"*.{d}:{ac.format_port_spec(result.suffix_domains[d])}\n")
    atomic_write(out_dir / "allowed_domains.conf", "".join(domain_lines))
    ip_lines = ["# Merged allowlist (baseline + project). Auto-generated.\n"]
    for network, ports in sorted(result.ip_port_entries.items()):
        ps = ac.format_port_spec(ports)
        body = f"[{network}]" if ipaddress.ip_network(network).version == 6 else network
        ip_lines.append(f"{body}:{ps}\n")
    atomic_write(out_dir / "allowed_ips.conf", "".join(ip_lines))


# ---- policy dict (the shape compile_project_policy returned) ----

def policy_dict(result: ac.MergedResult) -> dict:
    """The policy dict the gateway's rule-builder and tests expect:
    {exact_domains, domain_suffixes, ip_port_entries: [(net, sorted_ports), ...]}."""
    return {
        "exact_domains": result.exact_domains,
        "domain_suffixes": result.suffix_domains,
        "ip_port_entries": [(net, sorted(ports))
                            for net, ports in sorted(result.ip_port_entries.items())],
    }


# ---- sing-box rule set ----

def sandbox_source_cidrs(sandbox):
    cidrs = [f"{sandbox['wg_address']}/32"]
    if sandbox.get("wg6_address"):
        cidrs.append(f"{sandbox['wg6_address']}/128")
    return cidrs


def build_all_rules(sandboxes, policies) -> list:
    """Turn per-sandbox policies into sing-box rule objects (one per distinct
    port set per sandbox). Mirrors the original controller.py construction."""
    all_rules = []
    for sandbox in sandboxes:
        policy = policies[sandbox["id"]]
        source = sandbox_source_cidrs(sandbox)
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
            all_rules.append({"source_ip_cidr": source,
                              "ip_cidr": sorted(networks), "port": list(ports)})
    return all_rules


def write_rule_set(sandboxes, policies, rule_dir: Path):
    rules = build_all_rules(sandboxes, policies)
    write_watched_json(Path(rule_dir) / "sandbox-allow.json",
                       {"version": 3, "rules": rules})
