# TUI — Implemented Design Spec (base for the Go + Bubble Tea port)

This document maps the **actually-implemented** Python/Textual TUI under
`tui/`, end to end, as a precise base for reimplementation in **Go + Bubble Tea
(+ lipgloss / bubbles)**. It is derived by reading the live source, so where it
disagrees with older mockups or with `design.md`, **this document is correct**
about what the code does today. `tui-design/design.md` is retained as the
narrative rationale/pitfalls log and is referenced here where useful.

The port is **design-only for now** — no Go code is written in this pass.

---

## 0. How to read this doc

- Sections 1–9 are the **data layer** (models + operations). This is the part
  that must be reproduced most faithfully; the allowlist bound-grouping
  (§2) is the single highest-risk area for behavioural drift.
- Sections 10–22 are the **UI layer** (layout, widgets, key bindings, colors,
  async behaviour, clipboard/handover).
- Sections 23–25 are **porting notes**: a module→package map, a Bubble Tea
  component/strategy mapping, and the known issues to fix (notably the scroll
  bug that is currently ignored).

Path convention: repo root = `~/agent-sandbox`. TUI package = `tui/tui/`.
Controllers = `tui/tui/controllers/`. Screens = `tui/tui/screens/`. Widgets =
`tui/tui/widgets/`.

---

## 1. Architecture — module map

