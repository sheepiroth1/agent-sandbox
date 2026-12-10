"""Allowlist controller: baseline + per-project, sourced from merge_allowlist.

The TUI does NOT re-parse or re-merge allowlist files. It imports
``helper_scripts/merge_allowlist.py`` directly (the same module the gateway's
``controller.py`` uses via ``singbox_loader``) and calls ``merge`` /
``merged_to_json`` for its source-of-truth view: the merged maps (union,
most-permissive) + the source-tagged original rules + coverage bounds. No
subprocess, no CLI — so the TUI and gateway cannot drift.

Form validation (normalize_domain / parse_port_spec / parse_ip_port_entry) uses
the parsers from ``merge_allowlist`` via ``reuse.py`` — that is validation, not
truth.

Write-back (add/edit/delete project + baseline rules, create category) is
line-oriented, preserves comments, and writes the ``.conf`` files directly; the
view is then refreshed by re-merging.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from .. import paths, reuse

normalize_domain = reuse.normalize_domain
parse_port_spec = reuse.parse_port_spec
parse_ip_port_entry = reuse.parse_ip_port_entry
format_port_spec = reuse.format_port_spec
read_entries = reuse.read_entries


@dataclass
class Rule:
    source: str          # "baseline" | "project"
    kind: str            # "domain" | "ip"
    raw: str             # the original line
    host: str            # normalized host/domain or ip/cidr or @keyword
    ports: str           # formatted port spec, "" if none
    category: str = ""   # baseline .d category slug, or "" for catch-all / project
    protocol: str = ""   # "tcp", "udp", "tcp,udp"; "" = none given (allows nothing)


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
        return "|".join(sorted(f"{m.source}:{m.kind}:{m.host}:{m.ports}/{m.protocol}"
                               for m in self.members))

    @property
    def is_multi(self) -> bool:
        return len(self.members) > 1


# ---- locations ----

def _baseline_dir() -> Path:
    return paths.network_rules_dir() / "global_rules"


def _project_dir(project_id: str) -> Path:
    return paths.network_rules_dir() / "project_rules" / project_id


# ---- source of truth: merge_allowlist (direct import, no subprocess) ----

def _merge_json(project_id: str) -> dict:
    """Call merge_allowlist directly (same module the gateway uses) and return
    its JSON dict: merged maps + source-tagged rules + bounds."""
    result = reuse.merge_allowlist.merge(_baseline_dir(), _project_dir(project_id))
    return reuse.merge_allowlist.merged_to_json(result, project_id)


def _rules_from_json(data: dict) -> list[Rule]:
    return [
        Rule(source=r["source"], kind=r["kind"], raw=r["raw"],
             host=r["host"], ports=r["ports"], category=r.get("category", ""),
             protocol=r.get("protocol", ""))
        for r in data.get("rules", [])
    ]


def merged_view(project_id: str) -> list[Rule]:
    """The source-tagged original rules (baseline + project) for this sandbox,
    from the merge CLI's JSON."""
    if not project_id:
        return []
    return _rules_from_json(_merge_json(project_id))


def load_baseline() -> list[Rule]:
    """Baseline rules only (for the global tab). Runs the CLI with project_id
    empty -> project dir has no allowlist files -> only baseline rules return."""
    return [r for r in _rules_from_json(_merge_json("")) if r.source == "baseline"]


def bounds_for(project_id: str) -> list[Bound]:
    """Coverage bound units (collapsable groups) from the merge CLI's JSON."""
    if not project_id:
        return []
    data = _merge_json(project_id)
    rules = _rules_from_json(data)
    out = []
    for b in data.get("bounds", []):
        members = [rules[i] for i in b["member_indices"]]
        sup = rules[b["superset_index"]] if b["superset_index"] >= 0 else members[0]
        out.append(Bound(members=members, superset=sup))
    return out


def file_for(rule: Rule) -> str:
    """The .conf file basename a rule came from, for the FILE column (no path).
    Baseline catch-all -> the main file; baseline category -> ``<category>.conf``;
    project -> ``allowed_<kind>.conf``."""
    if rule.kind == "domain":
        main = "allowed_domains.conf"
    else:
        main = "allowed_ips.conf"
    if rule.source == "project":
        return main
    if rule.category:
        return f"{rule.category}.conf"
    return main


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
#
# Every change is checked with the gateway's own file loaders
# (merge_allowlist.load_domain_set / load_ip_port_map) on the would-be file
# content BEFORE anything is written, then written atomically. So the TUI can
# never save a file the gateway can't load. A file that is already broken
# (edited by hand) is reported by `load_error()` with its path and line, and
# `remove_line_at()` deletes that line.

_LOC = re.compile(r"^(?P<path>/[^:]+):(?P<line>\d+): (?P<msg>.*)$", re.S)


@dataclass
class FileError:
    path: Path
    line: int
    message: str
    text: str            # the offending line as written

    @property
    def short(self) -> str:
        """``~/agent-sandbox/network_rules/...conf:<line>`` — copy-pasteable
        from any working directory."""
        return f"{paths.shown(self.path)}:{self.line}"


def _kind_of(path: Path) -> str:
    return "domain" if "allowed_domains" in (path.name + path.parent.name) else "ip"


