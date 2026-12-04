# TUI Design

This document records **every design decision and piece of user feedback** for
the `agent-sandbox` TUI, in enough detail that the same layout and interactions
could be reimplemented in another framework (e.g. Ratatui). It is written in
plain English with step sequences and ASCII illustrations.

Where it conflicts with the older `ui_*.md` mockups, this document is correct.

---

## 1. Screen layout

Three vertical bands: a top bar, a tab area, and a bottom hint bar.

```
+------------------------------------------------------------------------+
| Agent Sandbox                                    gateway: running       |  top bar
+------------------------------------------------------------------------+
| [Sandboxes]   [Network Rules (Global)]   [Build & Images]              |  top tab bar (L0)
+--------------------------+---------------------------------------------+
| >  NAME           HARNESS |  Network Log  Network Rules  Mounts         |  right-pane sub-tabs
|    photo_merge    pi      |                                             |
|    ...            ...     |  <active sub-tab content here>              |
+--------------------------+---------------------------------------------+
| c:create  d:delete  space:start/stop  s:shell  i:info  r:refresh |  per-tab actions
| ctrl-c:exit  /:search  g:gateway  esc:back                             |  global commands
+------------------------------------------------------------------------+
```

The bottom hint bar is **two left-aligned lines**:
- **Line 1** = the actions of the focused tab/panel (swaps on every focus change).
- **Line 2** = global commands, always the same: `ctrl-c:exit  /:search  g:gateway  esc:back`.

There is **no always-visible input line**. `/`, `:`, `?` each open a popup
overlay (section 4).

---

## 2. Bottom hint bar

### Decision
- Two lines, docked at the bottom, both left-aligned.
- Line 1: per-tab actions; updated on **every focus change** (in Textual,
  `App.focused` is not reactive, so listen to `DescendantFocus`, not
  `watch_focused`).
- Line 2: global commands `ctrl-c:exit  /:search  g:gateway  esc:back`.
- **Per-tab keys are bound on that tab's widgets, never on the App**, so a
  tab's actions can't fire from another tab (e.g. `space:start/stop` on the Global tab).
- `?:help` is **not** shown in the bar, but `?` still opens the help popup.
- `esc:back` is global (section 9).

### Contextual hints by location
| Focus | Left hint |
|---|---|
| Sandbox list | `c:create  e:edit  d:delete  space:start/stop  s:shell  i:info  r:refresh` |
| Right pane — Network Rules | `c:create  e:edit  d:delete  space:expand  A:expand all  s:sort` (`A:collapse all` once everything is expanded) |
| Right pane — Persist | `a:add suggestion  c:create  d:delete` |
| Right pane — Mounts | `/:filter` |
| Right pane — Network Log | *(empty — placeholder)* |
| Top tab bar / right-pane tab bar | *(empty)* |
| Network Rules (Global) tab | `c:create  e:edit  d:delete  s:sort` |
| Build & Images tab | `b:build  r:rebuild  a:rebuild+children  R:rebuild-stale  p:prune  l:log` |

The sandbox-list hint is **the same whatever the selected sandbox's status**
(`space` starts a stopped one, stops a running one), so the bar never jumps.

### CRUD keys are the same everywhere
`c` create · `e` edit · `d` delete (with a confirm where destructive) — in the
sandbox list (`c` = create sandbox, `d` = remove sandbox), both rules tables,
and anywhere CRUD applies. A key only works in the tab whose hint shows it.
"add" was renamed "create" everywhere. Clashes resolved for `c`: the sandbox
list's `c:clean` moved into the gateway popup; the sort popup's `c:clear` is
now `r:reset`. `a` is unused.

### Inline banner (disallowed actions) vs toast
An action that **can't be done here** (edit a baseline rule from the project
view, shell into a stopped sandbox, build an image with no build here, no
sandbox selected…) shows a **persistent one-line banner directly above the
table**, with the next step as a key:
```
 baseline rules are edited in Network Rules (Global)   o:open it there
 <name> isn't running                                   space:start it
```
It stays until the user acts on it, presses `esc`, moves the cursor, or leaves
the table. Failures (gateway script errors etc.) use the same banner in red.
Toasts are only for fire-and-forget confirmations (`copied: …`, `stopped`).

### Filter indicator
When `/` filters a table, a one-line bar appears **directly above that table**
(hidden otherwise):
```
 FILTER  "docker"  ·  8 of 196 rules  ·  esc clears  ·  / changes
```
It sits on the data it affects, so it's seen and can't be confused with another
tab. `esc` on a filtered table clears the filter first; a second `esc` goes back.

