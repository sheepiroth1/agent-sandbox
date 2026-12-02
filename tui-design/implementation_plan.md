# Implementation Plan — `agent-sandbox` TUI

Build the terminal UI described in `tui-design/*.md`. Source lives in `tui/`;
the runnable command is `agent-sandbox`. Runs on the host (not in a container)
and drives the existing scripts — it adds **no new runtime contracts**.

## 0. Ground rules

- **Reuse, don't duplicate.** Import the existing modules instead of
  re-parsing. Make them importable via `sys.path` shims rooted at the repo
  (same pattern `agent-sandbox-start.py` uses for `helper-scripts/project_image.py`).
  - `helper-scripts/project_image.py` → `project_identity`, `containerfile`,
    `expected_image`, `repository`, `_image_id`.
  - `agent-sandbox-start.py` → `inside_sandbox_dir`, `load_paths_env`,
    `AGENT_DIR_NOT_READ_ONLY`, the mount-args logic, container-name pattern.
    (It's a script, not a package — import via `importlib.util.spec_from_file_location`
    or add its dir to `sys.path`; guard its `main()` under `if __name__`.)
  - `egress/sing-box/scripts/merge-allowlists.py` → `normalize_domain`,
    `parse_port_spec`, `parse_ip_port_entry`, `load_domain_set`,
    `load_ip_port_set`, `detect_domain_conflicts`, `detect_ip_conflicts`,
    `format_port_spec`.
- **Don't break the gateway.** `merge-allowlists.py`'s merged output is read by
  `egress/gateway/scripts/controller.py`. **Do not change the merged file
  format.** For the per-project `SOURCE` column / 2-row entries, compute source
  **in the TUI** by loading baseline + project sets independently with the
  reused parsers and unioning them with per-entry source tags (`baseline` /
  `project` / `both`). This avoids any change to the gateway-critical merge
  output. (The design doc's "edit the merge script" note is satisfied this way
  without risk; only fall back to editing the script if the TUI approach is
  impossible.)
- **Visual polish.** The ASCII in `ui_*.md` is crooked (mockups only). In the
  real UI, use Textual `DataTable` / `Container` / `Static` widgets so columns
  are aligned, borders are straight, and focus is bold. Colors: `allowed` =
  green, `blocked` = red, status icons ▶/■/● in color. Count badges max 3 chars
  (`99+`).
- **Shell out for actions.** Starting a sandbox, building images, gateway
  start/stop, `gc-instances` → run the existing scripts as subprocesses. The TUI
  never reimplements them.

## 1. Project layout

```
tui/
  pyproject.toml              # package `tui`, deps: textual, rich; console script agent-sandbox
  README.md                   # how to install/run
  agent-sandbox               # repo-root wrapper? no — see below
  tui/
    __init__.py
    __main__.py               # main(): parse --help, launch App
    app.py                    # AgentSandboxApp, shell, top tabs, bottom input line
    state.py                  # sandboxes.json profile cache (load/save/register)
    paths.py                  # load paths.env via the reused load_paths_env()
    reuse.py                  # sys.path shims + import wrappers for the reused modules
    controllers/
      sandbox.py              # list/start/stop/exec/info, container-name lookup, podman calls
      allowlist.py            # baseline+project load, merged view w/ source, overlap, category CRUD
      images.py               # image inventory, freshness, build/rebuild, cascade set
      logs.py                 # per-sandbox egress log tail
      mounts.py               # derive mount table from start-script logic
      admin.py                # gateway/gc-instances/prune subprocess wrappers
    screens/
      main_layout.py          # sandbox list + right tabs (Network Log default)
      network_log.py
      network_rule_per_project.py
      network_rule_global.py
      mounts.py
      build_images.py
      create_sandbox.py
      sandbox_info.py
    widgets/
      keybar.py               # bottom contextual keybar
      inputline.py            # `>` line: / search  vs  : command
      popup.py                # lower-third / message-box popup helper
```

## 2. Binary / install

- `tui/pyproject.toml`: `[project.scripts]` → `agent-sandbox = "tui.__main__:main"`.
  Deps: `textual>=0.86`, `rich`.
