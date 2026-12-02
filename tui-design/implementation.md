# agent-sandbox TUI — Implementation Design

A terminal UI for managing sandbox lifecycle and egress allowlists. It runs **on
the host** (not inside a container) and drives the existing scripts
(`agent-sandbox-start.py`, `image-build/build-sandbox-image.py`,
`egress/sing-box/scripts/merge-allowlists.py`, `egress/gc-instances.py`,
`egress/gateway/{start-gateway.py,stop-gateway.sh}`). It adds **no new runtime
contracts** — every action maps to a command that already exists, plus one new
**profile cache** file so a created sandbox can be re-started in one keystroke.

---

## 1. Goals (from the request)

| Requirement | How it is met |
|---|---|
| Add / edit / remove per-project allowlist | Network Rules — per-project tab (`ui_network_rule_per_project.md`); edits `egress/sing-box/project-allowlist/<id>/{allowed_domains,allowed_ips}.conf` |
| Add / edit / remove baseline allowlist | Network Rules — global tab (`ui_network_rule_global.md`); edits `egress/sing-box/baseline-allowlist/{allowed_domains,allowed_ips}.conf` and the `.d/` category files (incl. new categories) |
| Create new sandbox at a project folder (agent-sandbox folder stays no-go) | New Sandbox page (`ui_create_sandbox.md`); reuses `inside_sandbox_dir()` to refuse paths inside `AGENT_SANDBOX_ROOT` |
| Quick re-start of a created sandbox via cached startup settings | Profile registry `tui-design/sandboxes.json` (see §5); `<-run` on the left list starts it |
| Administrative features (build-sandbox, etc.) | Build & Images tab (`ui_build_images.md`) + `:` admin command line (`ui_admin.md`) |

## 2. Non-goals

- Not a replacement for the CLI; every action is also doable on the command
  line. The TUI is a convenience layer.
- Does not run inside a container. It manages containers from the host.
- Does not edit `settings.json` / `models.json` / `secrets.env` (those are
  build-time or harness-config concerns). It links to them for viewing only.
- Does not bypass any safety check. The no-go-area and image-freshness checks
  from the existing scripts are reused verbatim.

## 3. Layout system (shared chrome) — the "sbx shell"

A single-screen layout modelled on the Docker `sbx` TUI: **left = sandbox list,
right = tabbed detail scoped to the selected sandbox, bottom = contextual
keybar**. One persistent frame; only the right pane's active tab changes.

```
┌─ agent-sandbox ──────────────────── gateway: ● running ────────────────┐
│ ┌─ Sandboxes ──────────┐  Network Log (7)  Network Rules (2)  Mounts    │
│ │ * pi                 │  ───────────────────────────────────────────  │
│ │ /home/user/…/proj    │                                             │
│ │ ←run  stop exec info │  < detail for the selected sandbox,          │
│ │                      │    under the active right-tab >              │
│ │ ─────────────────    │                                             │
│ │   + New Sandbox      │                                             │
│ └──────────────────────┘                                             │
├────────────────────────────────────────────────────────────────────────┤
│ ^c quit  ↑↓/Tab nav  / search  o status  n network  f mounts  ?:help   │
│ > _                                                                    │
└────────────────────────────────────────────────────────────────────────┘
```

- **Left pane — Sandboxes**: the cached profile list. Selecting a row scopes
  the entire right pane to that sandbox. `←run` starts it; the row also shows
  image state (✓/⚠/✗) and last-started. `+ New Sandbox` opens the creation
  form. This is the only place sandbox profiles live.
- **Right pane — tabs, scoped to the selected sandbox**:
  1. **Network Log** — live egress log for *this* sandbox (Date / Host / Hits /
     Allowed·Blocked).
  2. **Network Rules** — the allowlist with a `SOURCE [baseline|project]`
     column, full add/edit/remove, live conflict grading.
  3. **Mounts** — the container's bind mounts and persist symlinks (replaces
     the sbx "Filesystem Rules").
  4. **Build** — image freshness + build/rebuild + streaming build log (the
     gap the sbx screenshot omits). Reached by `b` from the left list or as a
     right-tab.