| Python module | Role | Go package candidate |
|---|---|---|
| `tui/__main__.py` | argparse `--no-color`, run app, exit-42 handover relay | `cmd/agent-sandbox/main.go` |
| `tui/app.py` | App shell, global bindings, keybar, arrow-nav dispatch, async refresh, sandbox actions, overlay wiring | `internal/app` (tea.Model root) |
| `tui/state.py` | Profile cache (`sandboxes.json`), `handover.sh`, exit code 42 | `internal/state` |
| `tui/paths.py` | Resolves env keys → dirs | `internal/paths` |
| `tui/reuse.py` | **Bridge** to repo Python scripts (`merge_allowlist`, `project_image`, `agent_sandbox_start`) via `importlib` | see §9 — port or shell out |
| `tui/clipboard.py` | `clip.exe` / xclip / xsel / wl-copy / pbcopy | `internal/clipboard` |
| `tui/textutil.py` | wrap / fit_columns | `internal/ui/textutil` |
| `tui/sorting.py` | reusable multi-col `SortEngine` (exists, **not wired**) | `internal/ui/sort` |
| `tui/widgets/keybar.py` | two-segment bottom hint bar | `internal/ui/keybar` |
| `tui/widgets/navigable_table.py` | `NavigableDataTable` edge-arrow hand-off | (subsumed into each table's Model) |
| `tui/screens/main_layout.py` | `SandboxList` + `RightPane` | `internal/ui/sandboxlist`, `internal/ui/rightpane` |
| `tui/screens/network_rule_per_project.py` | per-project rules table (bounds) | `internal/ui/rulesproject` |
| `tui/screens/network_rule_global.py` | global rules table | `internal/ui/rulesglobal` |
| `tui/screens/build_images.py` | build/images table + log + confirm | `internal/ui/build` |
| `tui/screens/mounts.py` | mounts table | `internal/ui/mounts` |
| `tui/screens/network_log.py` | **placeholder** (stub) | `internal/ui/netlog` (stub) |
| `tui/screens/sandbox_info.py` | read-only info modal | `internal/ui/sandboxinfo` |
| `tui/screens/create_sandbox.py` | create-sandbox modal form | `internal/ui/createsandbox` |
| `tui/screens/overlays.py` | search/command/help popups | `internal/ui/overlays` |
| `controllers/allowlist.py` | allowlist adapter (Rule, Bound, CRUD) | `internal/allowlist` |
| `controllers/sandbox.py` | sandbox rows, start/stop/exec/remove/info | `internal/sandbox` |
| `controllers/admin.py` | `:command` parser + runner | `internal/admin` |
| `controllers/images.py` | image inventory + build argv | `internal/images` |
| `controllers/mounts.py` | mount list for a profile | `internal/mounts` |
| `controllers/logs.py` | **stub** (`tail_gateway` → `[]`) | `internal/logs` (stub) |

The Textual dependency tree is: **App owns screens; screens own widgets;
widgets call controllers; controllers call `state`/`paths`/`reuse` + podman.**
In Bubble Tea the tree collapses into one root `tea.Model` with a focus-stack
and modal-overlay stack (see §24).

---

## 2. Allowlist — bound-grouping semantics (PORT THIS FIRST, MOST CRITICAL)

### 2.1 Source of truth

`tui/controllers/allowlist.py` is a **thin adapter**. The real logic lives in
`helper_scripts/merge_allowlist.py`, loaded by `tui/reuse.py` via `importlib`
(no subprocess). The TUI calls:

```
reuse.merge_allowlist.merge(baseline_dir, project_dir)
reuse.merge_allowlist.merged_to_json(result, project_id)
```

and consumes the `rules` + `bounds` arrays from the returned JSON dict.

> **Port decision required (see §9):** either (a) reimplement
> `merge_allowlist` in Go exactly, or (b) ship a tiny Python wrapper and shell
> out to it. The grouping predicates below must match either way.

### 2.2 `Rule`

```python
@dataclass
class Rule:
    source: str          # "baseline" | "project"
    kind: str            # "domain" | "ip"
    raw: str             # original line (host:ports / ip:ports / @keyword:ports)
    host: str            # normalized: domain-as-written, OR "*.domain" (suffix),
                         #   OR IP/CIDR string, OR "@keyword"
    ports: str           # formatted port spec ("443", "80,443", "8000-8010"); "" = none
    category: str = ""   # baseline .d category slug; "" for catch-all / project
```

`ports` is the **formatted** (range-collapsed) string, not a set. `host` for a
suffix wildcard keeps the `*.` prefix.

### 2.3 `Bound` (TUI-facing form)

```python
@dataclass
class Bound:
    members: list[Rule]
    superset: Rule
    @property
    def id(self) -> str:        # stable key: "|".join(sorted("src:kind:host:ports"))
    @property
    def is_multi(self) -> bool: # len(members) > 1
```

`merge_allowlist`'s canonical `Bound` also carries `superset_index` and
`member_indices`; the TUI strips those when rebuilding from JSON.

### 2.4 Parsing a line (`_parse_rule_line`)

Precedence for one allowlist line `value`:

1. **`@keyword`** (`@container-host`, `@wsl-host`): if `value == k` or
   `value.startswith(k+":")` → `Rule(source, "ip", raw, keyword, ports, cat)`.
   Ports from the part after `:`; `""` if unparseable. `host` keeps the literal
   keyword.
2. **Domain**: `name, sep, port_spec = value.partition(":")`; try
   `normalize_domain(name)`; on success `host = f"*.{domain}"` if suffix-kind
   else `domain`; `ports = format_port_spec(parse_port_spec(port_spec))` if
   `sep` else `""`. → `Rule(source, "domain", ...)`.
3. **IP/CIDR**: try `parse_ip_port_entry(value)`; `host = str(network)`,
   `ports = format_port_spec(pset)` if pset else `""`. → `Rule(source, "ip", ...)`.
4. Otherwise → `None` (silently skipped). Portless lines also skipped.

### 2.5 `normalize_domain(value)` → `(kind, domain)`

- strip, lower, `rstrip(".")`.
- Reject bare `"*"` (ValueError). Reject `*` not as a `*.` prefix (ValueError
  "Unsupported wildcard syntax").
- `domain = value[2:] if wildcard else value`. Empty → ValueError.
- IDNA-encode (`idna.encode`, fallback `str.encode("idna")`). Length > 253 →
  ValueError.
- Validate label format via `validators.domain` (fallback regex: each label
  `[a-z0-9](?:[a-z0-9-]*[a-z0-9])?`, ≤63 chars, total ≤253).
- Returns `("suffix" if wildcard else "exact", domain)`. The domain returned
  is **without** the `*.`.

### 2.6 `parse_port_spec(spec)` → `sorted(set(ports))` as list[int]

- Split on `,`; each part stripped.
- Range `"low-high"` → `range(low, high+1)`; both `1..65535`, `low <= high`.
- Single → `int(part)`, `1..65535`.
- Returns `sorted(set(...))`. **(Returns a list, not a frozenset — convert to
  set before `isdisjoint`.)**

### 2.7 `format_port_spec(ports)` → compact string

Empty → `""`. Sort, collapse consecutive runs into `"start-end"` (single if
equal), join with `,`.

### 2.8 `parse_ip_port_entry(value)` → `(network_str, ports_or_None)`

Handles: bracketed IPv6 `[...]:ports`; bare IPv6 (≥2 colons → try as
`ip_address` then `ip_network`); bare IPv4/CIDR (0 colons →
`ip_network(strict=False)`); `addr:port_spec` (split on **last** colon; the
port part validated by checking `int(port_spec.replace(",","").replace("-",""))`,
retries whole value as a bare network on failure). Final:
`ipaddress.ip_network(addr_str, strict=False)`; returns `(str(network),
parse_port_spec(...) or None)`.

### 2.9 Host-overlap — THE grouping predicate (`_host_overlap`)

Returns `False` if `a.kind != b.kind` (domains never group with IPs).

**Domain branch:**
- `a.host == b.host` → group iff `_port_overlap(a, b)`.
- Wildcard suffix coverage, checked both directions `(x,y) in ((a,b),(b,a))`:
  if `x.host` starts with `*.`, `base = x.host[1:]` (e.g. `.github.com`).
  Group iff `base` truthy **and** `y.host.endswith(base)` **and**
  `y.host != base[1:]`. The last clause means the wildcard's own bare domain
  (`github.com` when `x.host == "*.github.com"`) is **NOT** covered — only
  strict subdomains (`api.github.com`) or the wildcard itself. Then still
  requires `_port_overlap`.
- Otherwise no overlap.

So `*.docker.com` covers `production.cloudflare.docker.com` (ends with
`.docker.com`); `*.amazontrust.com` does **not** group with the bare
`amazontrust.com` exact rule.

**IP/CIDR / `@keyword` branch:**
- Either host starts with `@` → group iff `a.host == b.host` AND `_port_overlap`.
- Else parse both as `ipaddress.ip_network(strict=False)`; group iff
  `na.overlaps(nb)` AND `_port_overlap`.
- Parse failure → fall back to `a.host == b.host` AND `_port_overlap`.

### 2.10 Port-overlap (`_port_overlap`)

- **Empty ports on either side = "all ports"** → overlaps anything (`True`).
- Else `parse_port_spec` both, `not pa.isdisjoint(pb)`. Disjoint ports (same
  host, `:443` vs `:80`) → `False` → not grouped.
- Parse error → `True` (conservative).

### 2.11 Bound grouping algorithm (`coverage_bounds`) — union-find

1. `n = len(rules)`; union-find over indices.
2. For every pair `(i, j)`, `i < j`: if `_host_overlap(rules[i], rules[j])`,
   `union(i, j)`.
3. Group by `find(i)`.
4. For each group: `members = [rules[i] for i in idxs]`; superset =
   `min(range(len(members)), key=lambda k: _permissiveness(members[k]))` — the
   **most permissive** member.
5. `Bound(members, superset, superset_index, member_indices=list(idxs))`.

### 2.12 Superset / permissiveness (`_permissiveness`) — lower = more permissive

Tuple `(host_key, ports_key, src_key)`, lexicographic min wins.

- **Domain**: `host_key = (wild, labels)`; `wild = 0` if `*.X` else `1`;
  `labels = base.count(".") + 1`. Wildcard beats exact; fewer labels (broader)
  beats more.
- **`@keyword`**: `host_key = (0, 0)`.
- **IP/CIDR**: `host_key = (prefixlen,)`. Smaller prefix = broader.
- `ports_key = (0 if not r.ports else 1, -nports)`. Empty ports (`0`) beats
  non-empty; among non-empty, more ports (`-nports` smaller) wins.
- `src_key = 0 if source == "baseline" else 1`. Baseline wins ties.

### 2.13 Public adapter functions (`controllers/allowlist.py`)

- `merged_view(project_id)` → full source-tagged rule list (baseline + project).
  Empty if no project_id.
- `load_baseline()` → `merged_view("")` filtered to `source == "baseline"`.
- `bounds_for(project_id)` → `list[Bound]` rebuilt from JSON
  (`members = [rules[i] for i in b["member_indices"]]`,
  `superset = rules[b["superset_index"]] if >=0 else members[0]`). Empty if no
  project_id.
- `file_for(rule)` → FILE column:
  - `main = "allowed_domains.conf" if kind=="domain" else "allowed_ips.conf"`.
  - `source == "project"` → `main`.
  - `rule.category` (baseline .d slug) → `f"{category}.conf"`.
  - else (baseline catch-all) → `main`.
- `overlap_for(rule, all_rules)` → presentation-only comma-joined sorted label
  (`"domain"`, `"port"`, `"ip"`, or `"-"`). Cross-source only. **Simpler than
  `_host_overlap`** — does not exclude the `y.host == base[1:]` case and does
  not check port overlap for the suffix case. Display logic only, not truth.
- `baseline_category_files(kind)` → `list[CategoryFile(name, path, kind)]`:
  the main file (if it exists) + one per `*.conf` in the `.d/` dir (sorted).
- `create_category(name)` → slugify
  (`re.sub(r"[^a-z0-9._-]", "-", name.lower()).strip("-")`, refuse empty);
  creates **both** `allowed_domains.d/<slug>.conf` and
  `allowed_ips.d/<slug>.conf` (mkdir parents), each seeded with a comment
  header; refuses if either exists; returns the domains path.

### 2.14 Write-back (line-oriented, preserves comments)

- `_append_line(path, line)`: mkdir parents; ensure trailing newline; append
  `line + "\n"`.
- `_remove_line(path, line)`: splitlines; drop `l.strip() == line.strip()`;
  rejoin.
- `_replace_line(path, old, new)`: splitlines; replace where `l.strip() ==
  old.strip()` with `new`.
- Project file: `<project_dir>/allowed_{domains,ips}.conf`.
  `add_project(pid, kind, entry)` / `edit_project(pid, kind, old, new)` /
  `delete_project(pid, kind, entry)`: append/replace/remove in the project file.
- `add_baseline(category, kind, entry)`: find `CategoryFile` with
  `name == category`; append; ValueError if category unknown.
- `edit_baseline(kind, old, new, old_cat, new_cat)`: same category → replace in
  that file; else remove from old then `add_baseline(new_cat, kind, new)`.
- `delete_baseline(kind, category, entry)`: find file, remove line.

### 2.15 Disk locations

- Baseline dir: `paths.network_rules_dir() / "global_rules"`.
  - `allowed_domains.conf`, `allowed_ips.conf` (catch-all)
  - `allowed_domains.d/*.conf`, `allowed_ips.d/*.conf` (categories)
- Project dir: `paths.network_rules_dir() / "project_rules" / <project_id>`.
  - `allowed_{domains,ips}.conf`
- `NETWORK_RULES_DIR` comes from `paths.env()`.

### 2.16 What the TUI edits vs. what is read-only

- **Per-project table**: add/edit/delete operate on the **project** file only.
  Selecting a `baseline` row and pressing `e`/`d` shows
  `"baseline rows are edited in the Network Rules (Global) tab"`.
- **Global table**: add/edit/delete operate on baseline files (main or
  category `.d/` file chosen by category).

---

## 3. Sandbox controller (`controllers/sandbox.py`)

### Constants
```python
RUNNING = "running"   # glyph ▶
STOPPED = "stopped"   # glyph ■
CREATING = "creating" # glyph ◐ (defined but never set from podman)
NONE = "none"         # no container → treated as stopped, glyph ■
```

### `SandboxRow`
```python
@dataclass
class SandboxRow:
    profile: state.Profile
    status: str = NONE
    container: str = ""
```

### `list_rows()` vs `list_rows_fast()` (the perf-critical difference)
- `list_rows()`: for each profile runs `podman ps -a --format
  "{{.Names}}\t{{.State}}"` **once per profile (N calls)**; matches container by
  prefix.
- `list_rows_fast()`: runs `podman ps -a --format "{{.Names}}\t{{.State}}"`
  **once total**, builds `dict[name -> (name, state)]`, then for each profile
  finds the first container name starting with the prefix. **This is what the
  2s background poll uses.**

Container prefix: `f"{project_name}-{harness}-"` (matches
`agent_sandbox_start.py`'s `f"{project_name}-{harness}-{instance}"`). Status:
`RUNNING` if matched container state is `"running"`, else `STOPPED` if found,
else `NONE`.

### Operations
- `start_argv(prof)` → `["python3", START_SCRIPT, "--harness", prof.harness]`
  + `"--ipv6"` if `prof.flags["ipv6"]` + `"--bypass-egress"` if
  `prof.flags["bypass_egress"]`. `START_SCRIPT = REPO_ROOT / "agent_sandbox_start.py"`.
- `start(prof)` → `state.update_last_started(prof.id)` +
  `state.write_handover(start_argv(prof), prof.project_path)`. Does not exec;
  writes `handover.sh`, caller exits 42.
- `exec_argv(prof)` → `["podman", "exec", "-it", name, "sh"]` or `None`.
- `stop(prof)` → `(bool, str)`: `podman stop <name>` (timeout 30).
- `remove(prof)` → `(bool, str)`: stop (best-effort) + `podman rm -f` +
  `state.remove(prof.id)`.
- `info(prof)` → dict: always `profile, container, status, image="", instance="",
  ip="", net="", secrets="", sessions="", trust=""`; if container exists runs
  `podman inspect --format "{{.ImageName}}|{{.NetworkSettings.Networks}}"` →
  sets `image`, `net`. Other keys left empty here.

---

## 4. Admin controller (`controllers/admin.py`)

Script paths:
```python
BUILD_SCRIPT  = REPO_ROOT / "image_build" / "build_sandbox_image.py"
START_GATEWAY = REPO_ROOT / "egress" / "gateway" / "start_gateway.py"
STOP_GATEWAY  = REPO_ROOT / "egress" / "gateway" / "stop_gateway.sh"
GC_INSTANCES  = REPO_ROOT / "egress" / "gc_instances.py"
```

`AdminCmd(argv, confirm, description, stream)`. `parse(line)` strips a leading
`:`; `cmd = parts[0]`, `args = parts[1:]`; returns `AdminCmd | None`.

| Command | argv | confirm | stream |
|---|---|---|---|
| `build sandbox-base` | `python3 BUILD_SCRIPT --sandbox-base` | F | **T** |
| `build harness <name>` | `python3 BUILD_SCRIPT --harness <name>` | F | **T** |
| `build project <id>` | `python3 BUILD_SCRIPT --harness pi --project <id>` | F | **T** |
| `gateway start` | `python3 START_GATEWAY` | F | F |
| `gateway stop` | `sh STOP_GATEWAY` | T | F |
| `gateway restart` | `sh -c "STOP && python3 START"` | T | F |
| `gc_instances` | `python3 GC_INSTANCES` | T | F |
| `image prune` | `podman image prune -f` | T | F |
| `status` | `true` | F | F |

Only the `build` family sets `stream=True` (→ build-log popup). `gateway
stop`/`restart`/`gc_instances`/`image prune` require confirmation.

`run(cmd)` → `subprocess.run(argv, capture, timeout=60)` →
`(rc==0, (stdout+stderr).strip())`.

---

## 5. Images controller (`controllers/images.py`)

```python
SANDBOX_BASE = "localhost/sandbox-base:latest"
GATEWAY      = "localhost/egress-gateway:latest"
```

`ImageRow(name, state, size, built, section, harness="")`.
- `state`: `"current" | "stale" | "missing"`.
- `section`: `"compulsory" | "project"`.
- `built`: `s[:10]` of RFC3339.

- `list_harnesses()` → sorted subdirs of `paths.harness_layer_dir()` containing
  a `Containerfile`.
- `inventory()` → compulsory section (`sandbox-base`, each
  `localhost/<h>:latest`, `gateway`) via `podman image exists` /
  `podman inspect --format {{.Size}}` / `{{.Created}}`; then project section per
  harness via `podman image ls --format "{{.Repository}}:{{.Tag}}\t{{.Size}}\t{{.Created}}" localhost/<h>`.
- `cascade_affected(ref)` → children invalidated: `SANDBOX_BASE` → all harness
  `:latest` + all project refs; harness image → its project refs; else `[]`.
- `build_argv(ref, rebuild)` → `python3 BUILD_SCRIPT` + flags; `--rebuild` if
  requested; `None` for gateway (built via `egress/build.sh`) or unrecognized.

---

## 6. Mounts controller (`controllers/mounts.py`)

```python
@dataclass
class Mount:
    container: str   # container-side path
    host: str        # host path; "-> /harness-store/<name>" for links; "device" for /dev/net/tun
    mode: str        # "ro" | "rw" | "-"
    type: str        # "bind" | "link" | "dev"
    persist: bool    # True = persisted on host (* marker)
```

`mounts_for(profile)` replicates `agent_sandbox_start.py`'s mount logic without
running it. Inputs: `harness, id, project_path, project_name,
flags["bypass_egress"]`. Produces (in order):

1. `~` → `project_mounts_dir()/pid/home` (rw, bind, persist)
2. `~/<proj_name>` → `project_path` (rw, bind, persist)
3. `~/<proj_name>/.pi` → `<harness_agent_dir>/.pi` (rw, bind, persist)
4. each entry in `<harness>/agent/` (sorted, excluding `NOT_RO`) →
   `<CONTAINER_AGENT_DIR>/<entry>` (ro, bind, persist)
5. `<CONTAINER_AGENT_DIR>/auth.json` → `<harness>/agent/auth.json` (rw, bind, persist)
6. `<CONTAINER_AGENT_DIR>/sessions` → `<harness>/sessions` (rw, bind, persist)
7. `<CONTAINER_AGENT_DIR>/trust.json` → `<harness>/trust.json` (rw, bind, persist)
8. persist symlinks from `<harness>/persist.conf` → container path,
   host `"-> /harness-store/<name>"` (rw, link, persist)
9. gateway mounts (only if `bypass_egress` NOT set):
   `/etc/wireguard/wg0.conf` → `gateway_dir()/instances/<instance>/wg0.conf`
   (ro, bind, not persist); `/dev/net/tun` → `"device"` (mode `-`, type `dev`,
   not persist)

`_persist_entries(harness)` parses `<AGENT_SANDBOX_ROOT>/<harness>/persist.conf`
(skip blank/`#`, split on whitespace, `parts[0].rstrip("/")`,
`parts[1].rstrip("/")`).

---

## 7. Logs controller (`controllers/logs.py`) — STUB

```python
@dataclass
class LogEntry:
    date: str = ""; host: str = ""; port: str = ""; hits: int = 0; status: str = ""
```
`tail_gateway(n=500)` → `[]` (stub; gateway has no structured log yet). The Go
port should mirror the stub shape and leave the model in place.

---

## 8. State (`state.py`)

```python
CONFIG_DIR        = XDG_CONFIG_HOME or ~/.config  / "agent-sandbox"
CACHE_FILE        = CONFIG_DIR / "sandboxes.json"
HANDOVER_FILE     = CONFIG_DIR / "handover.sh"
HANDOVER_EXIT_CODE = 42
```

```python
@dataclass
class Profile:
    id: str
    project_path: str
    project_name: str
    harness: str
    flags: dict          # {"ipv6": bool, "bypass_egress": bool}
    created: str = ""
    last_started: str = ""
    notes: str = ""
```

- `load()` → `list[Profile]` from `{"version":1,"sandboxes":[...]}`; `[]` on
  missing/corrupt.
- `save(profiles)` → pretty JSON + trailing newline.
- `register(project_path, harness, flags=None)` → `Profile`: uses
  `reuse.project_identity(Path)`; if id exists, update in place; else create
  with `created=now` (`%Y-%m-%dT%H:%M:%S%z`). Save.
- `update_last_started(pid)`, `remove(pid)`.
- `write_handover(argv, cwd)` → write `handover.sh` = `cd '<cwd>' && exec
  <argv...>` (shlex-quoted), `chmod 0700`. Caller exits 42; the wrapper runs
  it in the foreground then relaunches the TUI.

`project_identity` comes from `helper_scripts/project_image.py` (via `reuse`).

---

## 9. Paths + reuse bridge (`paths.py`, `reuse.py`)

`paths.env()` → dict from `agent_sandbox_start.load_paths_env()` (reads a
`paths.env` file). Resolved dirs:

| Function | Env key |
|---|---|
| `agent_sandbox_root()` | `AGENT_SANDBOX_ROOT` |
| `project_mounts_dir()` | `PROJECT_MOUNTS_DIR` |
| `harness_layer_dir()` | `HARNESS_LAYER_DIR` |
| `singbox_dir()` | `SINGBOX_DIR` |
| `network_rules_dir()` | `NETWORK_RULES_DIR` |
| `gateway_dir()` | `GATEWAY_DIR` |
| `image_build_dir()` | `IMAGE_BUILD_DIR` |

`reuse.py` is the **bridge** to repo Python scripts, loaded at import time via
`importlib` (registers in `sys.modules` before `exec_module` so dataclasses
resolve under Python 3.14):

- `helper_scripts/project_image.py` → `project_identity`, `containerfile`,
  `expected_image`, `repository`, `image_id_of`.
- `agent_sandbox_start.py` → `inside_sandbox_dir`, `load_paths_env`,
  `AGENT_DIR_NOT_READ_ONLY`, `CONTAINER_AGENT_DIR`.
- `helper_scripts/merge_allowlist.py` → `normalize_domain`, `parse_port_spec`,
  `parse_ip_port_entry`, `format_port_spec`, `read_entries`, `load_domain_set`,
  `detect_domain_conflicts`/`detect_ip_conflicts` (both = `detect_conflicts`),
  and the `merge`/`merged_to_json` entry points.

### Port decision (critical)

The TUI's allowlist truth comes entirely from `merge_allowlist.merge()` +
`merged_to_json()`. Two options for the Go port:

- **(a) Reimplement in Go** — port `read_lines`, `normalize_domain`,
  `parse_port_spec`, `parse_ip_port_entry`, `format_port_spec`, the dir loaders
  (union of port sets), `normalize_ip_entries` (collapse CIDRs by identical
  port set), `detect_conflicts`, `load_rules_with_source`, and the bound
  grouping (`_host_overlap`, `_port_overlap`, `_permissiveness`, union-find
  `coverage_bounds`). **Port the `*.X` suffix rule (`y.host != base[1:]`) and
  superset selection tests first** — they are the easiest places to drift.
- **(b) Shell out** to a tiny Python wrapper that calls `merge`/`merged_to_json`
  and prints JSON. Lower risk, adds a Python runtime dependency.

`project_identity` (used by state register + mounts) is similarly either
reimplemented or shelled out.

---

## 10. App shell + top-level layout

Three vertical bands: **top bar** (1 line), **tab area** (fills), **bottom
keybar** (1 line, docked).

```
+------------------------------------------------------------------------+
| Agent Sandbox                                    gateway: running       |  top bar
+------------------------------------------------------------------------+
| [Sandboxes]   [Network Rules (Global)]   [Build & Images]              |  top tab bar (L0)
+--------------------------+---------------------------------------------+
| >  PROJECT        HARNESS |  Network Log  Network Rules  Mounts         |  right-pane sub-tabs
|    ...            ...     |  <active sub-tab content>                   |
+--------------------------+---------------------------------------------+
| enter:start  x:stop ...        ctrl-c:exit  /:search  ::cmd  esc:back  |  keybar
+------------------------------------------------------------------------+
```

- Top bar: `Static("[b]Agent Sandbox[/b]")` (left, 1fr) + `Static("gateway: …")`
  (right, auto). Gateway classes: `$success` (green) running, `$error` (red)
  stopped, `grey` unknown.
- Top tabs (`TabbedContent id="top-tabs"`): `Sandboxes` (`tab-sandboxes` →
  `MainLayout`), `Network Rules (Global)` (`tab-global` → `GlobalRulesScreen`),
  `Build & Images` (`tab-build` → `BuildImagesScreen`).
- `MainLayout` = `Horizontal` of `SandboxList` (width 50) + `RightPane` (1fr).
- `RightPane` = `TabbedContent` of `Network Log` (`tab-netlog`, default),
  `Network Rules` (`tab-rules`), `Mounts` (`tab-mounts`).

### App-level key handling (`app.on_key`)
- Modal open (`isinstance(self.screen, ModalScreen)`) → bail.
- Focus on an `Input` → don't intercept `/` or `:`.
- `ch == "/"` → push `SearchOverlay(on_submit=_handle_search)`.
- `ch == ":"` → push `CommandOverlay(on_submit=_run_admin_command)`.
- `down` while top-tab bar focused → focus active tab's primary table on row 0.
- `up`/`down` while right-pane sub-tab bar focused → `down` enters active
  sub-tab's table (row 0); `up` returns to the top tab bar.

### App bindings (global)
```
enter→start   x→stop   e→exec   D→remove   i→info   n→new
r→refresh   ?→help   escape→back   ctrl+c→quit
```
> `enter` on the sandbox DataTable is consumed by row-select, so `action_start`
> is actually reached via `on_data_table_row_selected` (see §12).

---

## 11. Bottom keybar (`widgets/keybar.py`)

One line, `dock: bottom`, height 1. Left segment (`#kb-left`, 1fr) is
contextual via `set_left(text)`; right segment (`#kb-right`, auto, grey) is the
fixed common string:
```
ctrl-c:exit  /:search  ::cmd  esc:back
```
`?:help` is **not** advertised (but `?` still opens help).

### Contextual left hints (set in `app._update_keybar_for_focus`)
| Focus / tab | Left hint |
|---|---|
| Sandbox list | `enter:start  x:stop  e:exec  D:remove  i:info  n:new  r:refresh` |
| Right pane — Network Rules | `a:add  e:edit  d:delete  space:toggle  A:toggle all` |
| Right pane — Mounts / Network Log | `/:filter  esc:back` |
| Network Rules (Global) | *(empty)* |
| Build & Images | `b:build  r:rebuild  R:rebuild-all  l:log` |

Swaps on `watch_focused`, `TabActivated` (top or right-pane).

---

## 12. Sandbox list (`screens/main_layout.py` → `SandboxList`)

`NavigableDataTable(id="sandbox-table", cursor_type="row")`, columns:
**icon(1)** | **PROJECT(dynamic)** | **HARNESS(dynamic)**.

- Icon + row color carry status (whole row is one color):
  - `▶` green = running
  - `◐` yellow = creating
  - `■` red = stopped / none
- Widths computed from panel content width so the table never scrolls
  horizontally; long names wrap onto extra lines (`textwrap.wrap`,
  `break_long_words`, `break_on_hyphens`). Row `height = max(len(proj_lines),
  len(harn_lines), 1)`.
- `_widths`: `harness_w = max(content max, ..., avail//3)` (don't starve
  project); `project_w = avail - icon - harness - 3*2 (cell padding)`.
- Empty state: row `""`, `[dim]no sandboxes — press n[/dim]`, `""`.
- `on_resize` → re-render.
- `enter` on a row → `on_data_table_row_selected` → `app.action_start()` (the
  App's `enter` binding is shadowed by DataTable row-select).
- Edge arrows (via `NavigableDataTable` callbacks): `on_up → _focus_top_tabs`,
  `on_right → _focus_right_pane`. (Down at last row stays; left/right always
  hand outward since row-cursor tables have no horizontal movement.)

`selected()` → `SandboxRow | None` by `cursor_row` into the cached `_rows`.

---

## 13. Right pane + sub-tab bar (`RightPane`)

`RightPane(TabbedContent)`, first tab `tab-netlog`.

- **LEFT-exit override**: the `ContentTabs.action_previous_tab` is replaced
  (deferred via `call_after_refresh` because the child isn't mounted during
  `on_mount`). At the leftmost sub-tab (`tab-netlog`), LEFT exits to the
  sandbox table (`_focus_table`); elsewhere LEFT switches to the previous
  sub-tab (default behaviour).
- UP/DOWN on the sub-tab bar are handled at the App level (Tabs doesn't bind
  them): DOWN enters the active sub-tab's table on row 0; UP goes to the top
  tab bar.
- `on_tabbed_content_tab_activated`: clearing Network Log unread badge
  (no-op stub), and on `tab-rules` activation calls `sync_right_panes()`.
- `on_data_table_row_highlighted` (sandbox table only — **filtered** to
  `sandbox-table` to avoid the highlight→sync→render→highlight storm) →
  `sync_right_panes()`:
  - `NetworkRules.set_project(profile.id)` (no-op if unchanged).
  - `MountsTable.set_profile(profile.id)` (no-op if unchanged).

---

## 14. Per-project rules table (`screens/network_rule_per_project.py`)

`NetworkRules(NavigableDataTable)`, `cursor_type="row"`, `id="rules-table"`.

### Bindings
```
a→add_rule   e→edit_rule   d→delete_rule   space→toggle_expand   A→toggle_all
```

### Columns
| Col | Width | Notes |
|---|---|---|
| arrow | 1 (fixed) | `▶` collapsed multi-bound; `▼` expanded first member; ` ` otherwise |
| SOURCE | 9 (fixed) | `baseline` (dim) / `project` |
| ENTRY | dynamic (base 24, weight 2) | host; wraps at dots; **common suffix bolded** in expanded members |
| PORTS | 10 (fixed) | port spec |
| FILE | dynamic (base 18, weight 1) | `.conf` basename via `file_for` |

`_COL_SPECS` → `fit_columns(table, width, specs)` on mount + resize.

### Rendering (`_render(keep_bound)`)
1. `all_rules = self._all_rules()`.
2. Sort bounds by their superset's value in the active sort column
   (`_sort_col` ∈ {SOURCE, ENTRY, PORTS, FILE}; `_sort_rev` toggle).
3. `clear()`; build `_row_map: list[_DisplayRow(bound_idx, rule, arrow)]`.
4. For each bound:
   - If `is_multi` and `id in self._expanded`: render members sorted by active
     col; `highlight = superset.host[2:] if startswith("*.") else superset.host`;
     first member arrow `▼`, rest ` `; **colored cyan**, entry bolds the common
     suffix via `[bold]...[/bold]` (DataTable renders markup).
   - Else: collapsed row showing the superset; arrow `▶` if `is_multi` else ` `;
     source dim.
   - `keep_bound == bi` → record `target_row` (first member of the bound).
5. `move_cursor(row=target_row)` (or `cursor_row =` fallback). `target_row=0`
   if none.

`_add_row` computes `height = max(entry lines, file lines, 1)`.

### Expand / collapse
- `space` toggles the bound under the cursor (only if `is_multi`).
- `A` toggles all multi-bounds (expand all if any collapsed, else collapse
  all) + notify count.
- **Arrows are NOT expand/collapse** — they are navigation only (§8 of
  design.md).

### Sort
- `on_data_table_header_selected`: if `column_key` in COLS; same col → toggle
  `_sort_rev`; else set `_sort_col`, reset rev. Re-render keeping current bound.

### CRUD (project rows only)
- `add_rule`: `RuleFormScreen(project_id, on_save)` → `al.add_project` →
  `refresh_rules` → notify. Focus restored via `_refocus` (dismiss + callback
  deferred by `call_after_refresh`).
- `edit_rule`: if selected rule `source != "project"` → notify
  `"baseline rows are edited in the Network Rules (Global) tab"` (warning).
  Else `RuleFormScreen(..., editing=True)`.
- `delete_rule`: same baseline guard; `al.delete_project` → refresh → notify.

### RuleFormScreen (modal)
Fields: `type (d)omain/(i)p/(c)idr`, `entry`, `ports`; live overlap label
(`#rf-overlap`) computed via `al.overlap_for` against `merged_view`. Enter
saves (validates via `parse_ip_port_entry` / `normalize_domain`); esc cancels.
`push_screen(..., callback=_refocus)`.

### Scroll behaviour — KNOWN ISSUE (currently ignored)
Expand/sort must not shift the viewport. In Textual this was broken by
`DataTable.clear()` resetting `scroll_y`, and `move_cursor` scheduling an async
`_scroll_cursor_into_view` even with `scroll=False`. Fix attempts were
**reverted** (commits 95b9ba3/23037a9/d787099 undone by da7af33). The issue is
documented in `design.md` §6 and ignored for now. **In Bubble Tea this is a
non-issue** — a custom list viewport has full control over scroll offset; just
don't auto-scroll on expand and preserve the offset across re-renders.

---

## 15. Global rules table (`screens/network_rule_global.py`)

`GlobalRulesScreen(VerticalScroll)` containing a title `Static` +
`NavigableDataTable(id="gr-table", cursor_type="row")`.

### Bindings
```
a→add   e→edit   d→delete
```

### Columns
| Col | Width |
|---|---|
| ENTRY | dynamic (base 28, weight 2) |
| PORTS | fixed 12 |
| FILE | dynamic (base 20, weight 1) |

### Rendering (`refresh_table`)
- `table.clear()`; `rules = al.load_baseline()` (+ optional `_cat_filter`).
- Domains first, then IPs, sorted by active col within that group.
  - `key`: PORTS→`r.ports`; FILE→`file_for(r)`; else `r.host`; tie-broken by
    `(r.kind != "domain", v.lower())`.
- Colors per row (`_row_color`): domains **cyan**, IPs **medium_purple1**
  (#af87ff; magenta was rejected as too red), `@`-placeholders (`host.startswith("@")`)
  **orange1**. Each line of a wrapped cell is wrapped in the color tag.
- Preserve `cursor_row` across refresh.
- `on_data_table_header_selected`: sort by ENTRY/PORTS/FILE, toggle asc/desc.

### GlobalRuleFormScreen (modal)
Fields: `type`, `entry`, `ports`, `category` (blank = catch-all; new name →
`create_category`). Enter saves: validates entry; resolves/creates category;
`on_save(kind, full, cat)` → `al.add_baseline`/`edit_baseline` → refresh →
notify. Focus restored via `_refocus_table` (deferred).

### Edge arrows
UP/LEFT/RIGHT → `_focus_top_tabs()` (this table has no left/right actions).

---

## 16. Build & Images (`screens/build_images.py`)

`BuildImagesScreen(VerticalScroll)` + title + `NavigableDataTable(id="bi-table")`.

### Bindings
```
b→build   r→rebuild   R→rebuild_all_stale   l→view_log
```

### Columns
| Col | Width |
|---|---|
| IMAGE | dynamic (base 42, weight 1) |
| STATE | fixed 8 |
| SIZE | fixed 10 |
| BUILT | fixed 14 |
| SECTION | fixed 10 |

`refresh_table`: `imgc.inventory()`; state colored `green current` / `red stale`
/ `red missing`.

### Cascade + confirm
- `build`/`rebuild` on a row → `_with_cascade(ref, rebuild)`:
  `cascade_affected(ref)`; if any → `ConfirmScreen(title, affected, lambda:
  _run_build(ref, rebuild))`; else build directly.
- `_run_build` → `imgc.build_argv(ref, rebuild)`; if `None` notify; else push
  `BuildLogScreen([argv], title)`.
- `rebuild_all_stale` → stale list, dependency-ordered
  (`sandbox-base → :latest → project`), `ConfirmScreen`, then
  `_rebuild_all` builds each argv in sequence (skipping `None`s).

### BuildLogScreen (modal)
Centered-bottom, width 90 height 18, `RichLog` + `esc: cancel / close`.
Streams each job (`asyncio.create_subprocess_exec`, stdout+stderr merged) line
by line; `esc` sets `_abort`, terminates current proc, skips remaining jobs,
closes. On completion refreshes `BuildImagesScreen`.

### ConfirmScreen (modal, reused by sandbox remove too)
Lists affected items, `y: yes / n,esc: no`. On `y` → pop + `on_confirm()`.

### Edge arrows
UP/LEFT/RIGHT → `_focus_top_tabs()`.

---

## 17. Mounts (`screens/mounts.py`)

`MountsTable(NavigableDataTable)`, `id="mounts-table"`, `cursor_type="row"`.

### Columns
| Col | Width |
|---|---|
| CONTAINER PATH | dynamic (base 32, weight 1) |
| HOST SOURCE | dynamic (base 34, weight 1) |
| MODE | fixed 4 |
| TYPE | fixed 5 |
| PERSIST | fixed 7 (`*` if persist) |

`set_profile(pid)` no-op if unchanged (avoids 2s-refresh cursor reset).
`filter(needle)` case-insensitive substring on container/host. `refresh_mounts`
looks up the profile in `state.load()`, iterates `mc.mounts_for(prof)`.

Edge arrows: UP/LEFT/RIGHT → `_focus_right_pane()`.

---

## 18. Network Log (`screens/network_log.py`) — placeholder

`NetworkLog(Static)` showing "pending backend support". No-op stubs
`mark_viewed()`, `filter(needle)`, `refresh_log()` (kept so main_layout calls
stay valid). Default right-pane tab.

---

## 19. Overlays (`screens/overlays.py`)

Centered bordered `ModalScreen` popups (no bottom input line).
- **`/` → SearchOverlay**: single `Input`; enter submits
  `_handle_search(val)`; esc pops.
- **`:` → CommandOverlay**: hint line (`build … · gateway start|stop|restart ·
  gc_instances · image prune · status`) + `Input`; enter →
  `_run_admin_command(val)`.
- **`?` → HelpOverlay**: static keybinding reference; any key dismisses.

`_handle_search`: if right-pane active is `tab-netlog`/`tab-mounts` → filter
that; else filter the sandbox list by project name (case-insensitive) and
refocus the table.

---

## 20. Sandbox info + Create sandbox

### SandboxInfoScreen (modal)
Read-only fields: project path, harness, container, status, image, network,
last started. Esc closes.

### CreateSandboxScreen (modal)
Fields: project folder (`Input`), harness (`Select` from `imgc.list_harnesses()`
or `["pi"]`), `Checkbox` egress-gateway (default on), `Checkbox` ipv6 (off).
Enter → validate dir exists + `reuse.inside_sandbox_dir(p, paths.env())` guard;
`state.register(path, harness, {"ipv6", "bypass_egress": not egress})`.

**Python TUI:** `state.update_last_started`; `state.write_handover(start_argv,
project_path)`; `app.exit()` (exit 42 → wrapper runs handover then relaunches).

**Go port (deliberate change):** create-sandbox does **not** hand over. It
copies the start command to the clipboard (same path as `enter:start` /
`e:exec`), notifies, refreshes the sandbox list, and the TUI stays running.
There is no `handover.sh` and no exit-42 in the Go port.

---

## 21. Navigation model (arrows + esc)

Levels: **L0** top tab bar; **L1** sandbox list | right-pane sub-tab bar; **L2**
a table.

- **UP** → parent tab bar. Table row 0 → containing tab bar. Right-pane table
  row 0 → right-pane tab bar. Right-pane tab bar → top tab bar.
- **DOWN** → first child (active tab's table, first data row, skip header).
  Top tab bar → active tab's primary table. Right-pane tab bar → active
  sub-tab's table.
- **RIGHT** → right sibling / into the right pane. Sandbox table → right-pane
  tab bar. Right-pane tab bar → next sub-tab. Top tab bar → next top tab.
- **LEFT** → left sibling / out of the right pane. Right-pane table →
  right-pane tab bar. Right-pane tab bar → previous sub-tab; at leftmost
  (`tab-netlog`) → sandbox table. Top tab bar → previous top tab.
- **DOWN at last row stays** (no auto-jump).
- **Tab / Shift+Tab** fallback still works.

### `esc:back` (global, `action_back`)
- Modal open → modal handles its own esc (this is a no-op here).
- Inside right pane but not on its tab bar → right-pane tab bar.
- Elsewhere → top tab bar (unless already there).

---

## 22. Focus-after-actions + async behaviour

### Focus restore
Every edit action returns focus to the previously-focused table (not the tab
bar). In Textual this needed: form modal calls `self.dismiss()` (not
`app.pop_screen()`), and the `push_screen` callback is deferred with
`call_after_refresh` to run after the screen's own focus restoration settles.

### Async auto-refresh
- **Only the container-status poll runs in the background** (`set_interval(2.0,
  _refresh_status)`). It uses `list_rows_fast()` (one `podman ps -a` for all
  profiles), preserves the cursor row, never steals focus, and is **skipped
  while a modal is open** (`isinstance(self.screen, ModalScreen)` guard — the
  original `self.screen is not self` was always true and silently skipped).
- Gateway is **not** periodically polled. Painted once on launch (sync);
  refreshed after `:gateway start|stop|restart`, the `r` refresh key, and admin
  commands (`_refresh_gateway_async`).
- Every edit action refreshes its own table immediately (no stale data).

---

## 23. Clipboard + handover flow

- `clipboard.copy_text(text)` tries (in order, whichever `shutil.which` finds):
  `clip.exe` (WSL), `xclip -selection clipboard`, `xsel --clipboard --input`,
  `wl-copy`, `pbcopy`. Returns `(ok, tool_name_or_msg)`.
- **`enter:start`** and **`e:exec`** copy a command to the clipboard; the user
  pastes it into their own console. The TUI does not launch/exec directly and
  does not exit.
  - start: `cd '<project_path>' && python3 '<START_SCRIPT>' --harness <h>
    [--ipv6] [--bypass-egress]`. If already running → copy exec instead.
  - exec: `podman exec -it <name> sh`.
- **`D:remove`** stops + `podman rm -f` + `state.remove`; confirms first.
- **Create sandbox (Python TUI):** handover path — writes `handover.sh` (cd +
  exec argv, mode 0700) and `app.exit()` returns exit code 42; the `__main__`
  wrapper detects `state.HANDOVER_FILE.exists()` and returns 42 so the outer
  wrapper runs it in the foreground then relaunches the TUI.
- **Create sandbox (Go port):** clipboard path — copies the start command
  (`cd '<project_path>' && python3 '<START_SCRIPT>' --harness <h> [--ipv6]
  [--bypass-egress]`) to the clipboard, notifies, refreshes the list, and stays
  running. No `handover.sh`, no exit 42.

---

## 24. Column-fill rule (all tables)

- **Fixed** columns keep a constant width.
- **Dynamic** columns expand to fill remaining width, split by weight.
- Budget: `container_width - 2*n - 2` (each column renders `width + 2`
  padding). Dynamic floor 6 per column. Recomputed on mount and on resize
  (`on_resize` → `_fit_columns`).

Per-table column inventory (fixed/dynamic):

| Table | Columns |
|---|---|
| Sandbox | icon(f) PROJECT(d) HARNESS(d) |
| Per-project rules | arrow(f) SOURCE(f) ENTRY(d) PORTS(f) FILE(d) |
| Global rules | ENTRY(d) PORTS(f) FILE(d) |
| Build & Images | IMAGE(d) STATE(f) SIZE(f) BUILT(f) SECTION(f) |
| Mounts | CONTAINER PATH(d) HOST SOURCE(d) MODE(f) TYPE(f) PERSIST(f) |

---

## 25. Bubble Tea port notes

### Architecture
Bubble Tea has no widget tree + focus system like Textual. Model the whole app
as one root `tea.Model` with:
- a **focus stack** (`L0 tabs → L1 sandbox/right-tabs → L2 table`) and an
  **overlay stack** for modals (forms, confirms, build log, overlays). `esc`
  pops the overlay stack; the keybar left segment is a pure function of
  `(activeTopTab, activeRightTab, focusLevel)`.
- each "screen" is a struct with its own state (cursor row, sort col/rev,
  expanded-set, column widths) and a `Update(msg) (state, tea.Cmd)` +
  `View(width, height) string`. The root dispatches key messages to the focused
  screen; edge arrows are handled in the root before reaching the table.

### Component mapping
| Textual | Bubble Tea |
|---|---|
| `DataTable` (row cursor, multi-line cells, header-click sort) | custom table model backed by `lipgloss` rendering; or `bubbles/table` (but it lacks multi-line row height — likely need a custom renderer to wrap) |
| `TabbedContent` | render tab strip manually with lipgloss; track `active` index |
| `ModalScreen` | overlay in the root `View`, pushed/popped on the overlay stack |
| `Input` | `bubbles/textinput` |
| `Select` | `bubbles/list` or a custom selector |
| `Checkbox` | `bubbles/checkbox` or a toggle |
| `RichLog` (stream) | `bubbles/viewport` over a log buffer |
| `VerticalScroll` / scroll | `bubbles/viewport` (gives explicit scroll offset → solves §14 scroll bug for free) |
| `KeyBar` | a one-line lipgloss join (left 1fr + right auto) |
| `NavigableDataTable` edge arrows | handled in root key dispatch (no subclass needed) |

### Key things the port gets to fix/avoid
- **Scroll reset on expand** (Textual bug, currently ignored): with a
  `bubbles/viewport` and an explicit `offset`, re-rendering the table does not
  touch the offset. Just preserve it across expand/sort. This is the single
  biggest UX win of the port.
- **Row gap**: Textual DataTable has none. In lipgloss, add per-row vertical
  padding trivially (desired: ~1 blank line between rows for readability).
- **Multi-line wrapped cells**: must implement `wrap_lines`/`wrap_cell`
  (textwrap-equivalent) and set row height = max lines across cells; render
  each cell as a joined block. The dot-aware wrap for ENTRY (`_wrap_host`) and
  the common-suffix bolding (`[bold]`) should be reproduced with lipgloss
  styles (`lipgloss.NewStyle().Bold(true)` on the suffix segment).
- **`enter` consumed by row-select** in Textual: in the port, route
  `enter`-on-sandbox-row directly to `start` (no row-select indirection).
- **Modal guard**: use an explicit overlay-stack depth check (no
  `screen is not self` footgun).

### Colors (lipgloss)
| Token | Color | Use |
|---|---|---|
| running | green (`#00ff00`/2) | sandbox row + icon |
| creating | yellow | sandbox row + icon |
| stopped/none | red | sandbox row + icon |
| baseline source | dim/grey | SOURCE cell |
| project source | default | SOURCE cell |
| expanded bound members | cyan | group block |
| domains (global) | cyan | ENTRY |
| IPs (global) | medium_purple1 `#af87ff` | ENTRY |
| `@`-placeholders | orange1 `#ff8700` | ENTRY |
| gateway running | green | top bar |
| gateway stopped | red | top bar |
| gateway unknown | grey | top bar |
| build state current | green | STATE |
| build state stale/missing | red | STATE |

### External subprocesses (unchanged)
`podman` (ps, inspect, stop, rm, exec, image exists/ls/prune), `python3
agent_sandbox_start.py`, `python3 image_build/build_sandbox_image.py`, `python3
egress/gateway/start_gateway.py`, `sh egress/gateway/stop_gateway.sh`, `python3
egress/gc_instances.py`. In Go these become `exec.Command` calls; long-running
streams (build log) become `cmd.StdoutPipe` read line-by-line, paged into a
`tea.Msg` stream.

### Entry point
`cmd/agent-sandbox/main.go`: keep the binary name `agent-sandbox`; parse
`--no-color`; run the tea program; on create-sandbox handover, write
`~/.config/agent-sandbox/handover.sh` and exit 42 so the existing wrapper
contract still works.

---

## 26. Known issues carried over

1. **Expand-then-wheel scroll resets to top** (per-project rules table, real
   terminal only). Currently **ignored**; reverted in `da7af33`. Documented in
   `design.md` §6. The Bubble Tea port eliminates this by construction (§25).
2. **`sorting.py` `SortEngine` exists but is not wired** into any DataTable.
   Single-column toggle sort is implemented inline per table. The port can
   either wire the multi-column engine or keep single-column.
3. **Network Log is a placeholder** — depends on gateway structured logging
   that does not yet exist (`logs.py` stub).
4. **`CREATING` status constant** is defined but never produced from podman
   output; statuses are only `running` / `stopped` / `none` in practice.

---

## 27. File → responsibility quick index (current Python tree)

| File | Role |
|---|---|
| `tui/app.py` | App shell, bindings, keybar, arrow-nav dispatch, async refresh, sandbox actions, overlay wiring |
| `tui/widgets/keybar.py` | Two-segment bottom hint bar |
| `tui/widgets/navigable_table.py` | `NavigableDataTable` edge-arrow hand-off |
| `tui/screens/main_layout.py` | `SandboxList` (icon/PROJECT/HARNESS, wrapped) + `RightPane` (LEFT-exit) |
| `tui/screens/overlays.py` | search/command/help popups |
| `tui/screens/network_rule_per_project.py` | rules DataTable: bounds, expand/collapse, sort, wrap, highlight |
| `tui/screens/network_rule_global.py` | global rules DataTable (FILE, sort, colors, placeholder) |
| `tui/screens/build_images.py` | build images table + BuildLog + Confirm |
| `tui/screens/mounts.py` | mounts table |
| `tui/screens/network_log.py` | placeholder |
| `tui/screens/sandbox_info.py` | read-only info modal |
| `tui/screens/create_sandbox.py` | create-sandbox modal (handover) |
| `tui/sorting.py` | reusable multi-col `SortEngine` (unused) |
| `tui/textutil.py` | `wrap_lines`/`wrap_cell`/`fit_columns` |
| `tui/controllers/allowlist.py` | allowlist adapter (Rule/Bound/CRUD) |
| `tui/controllers/sandbox.py` | sandbox rows + start/stop/exec/remove/info |
| `tui/controllers/admin.py` | `:command` parse + run |
| `tui/controllers/images.py` | image inventory + build argv |
| `tui/controllers/mounts.py` | mount list for a profile |
| `tui/controllers/logs.py` | stub (`tail_gateway` → `[]`) |
| `tui/state.py` | Profile cache + handover |
| `tui/paths.py` | env → dirs |
| `tui/reuse.py` | bridge to `merge_allowlist` / `project_image` / `agent_sandbox_start` |
| `tui/clipboard.py` | clipboard copy |