- Install into a venv at `tui/.venv`:
  `python3 -m venv tui/.venv && tui/.venv/bin/pip install -e tui`
  → produces `tui/.venv/bin/agent-sandbox`.
- Repo-root wrapper `agent-sandbox` (executable shell script):
  `exec "$(dirname "$0")/tui/.venv/bin/agent-sandbox" "$@"`
  so `./agent-sandbox` (or on PATH) runs the TUI. Document in `tui/README.md`.
- `.gitignore`: add `tui/.venv/`, `tui-design/sandboxes.json`.

## 3. Milestones (implement in order; commit after each)

**M1 — Scaffold + shell launch.**
`tui/` package, venv, textual install, `agent-sandbox` wrapper, `reuse.py`
shims, `paths.py`. `AgentSandboxApp` with: top tab bar (`[Sandboxes]`,
`[Network Rules (global)]`, `[Build & Images]`), left `[Sandbox]` panel
(empty `DataTable`: STATUS / PROJECT / HARNESS), bottom keybar + `>` input
line. Must launch with `./agent-sandbox` and show the empty shell. Smoke-test:
`./agent-sandbox --help` and a headless `textual` run if feasible.

**M2 — Sandbox list + lifecycle.**
`state.py` profile cache (`sandboxes.json` at `tui-design/sandboxes.json` or
`~/.config/agent-sandbox/`). Populate the list from the cache + existing
`project-mounts/<id>/` dirs. Status icons ▶/■/● via `podman inspect` of the
container name (`<project>-<harness>-<instance>`). `enter` = start (shell out
to `agent-sandbox-start.py` with cwd=project_path + stored flags; auto-build
handled by the start script), then hand the terminal tty over (suspend TUI,
run subprocess in foreground, redraw on return). `stop`/`info` via podman.
`exec` does **not** hand the tty over: it copies the `podman exec -it
<container> sh` command to the clipboard (`tui/clipboard.py`: `clip.exe` on
WSL, then `xclip`/`xsel`/`wl-copy`/`pbcopy`) and notifies; the user pastes it
into their own console. `enter` on an already-running sandbox does the same
(copy exec command). Lower-third start popup. `n:new` → M7. `info` →
sandbox_info screen.

**M3 — Network Log tab. (IMPLEMENTATION REMOVED — pending backend)**
The egress gateway does not yet emit a structured per-connection
allowed/blocked log, so this tab cannot be implemented usefully. The screen
(`screens/network_log.py`) renders a placeholder; `controllers/logs.py` is a
stub returning no entries. Re-implementing likely requires modifying the
egress gateway (sing-box route-logging + a structured output the TUI reads).
Target design (once backend exists): `DataTable` Date / Host (IP or Domain) /
Port / Hits / Status, green/red, sortable; tab badge = new/unseen count (max 3
chars, `99+`), cleared on view; `/` filters inline. See `ui_network_log.md`.

**M4 — Network Rules (per-project + global).**
`controllers/allowlist.py`: load baseline (`allowed_domains.conf` +
`allowed_domains.d/*.conf`, same for ips) and project sets with the reused
parsers; compute merged view with per-entry source (`baseline`/`project`/`both`)
+ per-source category. Per-project tab: `DataTable` with SOURCE / ENTRY / PORTS
/ CATEGORY / OVERLAP. Group rules into **collapsable bound units** by the
rule-merging union key (same exact domain / wildcard suffix / IP network —
mirrors `controller.py`'s exact/suffix/ip_port maps + `union_port_maps`; rules
with different keys, e.g. `*.github.com` vs `api.github.com` or overlapping
distinct CIDRs, stay separate). Collapsed shows the **union** (host + unioned
ports, contributing sources, baseline category) with a `>` gutter arrow; the
unit's sort key is its superset member's value (broadest port set; ties →
baseline). `→` expands to show member rows (also sorted by the active column);
`←` collapses. `e`/`d` on a collapsed bound expands it first. A leading gutter
column holds the arrow (`>`/`v`/blank) so columns stay aligned. A bound never
splits across the table. add/edit/delete apply to **project rows only**. See
`ui_network_rule_per_project.md` §1.
Baseline rows faded. add/edit/delete project-only via a new-page form (`type`
domain/ip/ip-cidr; `overlap:` with type, `-` when none; never blocks). Global
tab: baseline-only editor; `CATEGORY` searchable dropdown (blank=catch-all,
typing new name creates `.d/<name>.conf` + `.d/ips/<name>.conf`, refuse
duplicates); `type` domain/ip/ip-cidr. Write-back preserves comments
(line-oriented replace/insert/delete). No `CONFLICT` column on global.

