"""Allowlist controller: baseline + per-project, merged view with source.

Loads baseline (allowed_domains.conf + allowed_domains.d/*.conf, and the IP
equivalents) and per-project sets using the reused parsers. Computes the
merged view with per-entry source (baseline / project / both) IN THE TUI, so
the gateway-critical merge-allowlists.py output is never touched.

Write-back is line-oriented and preserves comments/blank lines.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .. import paths, reuse

normalize_domain = reuse.normalize_domain
parse_port_spec = reuse.parse_port_spec
parse_ip_port_entry = reuse.parse_ip_port_entry
read_entries = reuse.read_entries
format_port_spec = reuse.format_port_spec


@dataclass
class Rule:
    source: str          # "baseline" | "project"
    kind: str            # "domain" | "ip"
    raw: str             # the original line (host:ports / ip:ports)
    host: str            # normalized host/domain or ip/cidr
    ports: str           # formatted port spec (e.g. "443", "80,443", "8000-8010")
    category: str = ""   # baseline .d category name, or "" for catch-all / project


@dataclass
class CategoryFile:
    name: str            # category slug (e.g. "ai-services") or "" for catch-all
    path: Path
    kind: str            # "domain" | "ip"


# ---- locations ----

def _baseline_dir() -> Path:
    return paths.singbox_dir() / "baseline-allowlist"

def _project_dir(project_id: str) -> Path:
    return paths.singbox_dir() / "project-allowlist" / project_id

def _harness_dir(harness: str) -> Path:
    return paths.agent_sandbox_root() / harness


# ---- category files ----

def baseline_category_files(kind: str) -> list[CategoryFile]:
    """kind = 'domain' | 'ip'. Returns catch-all first, then .d/*.conf files."""
    bdir = _baseline_dir()
    files = []
    main = bdir / ("allowed_domains.conf" if kind == "domain" else "allowed_ips.conf")
    if main.is_file():
        files.append(CategoryFile(name="", path=main, kind=kind))
    ddir = bdir / ("allowed_domains.d" if kind == "domain" else "allowed_ips.d")
    if ddir.is_dir():
        for p in sorted(ddir.glob("*.conf")):
            files.append(CategoryFile(name=p.stem, path=p, kind=kind))
    return files

def create_category(name: str) -> Path:
    """Create allowed_domains.d/<name>.conf + allowed_ips.d/<name>.conf. Refuse duplicates."""
    slug = re.sub(r"[^a-z0-9._-]", "-", name.lower()).strip("-")
    if not slug:
        raise ValueError("invalid category name")
    bdir = _baseline_dir()
    for kind, ddir in (("domain", bdir / "allowed_domains.d"), ("ip", bdir / "allowed_ips.d")):
        ddir.mkdir(parents=True, exist_ok=True)
        p = ddir / f"{slug}.conf"
        if p.exists():
            raise ValueError(f"category file already exists: {p}")
        p.write_text(f"# {slug} allowlist (created by agent-sandbox TUI)\n")
    return bdir / "allowed_domains.d" / f"{slug}.conf"


# ---- loading ----

def _load_rules_from(path: Path, source: str, category: str) -> list[Rule]:
    rules = []
    if not path.is_file():
        return rules
    for lineno, value in read_entries(path):
        # Try domain first, then ip.
        try:
            host = normalize_domain(value.split(":")[0] if ":" in value else value)
            kind = "domain"
            # ports: everything after first colon (domains have one colon)
            parts = value.split(":", 1)
            ports = parts[1] if len(parts) == 2 else ""
            rules.append(Rule(source, kind, value, host, ports, category))
            continue
        except ValueError:
            pass
        try:
            network, pset, raw = parse_ip_port_entry(value)
            from ..reuse import format_port_spec
            ports = format_port_spec(pset) if pset else ""
            rules.append(Rule(source, "ip", value, str(network), ports, category))
        except ValueError:
            continue
    return rules

def load_baseline() -> list[Rule]:
    rules = []
    for kind in ("domain", "ip"):
        for cf in baseline_category_files(kind):
            rules.extend(_load_rules_from(cf.path, "baseline", cf.name))
    return rules

def load_project(project_id: str) -> list[Rule]:
    pdir = _project_dir(project_id)
    rules = []
    for kind, fname in (("domain", "allowed_domains.conf"), ("ip", "allowed_ips.conf")):
        rules.extend(_load_rules_from(pdir / fname, "project", ""))
    return rules


# ---- merged view ----

def merged_view(project_id: str) -> list[Rule]:
    """Baseline + project, each row tagged with its source. A host in both
    sources yields two rows (one per source) — the TUI renders them adjacent."""
    return load_baseline() + load_project(project_id)


def overlap_for(rule: Rule, all_rules: list[Rule]) -> str:
    """Return overlap type(s) with other rules: 'domain', 'port', 'ip', or '-'."""
    types = set()
    for other in all_rules:
        if other is rule or other.source == rule.source:
            continue
        if rule.kind != other.kind:
            continue
        # domain overlap: wildcard coverage or exact match
        if rule.kind == "domain":
            rh, oh = rule.host, other.host
            if rh == oh:
                types.add("domain")
                if rule.ports and other.ports and rule.ports != other.ports:
                    types.add("port")
            elif rh.startswith("*.") and oh.endswith(rh[1:]):
                types.add("domain")
            elif oh.startswith("*.") and rh.endswith(oh[1:]):
                types.add("domain")
        else:
            if rule.host == other.host:
                types.add("ip")
                if rule.ports and other.ports and rule.ports != other.ports:
                    types.add("port")
    return ", ".join(sorted(types)) if types else "-"


# ---- collapsable bound units (union semantics, per merge-allowlists/controller) ----

@dataclass
class Bound:
    """A group of rules that share the rule-merging union key (same exact domain,
    same wildcard suffix, or same IP network). `superset` is the most-permissive
    member (broadest port set; baseline wins ties). Collapsed, the bound displays
    the **union** (effective merged rule); expanded, the individual members."""
    members: list[Rule]
    superset: Rule

    @property
    def id(self) -> str:
        return "|".join(sorted(f"{m.source}:{m.kind}:{m.host}:{m.ports}" for m in self.members))

    @property
    def is_multi(self) -> bool:
        return len(self.members) > 1

    @property
    def union_ports(self) -> str:
        """Effective port set = union of all members' ports (the merge result)."""
        ports: set[int] = set()
        for m in self.members:
            if m.ports in ("", "-"):
                continue
            try:
                ports |= set(parse_port_spec(m.ports))
            except Exception:
                pass
        return format_port_spec(frozenset(ports)) if ports else "-"

    @property
    def sources(self) -> str:
        return ", ".join(sorted({m.source for m in self.members}))

    @property
    def category(self) -> str:
        for m in self.members:
            if m.source == "baseline" and m.category:
                return m.category
        return ""


def _union_key(r: Rule) -> tuple:
    """The key the rule-merging union uses: exact-domain / wildcard-suffix / IP
    network. Rules with the same key are unioned by the gateway (port sets merged);
    rules with different keys (e.g. `*.github.com` vs `api.github.com`, or
    overlapping-but-distinct CIDRs like `10.0.0.0/8` vs `10.1.0.0/16`) are separate.
    This mirrors `controller.py`'s exact/suffix/ip_port maps + `union_port_maps`."""
    if r.kind == "domain":
        if r.host.startswith("*."):
            return ("suffix", r.host[2:])
        return ("exact", r.host)
    return ("ip", r.host)


def _port_count(spec: str) -> int:
    try:
        return len(parse_port_spec(spec))
    except Exception:
        return 0


def _permissiveness(r: Rule) -> tuple:
    """Within a union bound all members share the same host/network, so the most
    permissive member is the one with the broadest port set. Portless entries
    (ports == ''/'-') allow nothing and rank least. baseline wins ties."""
    if r.ports in ("", "-"):
        ports_key = (2, 0)          # portless: least permissive
    else:
        ports_key = (1, -_port_count(r.ports))  # more ports = more permissive
    src_key = 0 if r.source == "baseline" else 1
    return (ports_key, src_key)


def bounds_for(project_id: str) -> list[Bound]:
    """Group merged rules by their union key — the same grouping the rule-merging
    union applies. Same key => one bound; different keys => separate bounds."""
    rules = merged_view(project_id)
    groups: dict[tuple, list[Rule]] = {}
    order: list[tuple] = []
    for r in rules:
        k = _union_key(r)
        if k not in groups:
            groups[k] = []
            order.append(k)
        groups[k].append(r)
    out = []
    for k in order:
        members = groups[k]
        sup = min(members, key=_permissiveness)
        out.append(Bound(members=members, superset=sup))
    return out


# ---- write-back (line-oriented, preserves comments) ----

def _append_line(path: Path, line: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = path.read_text() if path.is_file() else ""
    if text and not text.endswith("\n"):
        text += "\n"
    text += line + "\n"
    path.write_text(text)

def _remove_line(path: Path, line: str) -> None:
    if not path.is_file():
        return
    lines = path.read_text().splitlines()
    out = [l for l in lines if l.strip() != line.strip()]
    path.write_text("\n".join(out) + ("\n" if out else ""))

def _replace_line(path: Path, old: str, new: str) -> None:
    if not path.is_file():
        return
    lines = path.read_text().splitlines()
    out = [new if l.strip() == old.strip() else l for l in lines]
    path.write_text("\n".join(out) + "\n")


# ---- project CRUD ----

def _project_file(project_id: str, kind: str) -> Path:
    return _project_dir(project_id) / ("allowed_domains.conf" if kind == "domain" else "allowed_ips.conf")

def add_project(project_id: str, kind: str, entry: str) -> None:
    _append_line(_project_file(project_id, kind), entry)

def edit_project(project_id: str, kind: str, old: str, new: str) -> None:
    _replace_line(_project_file(project_id, kind), old, new)

def delete_project(project_id: str, kind: str, entry: str) -> None:
    _remove_line(_project_file(project_id, kind), entry)


# ---- baseline CRUD ----

def add_baseline(category: str, kind: str, entry: str) -> None:
    cf = next((c for c in baseline_category_files(kind) if c.name == category), None)
    if cf is None:
        raise ValueError(f"unknown category {category!r}")
    _append_line(cf.path, entry)

def edit_baseline(kind: str, old: str, new: str, old_category: str, new_category: str) -> None:
    if old_category == new_category:
        cf = next((c for c in baseline_category_files(kind) if c.name == old_category), None)
        if cf:
            _replace_line(cf.path, old, new)
    else:
        # move between files
        old_cf = next((c for c in baseline_category_files(kind) if c.name == old_category), None)
        if old_cf:
            _remove_line(old_cf.path, old)
        add_baseline(new_category, kind, new)

def delete_baseline(kind: str, category: str, entry: str) -> None:
    cf = next((c for c in baseline_category_files(kind) if c.name == category), None)
    if cf:
        _remove_line(cf.path, entry)