- **Bottom keybar**: contextual, always visible. A `:` command line accepts
  admin commands (`:build agent-base`, `:gateway stop`, `:gc-instances`).

### Change notes from the user (`docker_sbx_ui.md > [!CHANGE]`)
These drove the shell choice and are reflected throughout the `ui_*.md`:
- Network Rules shows **per-project and baseline**, indicated as a **column** → `SOURCE [baseline|project]` (see `ui_2.md`).
- Filesystem Rules → **docker mounts** (which files/folders are mounted or symlinked) → the **Mounts** tab (see `ui_4.md`).
- Network log/rules/etc. are **only for the selected sandbox** on the left → right pane is selection-scoped.
- New Sandbox lets the user pick **harness (populated from available Containerfiles) and project folder** → see `ui_3.md`.
- Clicking a sandbox **enters the container** like `agent-sandbox-start.py --harness xx` → `←run` / `enter` hands the terminal over (see `ui_1.md`).

Design rules (unchanged):
- **One primary selection (a sandbox on the left).** It drives the right pane.
- **Detail pane never edits in place.** Editing opens a focused form overlay so
  the list stays stable.
- **Destructive actions confirm inline**, never via a separate screen.
- **Width-tolerant**: panes use proportional widths; tables truncate with `…`.

## 4. The screens (one file per functionality)

### 4.1 Main layout (`ui_main_layout.md`)
Shell + top tabs + left sandbox list (borderless table: STATUS icon +
PROJECT + HARNESS; no image-state/time columns). Status icons: ▶ running /
■ stopped / ● creating (color). Selected row **bolded** with `<-run` (or
`stop` when running). `enter` starts & enters the container (auto-build if
needed; start log in a lower-third popup, not inline). `info` opens a detail
page. Bottom `>` line: `/` search (scoped to in-focus frame) / `:` admin.

### 4.2 Network Log (`ui_network_log.md`) — *implementation removed, pending backend*
Right tab. **Currently a placeholder**: the egress gateway emits no structured
per-connection allowed/blocked log, so the tab is unimplemented. Re-implementing
likely requires modifying the egress gateway (sing-box route-logging). Target
design (once backend exists): one line per entry; columns Date / Host (IP or
Domain) / Port / Hits / Status; `allowed` green, `blocked` red; sortable; tab
badge + tally = new/unseen count, max 3 chars (`99+`), cleared on view; no
`SOURCE` column.

### 4.3 Network Rules — per-project (`ui_network_rule_per_project.md`)
Right tab. Shows the **merged** baseline∪project set for the selected sandbox.
`SOURCE` column (baseline / project). Rules group into **collapsable bound
units** by the rule-merging union key (same exact domain / wildcard suffix / IP
network — mirrors `controller.py`'s `union_port_maps`; different keys stay
separate). Collapsed shows the **union** (host + unioned ports, contributing
sources, baseline category) with a `>` gutter arrow; `→` expands to show member
rows (also sorted by the active column), `←` collapses; `e`/`d` on a collapsed
bound expands it first. The unit's sort key is its superset member's value
(broadest port set; ties → baseline). A gutter column keeps columns aligned; a
bound never splits across the table. add/edit/delete apply to **project rows
only** (baseline faded). `OVERLAP` column (type: domain/port/ip; `-` when none)
— informational, never blocks adding. No extra tally lines. Requires
source tracking in the merge script (see §7.1).

### 4.4 Network Rules — global (`ui_network_rule_global.md`)
Top tab. Baseline-only editor (the only place baseline entries are
added/edited/removed). `CATEGORY` is a searchable dropdown, blank by default;
typing a new name creates `allowed_domains.d/<name>.conf` +
`allowed_ips.d/<name>.conf` (refuses duplicates) — no separate `c:new category`
action. Add/edit form `type` = domain / ip / ip-cidr. No `CONFLICT` column —
this tab manages rules only, no sandbox evaluation.