**M5 — Mounts tab.**
`controllers/mounts.py`: derive the mount table from
`agent-sandbox-start.py`'s `mount_args` construction + entrypoint persist-link
loop (`pi/persist.conf` + per-project `persist.conf`). Columns: CONTAINER PATH
/ HOST SOURCE / MODE / TYPE / single `*` persist flag. `/` filters.

**M6 — Build & Images tab.**
`controllers/images.py`: inventory via `podman image ls`; freshness via
`project_image.expected_image()` vs `podman image inspect`. `DataTable` in two
sections: compulsory (agent-base / `<harness>` / egress-gateway) then
project-level. In-focus row bold. Keys `b:build`, `r:rebuild`,
`R:rebuild all stale`, `l:view log`. Build/rebuild → `build-sandbox-image.py`
subprocess. **Cascade confirmation dialog**: on build/rebuild/delete of an image
with child layers, pop a dialog listing only affected child images (derive from
layering: harness `FROM agent-base`; project `FROM <harness>`); omit
non-affected images (e.g. egress-gateway is not on agent-base). BUILD LOG as a
bottom popup (`l:view log` opens, `esc` closes; `esc:cancel build` during
build sends SIGINT).

**M7 — New Sandbox page.**
Full-page form (no left panel). Fields: project folder (OS-path suggestions /
browse), harness dropdown from `HARNESS_LAYER_DIR/*/Containerfile`, egress
checkbox (default on), ipv6 checkbox (default off). No `--base-image`, no
`exec`, no preview/id/image/no-go lines. Errors (no-go via
`inside_sandbox_dir()`, invalid harness, unreadable folder) → message box
below the form; `enter:create` dims on error. `enter:create` registers profile
+ starts (auto-build) + hands tty over.

**M8 — Admin `:` commands + polish.**
`controllers/admin.py`: `:build …`, `:gateway start/stop/restart`, `:gc-instances`,
`:image prune`, `:status` — subprocess wrappers, inline confirm for destructive.
Top-right gateway indicator (`podman inspect egress-gateway`). Final polish
pass: alignment, colors, bold focus, `99+` caps, new-count badge clear-on-view,
consistent keybar per screen, `esc` semantics, help (`?`).

## 4. Notes / decisions

- **TTY handover** for `enter`/create (start): the TUI must suspend its
  alternate screen, run the subprocess attached to the real tty, then restore.
  Textual: use `app.run_screen` exit + `subprocess.run` in foreground, or
  `os.system` after `app.stop`/suspend. Verify the start script's `-i -t`
  tty detection still works when invoked this way. (`exec` does **not** hand
  over — it copies the command to the clipboard; see M2.)
- **Profile cache location**: `~/.config/agent-sandbox/sandboxes.json` (XDG) is
  cleaner than inside the repo; pick one and document. Key entries by
  `project_identity(path)[1]`.
- **Per-sandbox scoping**: the right pane reads the selected sandbox's
  project-id to scope Network Log / Network Rules / Mounts. Switching sandbox
  repopulates only the right pane.
- **Don't edit `settings.json` / `models.json` / `secrets.env`** from the TUI
  (view only).
- **Commit per milestone** with clear messages; keep the branch on `master`
  only if the user wants — otherwise work on a branch. Ask if unsure before
  pushing.

## 5. Out of scope for this pass

- Editing harness config / secrets.
- A second harness beyond `pi` (the harness dropdown auto-discovers, so it
  works for free, but only `pi` is wired/tested).
- Automated tests beyond import/smoke checks.