### Notifications
Lower-centre, just above the keybar (not Textual's bottom-right), and markup
is allowed — e.g. `edit baseline rules in **Network Rules (Global)**`.

`/` search filters the frame the user is in: the active top tab, or on
Sandboxes the right-pane sub-tab if focus was there, else the sandbox list.

---

## 3. Sandbox list (left panel)

### Decision
- Three columns: **icon**, **NAME**, **HARNESS**.
- Status is an **icon + row colour**, not a word:
  - `>` green = running
  - `○` yellow = creating  *(half-circle; pick a glyph your framework renders clearly)*
  - `■` red = stopped
- The NAME and HARNESS text use the **same colour** as the icon, so the whole
  row reads as running/stopped/creating.
- **No horizontal scroll.** Column widths are computed from the panel width and
  recomputed on resize; long names **wrap onto extra lines** instead of being
  cut off. (Row height grows to fit.)
- Panel width ~50; `overflow-x: hidden`.
- `HARNESS` is shown in full, never abbreviated.

### Pitfall encountered
Textual's `DataTable` does **not** auto-grow row height for `\n` — you must pass
`height=<wrapped line count>` to `add_row`. Without that, only the first line
shows and the rest is clipped.

---

## 4. Popups for search, help, gateway

### Decision
- `/` → search popup. `?` → help popup. `g` → gateway popup.
- **No `:` command line** (removed). Its useful actions became plain keys:
  | Was | Now |
  |---|---|
  | `:gateway start/stop/restart` | `g` (anywhere) → gateway popup: status + `s` start · `x` stop · `r` restart (stop/restart confirm) |
  | `:image prune` | `p:prune` on Build & Images (confirm) |
  | `:gc_instances` | `c` in the gateway popup: "clean up crashed" (confirm) — runs `egress/gc_sandboxes.py` |
  | `:build …`, `:status` | dropped — Build & Images covers builds |
- `gc_sandboxes.py` is gateway bookkeeping for sandboxes that died without
  their exit cleanup (killed, host crash): for each entry in
  `egress/gateway/sandboxes/<id>/` whose container is gone it removes the
  entry from `sandboxes.json` (frees its WireGuard address — the gateway drops
  the peer), deletes the sandbox's folder, and removes its
  `sandbox-net-<id>` podman network. It doesn't touch images, containers,
  profiles or rules. It is **not run automatically**: a sandbox that's
  starting is registered before its container exists, so an automatic sweep
  could race with a start and cut it off.
- No bottom input line.

---

## 5. Sandbox actions: start, exec, remove

### Decision
- `space` toggles: on a stopped sandbox it **copies the start command**, on a
  running one it stops it (in a worker; the UI doesn't block). `s:shell`
  copies the `podman exec` command (banner `space:start it` if not running).
  The user pastes commands into their own console. The TUI does **not**
  launch/exec directly and does **not** exit. `enter`/`x` do nothing.
- `d:delete` stops the container (if running), `podman rm -f`, unregisters the
  profile. Confirms first.

### start — step sequence
1. Select a stopped sandbox row, press `space`.
2. Build `cd '<project_path>' && python3 '<START_SCRIPT>' --harness <h> [--ipv6] [--bypass-egress]` and copy to clipboard.
3. Notify (toast): `copied (clip.exe): <command>`.

### remove — step sequence
1. Press `d` on a row.
2. Confirm modal.
3. On confirm: stop + `podman rm -f` + `state.remove(id)`. Refresh the list.

> Clipboard on WSL: `clip.exe` works and was verified by reading back the
> Windows clipboard.

---

## 6. Network rules (per-project, right pane)

This is the most complex screen. It renders the merged baseline∪project
allowlist as **collapsable bound units**.

### Columns
| Column | Width | Notes |
|---|---|---|
| arrow | 1 | `>` collapsed multi-bound; `v` expanded first member; ` ` otherwise |
| SOURCE | 9 | `baseline` / `project` — the **whole row's text** is coloured by source: baseline `grey66`, project `gold1` (also inside expanded rows) |
| ENTRY | dynamic | host; wraps at dots; **common suffix bolded** in expanded members |
| PORTS | 10 | port spec |
| FILE | dynamic | `.conf` basename (no path) the rule came from |

### Bound grouping (correctness)
Rules group into a "bound" when their matched host:port traffic **overlaps**:
- Same host, or `*.X` covers any subdomain of X (suffix semantics — `*.docker.com`
  → suffix `docker.com`, which covers `production.cloudflare.docker.com`).
- **AND** their port sets overlap (or either has no port = all ports).

The collapsed row shows the **superset** (broadest) rule. `*.docker.com` is a
real parent of `*.production.cloudflare.docker.com` because the suffix
`docker.com` is broader. **Disjoint ports do NOT group** — `*.amazontrust.com:443`
and `*.amazontrust.com:80` are separate bounds (different traffic).

### Expand / collapse
- `space` toggles the bound under the cursor.
- `A` toggles all multi-bounds (expand all if any collapsed, else collapse all);
  the keybar shows what it will do (`A:expand all` / `A:collapse all`).
- **In place:** the selected row keeps its position on screen even though
  bounds above it grow or shrink (`keep_scroll(anchor=…)`); on a member row
  that collapses, the cursor goes to its bound's parent row.
- Expansion is remembered **per project**: switching sandboxes or tabs and
  coming back shows the same bounds expanded.
- **Arrows are NOT used for expand/collapse** — they are navigation. (Earlier
  versions used right/left to expand/collapse; this conflicted with navigation.)

### Expanded view
- The **parent (superset) row stays first and keeps its value** — the row the
  user expanded doesn't change (members follow, sorted by the active column).
- **Whole-row background, only while expanded**: parent row = stronger indigo
  (`#4b3f8f`, bold white text), member rows = subtle dark indigo (`#262044`,
  `light_steel_blue1` text). Indigo — not blue — so neither is mistaken for
  the (blue) cursor row. Collapsed rows have no background. *(Textual: override
  `DataTable._get_row_style(row_index)`; cell markup can't fill the padding.)*
- The **common suffix** (e.g. `docker.com`) is **bolded** in each member's ENTRY
  so the linkage is visible.
- Folder-tree connectors (`│`/`└`) were tried and **dropped** — they break on
  word-wrapped multi-line rows. Colour + bold suffix is used instead.

### Sorting (both rules tables) — multi-column with priority
- **Every column always takes part** — there is no "off". Default: all asc,
  in column order (ENTRY, SOURCE, PORTS, FILE).
- **Keyboard: `s` opens the sort popup**, listing the columns in priority
  order:
  ```
  ╭ sort ─────────────────────────╮
  │ ▶ 1  PORTS    ▼ desc          │
  │   2  ENTRY    ▲ asc           │
  │   3  SOURCE   ▲ asc           │
  │   4  FILE     ▲ asc           │
  │                               │
  │ space:asc/desc  shift+↑/↓:priority  r:reset
  ╰───────────────────────────────╯
  ```
  `space` flips the selected column; shift+↑/↓ moves it in priority and **the
  selection follows the column** (it never jumps to another row); `r` resets;
  `esc`/`s` closes. Changes apply live. The action panel lists only actions —
  no `↑/↓ select` / `esc close` hints.
- **Mouse:** click a heading = that column becomes priority 1 (asc); clicking
  the primary column again flips it.
- Headers always show direction + priority: `ENTRY ▲1  SOURCE ▲2  PORTS ▲3  FILE ▲4`.
- Bounds are ordered by their superset using all keys; members likewise.
- Global table: domains first, then IPs; within each, the multi-column sort.
- Alternatives considered for keyboard sort: `<`/`>` to cycle the sort column,
  number keys per column. Rejected: neither expresses multi-column priority.
- **Why no "off" state** (explored): with "off", ties among the active columns
  keep the loader's order (file order); with every column always active, ties
  are broken by the next column, so the order is fully determined by what's on
  screen. The gateway treats rules as a set, so file order carries no meaning
  — nothing is lost. Cost: a tuple key of ≤4 strings per row, i.e. nothing at
  a few hundred rules. The real difference is UX: no hidden state and one
  fewer toggle.

### Wrapping (no cut-off)
- ENTRY wraps at dots (cleaner than mid-token hard breaks).
- FILE wraps via `textwrap`.
- Row height = max wrapped lines across cells; passed to `add_row(height=)`.

### Scroll behaviour — CRITICAL (this was a recurring bug)
**Expand/collapse/sort must NOT shift the viewport.** The user keeps their
eye-line; expanded rows below the fold are reached by scrolling.

Four things conspired to break this in Textual's DataTable:
1. `DataTable.clear()` resets `scroll_y` **and `scroll_target_y`** to 0.
2. `move_cursor(scroll=True)` (the default) auto-scrolls to the cursor.
3. `move_cursor(scroll=False)` **still** triggers the `cursor_coordinate` watcher,
   which schedules an **async** `_scroll_cursor_into_view` — this fires *after*
   the user wheel-scrolls, yanking the view back to the top.

4. **The mouse wheel scrolls relative to `scroll_target_y`**, not `scroll_y`.
   This was the real cause of "expand, then wheel → jumps to top": earlier fixes
   restored only `scroll_y`, so the view *looked* right (and headless tests that
   checked `scroll_y` passed) but the first wheel tick computed `0 + 3`.

Also: `Resize` fires when only the *virtual* size changes (e.g. after expand),
so `on_resize` must skip re-rendering when the width hasn't changed.

**The fix (implemented):**
- Save `scroll_y` before `clear()`; record the rows to reveal.
- `move_cursor(row=target, scroll=False)`; override `_scroll_cursor_into_view`
  to no-op while a restore is pending.
- Override `_update_dimensions` (runs on idle, when the new `max_scroll_y` is
  known) and set **both** `scroll_target_y` and `scroll_y` there.
- Target = previous scroll, moved the minimum needed so the cursor row — or, on
  **expand, the whole bound** — is visible (never pushing its first row off the
  top). Expanding a row at the bottom edge scrolls just enough to show all its
  members; expanding one with room below doesn't move the view.

In a Ratatui port, a custom widget has full control over scroll state, so this
is straightforward — just don't auto-scroll on expand, and preserve the scroll
offset across re-renders.

### Row gap
**Not implemented.** Textual's DataTable has no row-gap option, and the Tree
strips trailing whitespace. A custom widget (or Ratatui) can add per-row
vertical padding. *(Desired: ~1 blank line between rows for readability.)*

---

## 7. Network rules (global) — top tab

### Decision
- **No domain/ip toggle** — domains and IPs show together (domains first).
- **No KIND column.** Colour tells them apart:
  - domains = **cyan**
  - IPs = **medium_purple1** (lavender `#af87ff`; magenta was rejected as too red)
  - `@`-placeholders (e.g. `@wsl-host`) = **orange1** (not an IP)
- Columns: ENTRY (dynamic) | PORTS (fixed 12) | FILE (dynamic). ENTRY + FILE
  fill the screen width; fixed columns stay fixed.
- No panel title (the tab name says it). Sorting as in section 6 (`s` popup,
  header click).
- FILE column shows the `.conf` basename (no path).
- Bottom hint: `c:create  e:edit  d:delete  s:sort`.
- Baseline CRUD also refreshes the per-project rules view (it merges baseline).
- `c:create` / `e:edit` open the rule form; on save the table refreshes, and
  the created/edited rule is **selected and scrolled to the middle of the
  view** (both rules tables; the per-project one expands its bound if
  needed), with focus back on the table.

### Rule form (create / edit, both tables)
```
╭ create rule ──────────────────────────────────────────────╮
│ Type                      domain                        ▼ │
│ Entry                     example.com                     │   type = ip:
│ Ports                     443, 8000-8100                  │   [192.168.1.1     ] / [32]
│ Category                  ai-providers                    │   (Global only)
│                                                           │
│ enter:create  space:select type                           │
╰───────────────────────────────────────────────────────────╯
```
- Type is a dropdown (`domain` / `ip`); no overlap line.
- IP entry = a normal address box + `/` + a prefix box. The prefix shows a
  faded `32` placeholder that is **display only** — an empty prefix writes
  the bare address. Typing `/` in the address jumps to the prefix; backspace
  in an empty prefix goes back. Non-IPv4 entries (`@wsl-host`) edit as plain
  text.
- **Ports are required**: the gateway skips a rule without ports ("allows
  nothing"), so the form says so instead of saving a no-op rule.
- **Category** (Global only; was "File"): blank = the catch-all file; a new
  name creates `allowed_domains.d/<name>.conf` + `allowed_ips.d/<name>.conf`;
  existing names are suggested inline.
- **Changing the type on edit moves the rule to the other file** (an ip rule
  always lands in `allowed_ips*`). This was a bug: edit used the old type's
  file, so an ip line was written into a domains file.
- **Every write is checked with the gateway's own loaders first**
  (`merge_allowlist.load_domain_set` / `load_ip_port_map` on the would-be file
  content), then written atomically. The TUI can't save a file the gateway
  can't load; duplicates are refused.
- **Delete asks first** (both tables), showing the rule and its file.
- **A file broken by hand** (the gateway rejects the whole allowlist): both
  tables show a sticky red banner `<file>:<line> can't be loaded: <reason>
  x:delete that line` (confirm shows the line) instead of crashing. It stays
  when the cursor moves; fixing the file removes it.

### Column-fill rule (applies to all tables)
- **Fixed** columns (SOURCE, PORTS, KIND, STATUS, HARNESS, arrow, STATE, SIZE,
  BUILT, SECTION, MODE, TYPE, PERSIST) keep a constant width.
- **Dynamic** columns (NAME, ENTRY, FILE, CATEGORY, IMAGE, CONTAINER PATH,
  HOST SOURCE) expand to fill the remaining width, split by weight.
- Recomputed on mount and on resize.

### Column inventory
| Table | Columns (fixed/dynamic) |
|---|---|
| Sandbox | icon(f) NAME(d) HARNESS(f) |
| Per-project rules | arrow(f) SOURCE(f) ENTRY(d) PORTS(f) FILE(d) |
| Global rules | ENTRY(d) PORTS(f) FILE(d) |
| Build & Images | IMAGE(d, tree-indented) STATE(f) SIZE(f) BUILT(f) SECTION(f) |
| Mounts | CONTAINER PATH(d) HOST SOURCE(d) MODE(f) TYPE(f) PERSIST(f) |

---

## 8. Directional navigation (arrows)

Principle: **arrows are logical and hierarchical; never randomly jump focus.**

### Levels
- L0: top tab bar (Sandboxes / Network Rules (Global) / Build & Images).
- L1: Sandboxes tab splits into left sandbox list and right pane (Network Log /
  Network Rules / Mounts sub-tabs).
- L2: a table/tree.

### Rules
- **UP** → parent tab bar. Table row 0 → its containing tab bar. Right-pane
  table row 0 → right-pane tab bar. Right-pane tab bar → top tab bar.
- **DOWN** → first child (active tab's table). **The table keeps its previous
  selection** — leaving and re-entering a table (or switching tabs) returns to
  the same row; only an out-of-range cursor falls back to the first data row.
  Top tab bar → active tab's primary table. Right-pane tab bar → active
  sub-tab's table.
- **RIGHT** → right sibling / into the right pane. Sandbox table → right-pane
  tab bar. Right-pane tab bar → next sub-tab. Top tab bar → next top tab.
- **LEFT** → left sibling / out of the right pane. Right-pane table → right-pane
  tab bar. Right-pane tab bar → previous sub-tab; at the leftmost (Network Log)
  → sandbox table. Top tab bar → previous top tab.
- **DOWN at the last row stays** (no auto-jump to a sibling).
- **Tab / Shift+Tab** still work as a fallback.

### `esc:back` (global)
- If a modal is open, it closes the modal.
- Otherwise: focus → parent tab bar. Right-pane table → right-pane tab bar;
  elsewhere → top tab bar. (Already on the top tab bar → nothing.)

---

## 8b. Tab bars don't wrap

← on the first tab and → on the last do nothing (Textual's `Tabs` wraps by
default). Exception: ← on the right pane's first sub-tab (Network Log) exits to
the sandbox list.

## 8c. Popups

Every popup (forms, search, command, help, confirm, info, sort) shares one base:
- `esc` closes it and returns to **exactly the same tab + widget**. The escape
  binding is a *priority* binding on the popup so the key is consumed there —
  otherwise the same keypress also reaches the app's `esc:back` and moves focus
  to the tab bar. (An open dropdown closes first.)
- **One layout for every popup** (`widgets/form.py`): width 80; one row per
  field with a fixed 26-col label column (label highlighted when its row has
  focus) and a blank line between rows; then the **action panel** in the
  keybar's style (`enter:create  space:select type`) — actions only, no
  `esc`/`↑↓`/`tab` hints.
- **Errors never shift the form.** `Popup.show_error(msg, field)` focuses the
  bad field, turns its row's label red, and shows a red box (plain text, no
  ✗/✓) **directly under that field, drawn over the rows below** — an overlay
  (`overlay: screen`) inside the box, so it takes no layout space; it's shifted
  from its natural spot (the box's content bottom-left) to the field. The box
  hides when focus moves to another row (it would cover it) — the label stays
  red — and everything clears as soon as the field is edited.
  ```
  │ Entry                     [bad..domain           ]          │
  │ Ports                     ╭──────────────────────────────╮  │  <- over Ports
  │                           │ Invalid domain: bad..domain  │  │
  │ enter:create  space:se…   ╰──────────────────────────────╯  │
  ```
  Alternatives considered: a reserved blank error line (never shifts, but
  always costs a line and sits far from the field); a second popup under the
  form (detached from the field). Pitfalls: an `absolute` widget mounted on
  the *screen* still counts in the screen's `align: center middle`, moving the
  whole box by a line; and an overlay's region isn't known until after a
  render, so its offset is computed, not measured.
- `↑`/`↓` move between rows (skipping hidden fields); with nothing focused,
  `↓`/`↑` focus the first field. `tab` cycles the fields and **wraps** to the
  first.
- Dropdowns: `space` opens and `space` selects (closes); ←/→ do nothing.
- **`enter` only ever confirms the form.** It never opens a list and never
  picks from an open one: in an open dropdown, enter closes it *unchanged*
  and submits. Picking is `space` (and `tab` in the folder list).
- The keybar isn't touched while a popup is open (focus returns to the same
  widget on close, and that restore fires no new focus event).

### Create sandbox
```
╭ create sandbox ───────────────────────────────────────────────────────────╮
│ Project folder            /home/user/agent-sandbox/tu                     │
│                           ┌ tui-design/ ┐  <- folder dropdown (overlay)   │
│                           │ tui-go/     │                                 │
│                           └ tui-python/ ┘                                 │
│ Harness                   pi                                            ▼ │
│ Route via Egress Gateway  [x]                                             │
│ Enable IPv6               [ ]                                             │
│                                                                           │
│ enter:create  space:toggle/select                                         │
╰───────────────────────────────────────────────────────────────────────────╯
```
- Folder placeholder is the home dir (`/home/user`); `tab` in the empty box
  fills it in; otherwise `tab` accepts the inline completion.
- Matching sub-folders appear in a dropdown under the box: `↓` enters it,
  `space` or `tab` picks one (fills the path, closes the list, cursor back in
  the box at the end — the user keeps typing and the list reopens for the new
  text).
  `↑` on the first item returns to the box; `esc` closes only the list.
- No hint text; checkbox labels carry no description.
- Create registers the sandbox and refreshes the list with the cursor on the
  new row; **nothing is copied** (`space` on it copies the start command).

### Edit sandbox (`e` on the sandbox list)
Same popup in edit mode: the folder is shown (fixed); harness, **Route via
Egress Gateway** and **Enable IPv6** can change (`enter:save`). The profile is
updated; the new settings apply the next time the sandbox starts.

### Persist (right-pane sub-tab, after Mounts)
```
 STATE     NAME             CONTAINER PATH                  FROM      NOTE
 kept      pi-web-access/   /opt/pi-agent/pi-web-access/    harness
 kept      ext-state/       /opt/pi-agent/ext-state/        project
 not kept  notes.json       /opt/pi-agent/notes.json        last run  file
```
- Kept = the merge of `<harness>/persist.conf` (harness default, read-only
  here) and `project_mounts/<id>/<harness>/persist.conf` (per project).
- **not kept** = what the last run wrote in /opt/pi-agent and lost — the start
  script saves its exit report to `project_mounts/<id>/<harness>/.persist_report.tsv`
  (`name\ttype\tfiles\tkb`, type = dir | file | relinked).
- `a` adds the selected suggestion to the project file; `c` creates an entry
  (store name → container path auto-filled under /opt/pi-agent, folder
  checkbox); `d` removes a project entry (confirm; the saved data stays on
  disk). `d` on a harness default shows a banner pointing at that file.
- Every change is validated with the start script's own `read_persist`
  (forbidden names like settings.json/npm, already-mounted entries, conflicts
  between the two files) before writing, and applies at the next start.

## 8d. Build & Images tree

Images show the layering as a tree with box-drawing connectors (no flat mode,
no panel title):
```
localhost/sandbox-base:latest
├─ localhost/pi:latest                      (FROM sandbox-base)
│  └─ localhost/pi/<project>:<tag>          (FROM ${AGENT_IMAGE} = harness)
└─ localhost/claude:latest
localhost/egress-gateway:latest             (independent root, FROM debian)
```
Long refs wrap; continuation lines continue the `│` guides.
- Project images are built with `build_project_image.py --project=<id>`
  (the id starts with `--`, so it must use the `=` form or argparse reads it
  as an option — this was the "project image build error").
- The build log popup shows failures (exit code + last output line) in the
  error panel; its action panel (`esc:cancel build`) clears when the build ends.
- Builds of images with child images confirm first, listing the children.
- `a` rebuilds the selected image **and every image built on it**
  (sandbox-base → harness images → their project images), in dependency
  order, after a confirm that lists the queue.

## 9. Focus after actions

**Every TUI edit action returns focus to the previously-focused element** (the
table), not the tab bar. This applies to add/edit/delete in both rules tables,
sandbox stop/remove, and build actions.

In Textual this required: the form modal calls `self.dismiss()` (not
`app.pop_screen()`), and the `push_screen` callback is deferred with
`call_after_refresh` to run *after* the screen's own focus restoration settles
(otherwise the tab bar re-grabs focus).

---

## 10. Gateway status indicator

- Top bar shows `gateway: running` / `stopped` / `?`, coloured green/red/grey.
- Painted **once on launch** (sync first paint).
- Updated live from podman events (section 11), after the gateway popup's
  actions, and on `r`. **No periodic poll.**

### Bug encountered
The original modal-skip guard `self.screen is not self` was always true
(Textual always has a default Screen on the stack), so refreshes were silently
skipped. Replaced with `isinstance(self.screen, ModalScreen)`.

---

## 11. Responsiveness / auto-refresh

- **No polling. Status is pushed by podman events.** A daemon thread holds the
  libpod event stream (`GET /events?stream=true`, container events) open on the
  API socket. Each lifecycle event (create/start/stop/died/remove/…) schedules
  one status reload (~1 ms via the API), **debounced 0.25 s** so a burst
  (create+init+start) is one reload; gateway events also reload the gateway
  indicator. This picks up sandboxes the user starts from their own console.
  - After every (re)connect the app resyncs once (events missed while down).
  - The stream reconnects if the service goes away; the open stream also keeps
    the private podman service alive while the TUI runs.
  - Measured: a container start shows in the list within ~1 s.
  - CLI-only fallback (no socket): no live push; status reloads on launch,
    Sandboxes-tab entry, `r`, and after TUI actions.
- Every reload preserves the cursor row and focus.
- Every edit action refreshes its own table immediately (rules add/edit/delete,
  sandbox stop/remove, build completion, gateway commands) — so there is no
  stale data.

### Never block the UI on podman
- Each podman **CLI** call costs ~170–280 ms on rootless WSL (process start +
  state load), even `podman version`. The **libpod REST API** on the user
  socket answers the same queries in ~0.2–12 ms.
- **How the socket works:** `podman system service` is a long-running podman
  process that does the expensive setup once, then listens on a unix socket
  (a file-path endpoint for local IPC) and speaks HTTP — the libpod REST API.
  The TUI sends e.g. `GET /v4.0.0/libpod/containers/json?all=true` and gets
  JSON back. It runs as the user, with exactly the rights of their own
  `podman` CLI.
- **No system modification.** `tui/podman.py` picks the first socket that
  answers: an explicit `$AGENT_SANDBOX_PODMAN_SOCK` / `$CONTAINER_HOST`; the
  user's standard socket if podman.socket *already* runs (never enabled by
  us); otherwise a **private service the TUI starts itself**:
  `podman system service --time=20 unix://$XDG_RUNTIME_DIR/agent-sandbox/podman-<pid>.sock`
  (dir 0700, per-user tmpfs, wiped at logout/reboot; no systemd unit).
  - One service per TUI process: two open TUIs never share a socket, so one
    exiting can't stop the other's service. Socket files of dead TUI
    processes are swept when a TUI starts its service.
  - Started in the background at launch (~0.3 s); calls use the CLI until it
    answers, then switch to the API.
  - Stopped on TUI exit (atexit). If the TUI is killed, it exits after 20 s
    idle. If it exits while the TUI is open, the next call falls back to the
    CLI and a new service is started.
- Both paths return the same JSON shapes (verified identical results).
- Every podman / `clip.exe` / admin-script call runs in a worker thread
  (`App.run_bg`); the UI updates when it returns. Stop/remove/admin show a
  "stopping…" notice.
- First paint comes from the profile cache (status `·` grey) — no podman wait.
- `/` on the sandbox list filters the loaded rows in memory.
- Status and gateway workers use **separate worker groups**: an `exclusive`
  worker cancels every worker in its group, so sharing the default group made
  `r` silently cancel the status reload.

### Hangs fixed
- `list_rows` called `podman ps` **per profile** → one call for all profiles.
- `on_data_table_row_highlighted` fired for every DataTable → a
  highlight→sync→re-render→highlight storm. Fixed by only reacting to the
  sandbox table + a `set_project`/`set_profile` no-op guard for unchanged ids.

### `podman events`
Rootless `podman events --format json --filter type=container` was tried under
WSL: returns immediately with no stream. The **API** event stream on the
podman service socket works (verified: all lifecycle events arrive ~0.25 s
after the change) — that's what the TUI uses.

---

## 12. Why not a Tree widget (for the rules)

A Tree was tried to get no-shift expand. **It doesn't work for a columnar table:**
- The Tree **strips newlines from node labels** (truncates at the first `\n`) →
  wrapping ENTRY/FILE is impossible; long values are cut off.
- It **strips trailing whitespace** → no row gap via label content.
- The **toggle glyph only appears on expandable nodes** → leaf and parent labels
  land at different x; column alignment requires fighting the glyph (custom glyph
  via `ICON_NODE`/`ICON_NODE_EXPANDED`, prefixing leaves, etc.).

The DataTable (with the scroll-preservation fix in section 6) supports
multi-line wrapped cells and is the right choice in Textual. In Ratatui, a
dedicated tree-list widget (like `tui-treelistview`) handles columns + expand +
scroll natively and would be the right choice.

---

## 13. Files (Textual implementation)
| File | Role |
|---|---|
| `tui/app.py` | App shell, bindings, contextual keybar, arrow-nav dispatch, async refresh, sandbox actions, overlay wiring |
| `tui/widgets/keybar.py` | Two-segment bottom hint bar |
| `tui/widgets/navigable_table.py` | `NavigableDataTable` — arrow focus hand-off at table edges, scroll keep / centre |
| `tui/widgets/form.py` | Shared popup layout: `row()`, `FieldError`, `ErrorPanel` (build log only), `ActionPanel`, `PlainCheckbox`, `SpaceSelect`, `IPv4Field` |
| `tui/screens/rule_file_error.py` | Sticky banner + `x:delete that line` for a rules file the gateway can't load |
| `tui/controllers/persist.py`, `tui/screens/persist.py` | Persist sub-tab: kept entries, last-run suggestions, add/create/delete |
| `tui/widgets/popup.py` | `Popup` base: priority esc, enter = submit, ↑/↓ row navigation |
| `tui/widgets/banner.py` | `InlineBanner` — persistent "can't do that here" line with a next-step key |
| `tui/screens/rule_form.py` | Create/edit rule form (both rules tables) |
| `tui/screens/main_layout.py` | `SandboxList` (icon/NAME/HARNESS, wrapped) + `RightPane` (sub-tab bar with LEFT-exit) |
| `tui/screens/overlays.py` | `SearchOverlay` / `HelpOverlay` / `GatewayPopup` popups |
| `tui/screens/network_rule_per_project.py` | Rules DataTable: bounds, expand/collapse, scroll-preserve, sort, wrapping, highlight |
| `tui/screens/network_rule_global.py` | Global rules DataTable (FILE, sort, colours, placeholder) |
| `tui/screens/build_images.py` | Build images table |
| `tui/screens/mounts.py` | Mounts table |
| `tui/sorting.py` | Reusable multi-column `SortEngine` (not yet wired to DataTable) |
| `tui/textutil.py` | `wrap_lines`/`wrap_cell`/`fit_columns` |

---

## 13b. Colours (explored — proposal, not implemented)

Goal: readable on dark *and* light terminals, and for colour-blind users.

Facts that shape it:
- Terminals report their background via **OSC 11** (`ESC ] 11 ; ? BEL` →
  `rgb:RRRR/GGGG/BBBB`); most modern ones (Windows Terminal, iTerm2, kitty,
  WezTerm, GNOME/VTE, xterm) answer, some (older conhost, some tmux setups)
  don't — need a timeout + fallback (`COLORFGBG` env, else assume dark).
- Textual renders truecolor from its theme; it can also be told to use the
  terminal's 16 ANSI colours (`ansi_color`), which follow the user's terminal
  theme — automatically right for light/dark, but the hues are whatever the
  theme says (red and green may be close).
- ~8% of men have red-green colour deficiency (deutan/protan); our current
  meanings lean on red/green (stopped/running, error/ok) and gold/grey.

Options:
1. **Follow the terminal (ANSI 16).** Zero config, always matches the
   background. Weak control over contrast and colour-blind safety.
2. **Two built-in themes (dark/light), picked by OSC 11**, using the
   **Okabe–Ito** palette (designed for colour-blind readers): blue `#0072B2`,
   vermillion `#D55E00`, bluish-green `#009E73`, orange `#E69F00`, sky
   `#56B4E9`, reddish-purple `#CC79A7`, yellow `#F0E442`. Each role gets the
   variant that meets WCAG contrast ≥ 4.5:1 on that background.
3. **Derived:** read the background, then compute each role's colour in
   OKLCH by fixed hue with lightness solved for ≥ 4.5:1 contrast against the
   actual background. Works on any custom background; more code to get right.

Recommendation: **2, with 3's contrast check as a test** (not runtime): a
unit test computes contrast of every role colour against both backgrounds.
Plus, always pair colour with a second cue — already true for status (▶/■/◐
icons), rule source (the SOURCE column), errors (red label + boxed text).
Roles to map: running / stopped / creating, baseline / project, domain / ip /
keyword, error, warning banner, expanded-bound backgrounds, cursor. Status
would become running = bluish-green + ▶, stopped = vermillion + ■ (distinct
for deutan/protan by lightness, not just hue). A `t` key (or setting) to
override the detected theme.

## 14. Pitfalls log (framework-specific, for the Ratatui port)

- **DataTable.clear() resets scroll_y AND scroll_target_y** — restore both; the
  wheel scrolls from `scroll_target_y`.
- **move_cursor auto-scrolls async** even with `scroll=False` (via the
  cursor_coordinate watcher) — suppress `_scroll_cursor_into_view`.
- **Row dimensions update on idle** — restore scroll in `_update_dimensions`,
  otherwise `max_scroll_y` is stale and the value gets clamped.
- **Resize fires on virtual-size changes** — guard re-render on width change.
- **Never run podman on the UI thread / in on_resize** — hidden tabs resize when
  shown; Build & Images ran ~2s of podman calls on every tab switch. Load in a
  worker with one `podman images --format json`; resize re-renders the cache.
- **DataTable doesn't auto-grow row height for `\n`** — pass `height=` to `add_row`.
- **Tree strips newlines + trailing whitespace** — can't wrap or gap via labels.
- **App-level modal guard** — `screen is not self` is always true; use
  `isinstance(screen, ModalScreen)`.
- **`enter` on a DataTable** is consumed by row-select — route start through
  `on_data_table_row_selected`.
- **Instance `_on_key` override isn't dispatched** — subclass the widget instead.
- **`action_previous_tab` override** on ContentTabs works as an instance attribute
  (action dispatch uses getattr), but must be deferred via `call_after_refresh`
  because the child isn't mounted during `on_mount`.
- **Column auto-width in DataTable** = content width, not fill — compute widths
  from the container size and set `column.width` manually; recompute on resize.
- **`parse_port_spec` returns a list**, not a frozenset — convert to `set` before
  `isdisjoint`.

---

## 15. Tests

`tui-python/tests/` — dependency-free headless suites (Textual Pilot):
```
.venv/bin/python tests/run.py              # UI suites (navigation, sandboxes, rules, global/build)
.venv/bin/python tests/run.py --podman     # + podman integration (throwaway alpine containers)
.venv/bin/python tests/run.py rules        # only suites matching a word
```
- UI suites never change real state: stop/remove/clipboard/admin scripts and
  profile registration are stubbed at the lowest level, so the real popups,
  confirms and flows still run.
- The podman suite checks api == cli results, the private-service lifecycle,
  stop/rm, and that a container start/remove updates the list via events.

## 16. Still needs live manual testing
- Clipboard paste of start/exec in a real WSL terminal.
- The live feel of arrow navigation at every edge.
- Real container-status auto-refresh preserving the cursor row and not stealing
  focus while typing in a form.
- Wheel-scroll after expand/collapse in a real terminal (root cause was
  `scroll_target_y`; verified headless by posting real MouseScroll events).