def _check_text(path: Path, text: str) -> None:
    """Raise ValueError('<path>:<line>: <msg>') if the gateway couldn't load
    `text` as the content of `path`."""
    import logging
    import tempfile
    with tempfile.TemporaryDirectory(prefix="tui-rules-") as d:
        tmp = Path(d) / path.name
        tmp.write_text(text, encoding="utf-8")
        logging.disable(logging.WARNING)
        try:
            if _kind_of(path) == "domain":
                reuse.merge_allowlist.load_domain_set(tmp)
            else:
                reuse.merge_allowlist.load_ip_port_map(tmp)
        except ValueError as e:
            raise ValueError(str(e).replace(str(tmp), str(path))) from None
        finally:
            logging.disable(logging.NOTSET)


def _write_all(changes: dict[Path, str]) -> None:
    """Check every new file content first; write only if all are loadable."""
    for path, text in changes.items():
        try:
            _check_text(path, text)
        except ValueError as e:
            fe = parse_error(str(e))
            old = path.read_text(encoding="utf-8") if path.is_file() else ""
            if fe and fe.text and fe.text in old.splitlines():
                raise ValueError(f"{fe.short} is already invalid ({fe.message}) — "
                                 f"fix or delete that line first") from None
            raise ValueError(fe.message if fe else str(e)) from None
    for path, text in changes.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.tui-tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)


def _read(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines() if path.is_file() else []


def _text(lines: list[str]) -> str:
    return "\n".join(lines) + ("\n" if lines else "")


def _with_line(path: Path, line: str) -> str:
    lines = _read(path)
    if any(l.strip() == line.strip() for l in lines):
        raise ValueError(f"{line} is already in {paths.shown(path)}")
    return _text(lines + [line])


def _without_line(path: Path, line: str) -> str:
    return _text([l for l in _read(path) if l.strip() != line.strip()])


def _replaced(path: Path, old: str, new: str) -> str:
    lines = _read(path)
    if not any(l.strip() == old.strip() for l in lines):
        raise ValueError(f"{old} is no longer in {paths.shown(path)} (reload)")
    return _text([new if l.strip() == old.strip() else l for l in lines])


def parse_error(message: str) -> FileError | None:
    """'<path>:<line>: <msg>' (the gateway loaders' format) -> FileError."""
    m = _LOC.match(message.strip())
    if not m:
        return None
    path, line = Path(m["path"]), int(m["line"])
    lines = _read(path)
    text = lines[line - 1].strip() if 0 < line <= len(lines) else ""
    return FileError(path=path, line=line, message=m["msg"].strip(), text=text)


def load_error(project_id: str = "") -> FileError | None:
    """The first file the gateway can't load (baseline, + project if given)."""
    try:
        _merge_json(project_id)
    except ValueError as e:
        return parse_error(str(e)) or FileError(Path("?"), 0, str(e), "")
    return None


def remove_line_at(path: Path, line: int, expected: str) -> None:
    """Delete line `line` (1-based) of `path` if it still reads `expected`."""
    lines = _read(path)
    if not (0 < line <= len(lines)) or lines[line - 1].strip() != expected.strip():
        raise ValueError(f"{paths.shown(path)}:{line} changed on disk — reload")
    del lines[line - 1]
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tui-tmp")
    tmp.write_text(_text(lines), encoding="utf-8")
    os.replace(tmp, path)


def _project_file(project_id: str, kind: str) -> Path:
    return _project_dir(project_id) / ("allowed_domains.conf" if kind == "domain" else "allowed_ips.conf")


def add_project(project_id: str, kind: str, entry: str) -> None:
    f = _project_file(project_id, kind)
    _write_all({f: _with_line(f, entry)})


def edit_project(project_id: str, old_kind: str, old: str, new: str, new_kind: str | None = None) -> None:
    """Replace `old` with `new`; if the type changed, move it to the other file."""
    new_kind = new_kind or old_kind
    src, dst = _project_file(project_id, old_kind), _project_file(project_id, new_kind)
    if src == dst:
        _write_all({src: _replaced(src, old, new)})
    else:
        _replaced(src, old, old)  # raises if `old` vanished
        _write_all({src: _without_line(src, old), dst: _with_line(dst, new)})


def delete_project(project_id: str, kind: str, entry: str) -> None:
    f = _project_file(project_id, kind)
    _write_all({f: _without_line(f, entry)})


def _category_file(category: str, kind: str) -> Path:
    cf = next((c for c in baseline_category_files(kind) if c.name == category), None)
    if cf is None:
        raise ValueError(f"unknown category {category!r}")
    return cf.path


def add_baseline(category: str, kind: str, entry: str) -> None:
    f = _category_file(category, kind)
    _write_all({f: _with_line(f, entry)})


def edit_baseline(kind: str, old: str, new: str, old_category: str, new_category: str,
                  new_kind: str | None = None) -> None:
    """Replace `old` with `new`. If the category or the type changed, the rule
    moves to the right file (an ip rule always lands in allowed_ips*)."""
    new_kind = new_kind or kind
    src, dst = _category_file(old_category, kind), _category_file(new_category, new_kind)
    if src == dst:
        _write_all({src: _replaced(src, old, new)})
    else:
        _replaced(src, old, old)
        _write_all({src: _without_line(src, old), dst: _with_line(dst, new)})


def delete_baseline(kind: str, category: str, entry: str) -> None:
    f = _category_file(category, kind)
    _write_all({f: _without_line(f, entry)})
