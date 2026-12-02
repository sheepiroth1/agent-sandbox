"""Allowlist controller: baseline + per-project, sourced from the merge CLI.

The TUI does NOT re-parse or re-merge allowlist files. It runs
``egress/sing-box/scripts/merge-allowlists.py`` (a thin CLI over the shared
``allowlist_core``, the same module the gateway's ``controller.py`` uses) and
treats its JSON output as the single source of truth: the merged maps (union,
most-permissive) + the source-tagged original rules + coverage bounds. This
prevents TUI/CLI drift.

Form validation (normalize_domain / parse_port_spec / parse_ip_port_entry) still
imports the parsers from ``allowlist_core`` via ``reuse.py`` — that is
validation, not truth.

Write-back (add/edit/delete project + baseline rules, create category) is
line-oriented, preserves comments, and writes the ``.conf`` files directly; the
view is then refreshed by re-running the CLI.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .. import paths, reuse

normalize_domain = reuse.normalize_domain
parse_port_spec = reuse.parse_port_spec
parse_ip_port_entry = reuse.parse_ip_port_entry
format_port_spec = reuse.format_port_spec
read_entries = reuse.read_entries

MERGE_SCRIPT = reuse.REPO_ROOT / "egress" / "sing-box" / "scripts" / "merge-allowlists.py"


@dataclass
class Rule:
    source: str          # "baseline" | "project"
    kind: str            # "domain" | "ip"
    raw: str             # the original line
    host: str            # normalized host/domain or ip/cidr or @keyword
    ports: str           # formatted port spec, "" if none
    category: str = ""   # baseline .d category slug, or "" for catch-all / project


@dataclass
class CategoryFile:
    name: str
    path: Path
    kind: str


@dataclass
class Bound:
    members: list
    superset: Rule

    @property
    def id(self) -> str:
        return "|".join(sorted(f"{m.source}:{m.kind}:{m.host}:{m.ports}" for m in self.members))

    @property
    def is_multi(self) -> bool:
        return len(self.members) > 1


# ---- locations ----

def _baseline_dir() -> Path:
    return paths.singbox_dir() / "baseline-allowlist"


def _project_dir(project_id: str) -> Path:
    return paths.singbox_dir() / "project-allowlist" / project_id


# ---- run the merge CLI as the source of truth ----

def _run_merge_cli(project_id: str) -> dict:
    """Run merge-allowlists.py and return its JSON dict. Uses the same Python
    interpreter the TUI runs under (the venv, which has validators/idna)."""
    argv = [
        sys.executable, str(MERGE_SCRIPT),
        f"--baseline-dir={_baseline_dir()}",
        f"--project-dir={_project_dir(project_id)}",
        f"--project-id={project_id}",
        "--out=-",
    ]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=30)
    except Exception as exc:
        raise RuntimeError(f"failed to run merge-allowlists.py: {exc}") from exc
    if proc.returncode != 0:
        raise RuntimeError(f"merge-allowlists.py failed: {proc.stderr.strip()}")
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"merge-allowlists.py produced invalid JSON: {exc}") from exc


def _rules_from_json(data: dict) -> list[Rule]:
    return [
        Rule(source=r["source"], kind=r["kind"], raw=r["raw"],
             host=r["host"], ports=r["ports"], category=r.get("category", ""))
        for r in data.get("rules", [])
    ]


def merged_view(project_id: str) -> list[Rule]:
    """The source-tagged original rules (baseline + project) for this sandbox,
    from the merge CLI's JSON."""
    if not project_id:
        return []
    return _rules_from_json(_run_merge_cli(project_id))


def load_baseline() -> list[Rule]:
    """Baseline rules only (for the global tab). Runs the CLI with project_id
    empty -> project dir has no allowlist files -> only baseline rules return."""
    return [r for r in _rules_from_json(_run_merge_cli("")) if r.source == "baseline"]


def bounds_for(project_id: str) -> list[Bound]:
    """Coverage bound units (collapsable groups) from the merge CLI's JSON."""
    if not project_id:
        return []
    data = _run_merge_cli(project_id)
    rules = _rules_from_json(data)
    out = []
    for b in data.get("bounds", []):
        members = [rules[i] for i in b["member_indices"]]
        sup = rules[b["superset_index"]] if b["superset_index"] >= 0 else members[0]
        out.append(Bound(members=members, superset=sup))
    return out


def overlap_for(rule: Rule, all_rules: list[Rule]) -> str:
    """Overlap type(s) of `rule` vs the others: 'domain', 'port', 'ip', or '-'.
    Derived presentation logic over rules that came from the CLI (not truth)."""
    types = set()
    for other in all_rules:
        if other is rule or other.source == rule.source:
            continue
        if rule.kind != other.kind:
            continue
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


# ---- category files (for the global tab + CRUD target resolution) ----

def baseline_category_files(kind: str) -> list[CategoryFile]:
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


def _project_file(project_id: str, kind: str) -> Path:
    return _project_dir(project_id) / ("allowed_domains.conf" if kind == "domain" else "allowed_ips.conf")


def add_project(project_id: str, kind: str, entry: str) -> None:
    _append_line(_project_file(project_id, kind), entry)


def edit_project(project_id: str, kind: str, old: str, new: str) -> None:
    _replace_line(_project_file(project_id, kind), old, new)


def delete_project(project_id: str, kind: str, entry: str) -> None:
    _remove_line(_project_file(project_id, kind), entry)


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
        old_cf = next((c for c in baseline_category_files(kind) if c.name == old_category), None)
        if old_cf:
            _remove_line(old_cf.path, old)
        add_baseline(new_category, kind, new)


def delete_baseline(kind: str, category: str, entry: str) -> None:
    cf = next((c for c in baseline_category_files(kind) if c.name == category), None)
    if cf:
        _remove_line(cf.path, entry)