### 4.5 Mounts (`ui_mounts.md`)
Right tab. Container path → host source, MODE (ro/rw), TYPE (bind/link/dev),
single `*` persist flag. Derived from `agent-sandbox-start.py` mount_args +
entrypoint persist-link loop.

### 4.6 Build & Images (`ui_build_images.md`)
Top tab. Image inventory as a borderless table in **two sections** — compulsory
(base / harness / egress-gateway) on top, project-level below. `STATE` =
current/stale via `project_image.expected_image()`. In-focus row bolded (no
`selected:`/`note`). Keys: `b:build`, `r:rebuild`, `R:rebuild all stale`,
`l:view log`. Modification on an image with child layers pops a **cascade
confirmation** listing affected images. BUILD LOG is a bottom **popup** (`l:view
log` to open, `esc` to close; `esc:cancel build` during a build).

### 4.7 New Sandbox (`ui_create_sandbox.md`)
New page, full-page form (no left panel). Fields: project folder (OS-path
suggestions), harness (from `HARNESS_LAYER_DIR/*/Containerfile`), egress
gateway checkbox (default on), ipv6 checkbox (default off). No `--base-image`,
no `exec`, no preview/id/image/no-go lines — errors surface in a message box.
`enter:create` registers + starts (no `s:save` / draft). Enforces the
agent-sandbox no-go path via `inside_sandbox_dir()`.

### 4.8 Admin (`ui_admin.md`)
`:` command line (own bottom row): `:build …`, `:gateway start/stop/restart`,
`:gc-instances`, `:image prune`, `:status`. Destructive ops confirm inline.

## 5. Profile cache (`sandboxes.json`)

The one piece of new state. Lives at `tui-design/sandboxes.json` (gitignored,
next to the per-project mounts; a per-user XDG location is fine too). One
entry per created sandbox, keyed by project-id:

```json
{
  "version": 1,
  "sandboxes": [
    {
      "id": "--home-user-my_project-photo_merge--",
      "project_path": "/home/user/my_project/photo_merge",
      "project_name": "home-user-my_project-photo_merge",
      "harness": "pi",
      "flags": { "ipv6": false, "bypass_egress": false, "base_image": false },
      "exec": null,
      "created": "2026-11-30T14:20:00+00:00",
      "last_started": "2026-11-30T16:02:00+00:00",
      "last_image": "localhost/pi/home-user-my_project-photo_merge-...:...",
      "notes": ""
    }
  ]
}
```

- `id` is `project_image.project_identity(path)[1]` — the same key the
  allowlist dir and `project-mounts/<id>/` use, so the profile aligns with
  existing per-project state for free.
- Starting a sandbox from the Sandboxes view = run `agent-sandbox-start.py`
  with the stored `--harness` and flags, `cwd` set to `project_path`. No new
  process logic; the TUI shells out.
- "Quick start" = `enter` on the row. The cache is the only thing that makes
  this one-keystroke; without it the user retypes path + flags every time.

## 6. Validation reuse (no logic duplicated)

The TUI imports the existing modules instead of re-parsing:

| Concern | Reused from |
|---|---|
| Project id / path validity | `helper-scripts/project_image.py` (`project_identity`, `containerfile`) |
| Image freshness / expected tag | `project_image.expected_image()` |
| No-go area check | `agent-sandbox-start.py:inside_sandbox_dir()` |
| Allowlist parse / format / conflicts | `egress/sing-box/scripts/merge-allowlists.py` (`normalize_domain`, `parse_ip_port_entry`, `parse_port_spec`, `detect_*_conflicts`) |
| Paths (PROJECT_MOUNTS_DIR, SINGBOX_DIR, …) | `paths.env` via the same `load_paths_env()` shim |

This means the TUI cannot drift from the CLI's rules. If `merge-allowlists.py`
gains a new conflict type, the TUI shows it for free.

## 7. Allowlist write-back rules

- The `allowed_domains.d/` and `allowed_ips.d/` category files are first-class:
  the Network Rules tab shows the category as a faint hint per baseline row and
  edits the selected category file when you change it, not just the catch-all
  `allowed_domains.conf`. New entries with no category land in the catch-all,
  matching the existing comment ("Put entries that fit no category here").
- Comments and blank lines are preserved on write (line-oriented edit: replace
  / insert / delete the specific entry line, keep everything else byte-for-byte).
- After any save, re-merge to refresh the per-project view. The gateway
  hot-reloads on file change (per the allowlist header comment), so **no
  gateway restart is needed** for allowlist edits.
- The `@wsl-host` / `@container-host` aliases are offered as autocomplete in
  the IP entry form.
- **Overlap, not conflict, in the per-project UI.** A project entry that
  overlaps a baseline entry (or another project entry) shows an `OVERLAP`
  column with the type (`domain` / `port` / `ip`; multiple shown as
  `port, ip`). Overlap is informational only — adding is **never blocked**
  (union merge has no impact). The `detect_*_conflicts` helpers still compute
  the overlaps; only the wording and the no-block policy change in the UI.

### 7.1 Required change to `merge-allowlists.py` — source tracking

The per-project Network Rules tab shows the **merged** baseline∪project set
with a `SOURCE` column and 2-row entries when the same rule exists in both
sources. Today the merged output is a plain union and cannot tell which source
each rule came from. **Requirement:** extend the merge so each merged entry
carries its source set — `baseline`, `project`, or `both` — plus the baseline
category (for baseline-sourced rows). The TUI reads this to render `SOURCE`,
the merged 2-row entries, and `CATEGORY` per source. This is a code change to
`egress/sing-box/scripts/merge-allowlists.py` (and possibly its output format);
tracked here as a design prerequisite, not done in this design pass.

## 8. Technology choice

**Textual** (Python). Reasons:
- The surrounding tooling is Python (`agent-sandbox-start.py`,
  `build-sandbox-image.py`, `controller.py`), so importing the parsers and
  helpers above is zero-friction.
- Textual gives the split-pane / list+detail / form / log widgets used here
  out of the box, and renders well in the same terminals already used.
- Runs on the host via a venv (`python -m venv`), consistent with the
  project's "no sudo, venv" rule. Deps pinned in `tui-design/requirements.txt`.

Fallback if a zero-dependency build is ever required: **curses** (stdlib),
same layout, more manual widget code. The layout in the `ui_*.md` files is
library-agnostic.

Entry point: `tui-design/sandbox_tui.py` (run as `python sandbox_tui.py`).

## 9. File layout (proposed)

```
tui-design/
  implementation.md                       ← this file
  docker_sbx_ui.md                        ← reference sbx screenshots + [!CHANGE]/[!COMMENT] notes
  ui_main_layout.md                       ← shell, sandbox list, start/stop/exec/info, search/command line
  ui_network_log.md                       ← Network Log right-tab
  ui_network_rule_per_project.md          ← Network Rules per-project tab (merged view, SOURCE, 2-row entries)
  ui_network_rule_global.md               ← Network Rules global/baseline top-tab
  ui_mounts.md                            ← Mounts right-tab
  ui_build_images.md                      ← Build & Images top-tab
  ui_create_sandbox.md                    ← New Sandbox page
  ui_admin.md                             ← `:` admin command line
  sandboxes.json                          ← profile cache (gitignored, created at runtime)
  sandbox_tui.py                          ← entry point (to implement)
  app/                                    ← widgets, screens, controllers (to implement)
  requirements.txt                        ← textual (+ rich)
```

## 10. Safety summary

- No new privileged operation. The TUI only runs commands the user already
  runs by hand.
- No-go areas enforced by reusing `inside_sandbox_dir()`.
- Allowlist edits are validated by the real parsers before write.
- Destructive actions (`d`elete profile, image prune, gateway stop) confirm
  inline and never delete host project data — unregistering a profile leaves
  `project-mounts/<id>/` and the allowlist dir untouched.
