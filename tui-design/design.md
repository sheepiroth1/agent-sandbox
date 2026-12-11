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
| >  NAME           HARNESS |  Network Log  Network Rules  Mounts  Config |  right-pane sub-tabs
|    photo_merge    pi      |                                             |
|    ...            ...     |  <active sub-tab content here>              |
+--------------------------+---------------------------------------------+
| Couldn't stop photo_merge: ...                                         |  message line (errors /
| c:create • e:edit • d:delete • space:start/stop • s:shell • i:info          |  warnings; hidden if none)
| ctrl-c:exit • /:search • f5:refresh • g:gateway • S:settings • esc:back |  global commands
+------------------------------------------------------------------------+
```

Above the bar, the **message line** shows errors and warnings (section 2);
it takes no space while empty.

The bottom hint bar is **two left-aligned lines**:
- **Line 1** = the actions of the focused tab/panel (swaps on every focus change).
- **Line 2** = global commands, always the same: `ctrl-c: exit • /: search • g: gateway • S: settings • esc: back`.

There is **no always-visible input line**. `/`, `:`, `?` each open a popup
overlay (section 4).

---

## 2. Bottom hint bar

### Decision
- Two lines, docked at the bottom, both left-aligned.
- Line 1: per-tab actions; updated on **every focus change** (in Textual,
  `App.focused` is not reactive, so listen to `DescendantFocus`, not
  `watch_focused`).
- Line 2: global commands `ctrl-c: exit • /: search • g: gateway • S: settings • esc: back`.
- **Per-tab keys are bound on that tab's widgets, never on the App**, so a
  tab's actions can't fire from another tab (e.g. `space:start/stop` on the Global tab).
- `?:help` is **not** shown in the bar, but `?` still opens the help popup.
- `esc:back` is global (section 9).

### Format
Every action bar — both keybar lines, popup action panels, the message
line's keys, notes, the help popup — is `c: create • e: edit • d: delete`:
key bold in the key colour, `: `, action text, a dim ` • ` between entries
(§13b, `widgets/form.actions_markup`).

### Contextual hints by location
| Focus | Left hint |
|---|---|
| Sandbox list | `c: create • e: edit • d: delete • space: start/stop • s: shell • i: info` |
| Right pane — Network Rules | `c: create • e: edit • d: delete • space: expand • A: expand all • s: sort` (`A:collapse all` once everything is expanded) |
| Right pane — Config | `d: undo` |
| Right pane — Mounts | *(empty; `/` search is global)* |
| Right pane — Network Log | `s: sort` (`/` search is global) |
| Top tab bar / right-pane tab bar | *(empty)* |
| Network Rules (Global) tab | `c: create • e: edit • d: delete • s: sort` |
| Build & Images tab | `b: build • r: rebuild • a: rebuild+children • R: rebuild-stale • p: prune • l: log` |

`f5: refresh` is global (second line): it reloads only the part the user is
in and says which (`refreshed network log`). The gateway status is always
reloaded. It is generic: a widget takes part by defining
`refresh_view(self) -> str` (reload, return its name). F5 walks up from the
focused widget to the first one with `refresh_view`; on a tab bar it takes the
first one in that bar's active tab (`App._refresh_target`). A new tab only
needs `refresh_view` on its widget. Today: sandbox list, Network Log, Network
Rules, Mounts, Config (`refreshed config`), Network Rules (Global), Build & Images. On Build & Images every `b` and
`r` asks first (the gateway, an image others are built on, or a per-project
image alike).

The sandbox-list hint is **the same whatever the selected sandbox's status**
(`space` starts a stopped one, stops a running one), so the bar never jumps.

### CRUD keys are the same everywhere
`c` create · `e` edit · `d` delete (with a confirm where destructive) — in the
sandbox list (`c` = create sandbox, `d` = remove sandbox), both rules tables,
and anywhere CRUD applies. A key only works in the tab whose hint shows it.
"add" was renamed "create" everywhere. Clashes resolved for `c`: the sandbox
list's `c:clean` moved into the gateway popup; the sort popup's `c:clear` is
now `r:reset`. `a` is unused.

### Message line (errors, warnings) vs toast
Errors and warnings go to **one full-width message line just above the
keybar, on every tab** (`widgets/banner.py`) — it used to be a banner above
each table, which was easy to miss. Red = error (a failed operation, a rules
file the gateway can't load); yellow = warning / "can't do that here" (edit a
baseline rule from the project view, shell into a stopped sandbox, no sandbox
selected…), with the next step as a key:
```
 baseline rules are edited in Network Rules (Global)   o:open it there
 <name> isn't running                                   space:start it
```
It stays until the user acts on it, presses `esc`, moves the cursor in the
table it's about, or leaves that table. **Sticky** messages (a broken rules
file) stay until fixed / deleted / `esc`; while their table isn't on screen
they're hidden and come back with it. `notify(severity="error"|"warning")` is
routed here too.
**Toasts are only for transient confirmations** (`copied: …`, `stopped`,
`rule created`).

### Paths in messages
Every path in a message is **copy-pasteable from any working directory**:
absolute, with the home folder as `~`
(`~/agent-sandbox/network_rules/global_rules/allowed_domains.conf:12`), never
relative (`global_rules/…`) — `paths.shown()`.

### Filter indicator
When `/` filters a table, a one-line bar appears **directly above that table**
(hidden otherwise):
```
 FILTER  "docker"  ·  8 of 196 rules  ·  esc clears  ·  / changes
```
It sits on the data it affects, so it's seen and can't be confused with another
tab. `esc` on a filtered table clears the filter first; a second `esc` goes back.

### Notifications (toasts)
Lower-centre, just above the bottom area (not Textual's bottom-right), and
markup is allowed. Confirmations only (see the message line above).

`/` search filters the frame the user is in: the active top tab, or on
Sandboxes the right-pane sub-tab if focus was there, else the sandbox list.

---

## 3. Sandbox list (left panel)

### Decision
- Three columns: **icon**, **NAME**, **HARNESS**.
- Status is an **icon + row colour**, not a word (§13b):
  - `●` green = running
  - `◐` orange = creating  *(half-circle; pick a glyph your framework renders clearly)*
  - `○` red = stopped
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
  | `:gateway start/stop/restart` | `g` (anywhere) → gateway popup: status + `s` **toggles** (stop when running, start otherwise) · `r` restart (stop/restart confirm) |
  | `:image prune` | `p:prune` on Build & Images (confirm) |
  | `:gc_instances` | `c` in the gateway popup: "clean up crashed" (confirm) — runs `egress/gc_sandboxes.py` |
  | (new) | `l` in the gateway popup: the gateway log (`controller.log`) in a scrollable popup |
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
  copies the `podman exec` command (message `space:start it` if not running).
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
| PROTO | 7 | `tcp`, `udp` or `tcp,udp`; `-` for a rule without one (it allows nothing) |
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
  in column order (ENTRY, SOURCE, PORTS, FILE, PROTO).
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
- Headers always show direction + priority: `ENTRY ▲1  SOURCE ▲2  PORTS ▲3  FILE ▲4  PROTO ▲5`.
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
**Every column whose value comes from user input wraps** — nothing is cut off
(this was a bug: `test-tui-add.com:80,443,88-1111` lost its ports).
- ENTRY wraps at dots (cleaner than mid-token hard breaks).
- PORTS wraps after commas, so a port or range is never split
  (`textutil.wrap_ports`) — both rules tables.
- FILE wraps via `textwrap`; so do the Mounts paths (CONTAINER PATH, HOST
  SOURCE) and the Config ENTRY / CHANGE.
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
- Columns: ENTRY (dynamic) | PORTS (fixed 12) | PROTO (fixed 7) | FILE (dynamic). ENTRY + FILE
  fill the screen width; fixed columns stay fixed.
- No panel title (the tab name says it). Sorting as in section 6 (`s` popup,
  header click).
- FILE column shows the `.conf` basename (no path).
- Bottom hint: `c: create • e: edit • d: delete • s: sort`.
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
│                           ╭ ai-providers ╮ <- dropdown     │
│ enter:create  space:select type  tab:next  shift+tab:prev │
╰───────────────────────────────────────────────────────────╯
```
- Type is a dropdown (`domain` / `ip`); no overlap line.
- IP entry = a normal address box + `/` + a prefix box. The prefix shows a
  faded `32` placeholder that is **display only** — an empty prefix writes
  the bare address. Typing `/` in the address jumps to the prefix; backspace
  in an empty prefix goes back. Non-IPv4 entries (`@wsl-host`) edit as plain
  text.
- **Protocol** (below Ports): a space-select of `tcp`, `udp`, `tcp,udp`. No
  default: it starts on "choose" and the form refuses to save until one is
  picked (a rule without a protocol allows nothing). Written as
  `:<ports>/<protocol>`. Editing a rule reads the suffix back into this field.
- **Ports are required**: the gateway skips a rule without ports ("allows
  nothing"), so the form says so instead of saving a no-op rule.
- **Domains are checked in the TUI, in plain English** (`check_domain`)
  before the gateway's own check, whose messages are technical: `tui_add.com`
  gives `a domain can't contain _ (underscore) — use letters, digits, dots
  and hyphens only, e.g. tui-add.com`, not `Invalid internationalized
  domain: tui_add.com`. Also covered: `http://` or a path, a port after the
  domain, spaces, a `*` anywhere but the start, `..`, a part starting or
  ending with `-`, length limits. Anything else the gateway still rejects
  shows `not a valid domain name: <entry>`.
- **Ports are checked in the TUI**: only digits, `,`, `-` and spaces can be
  typed, and `check_ports` explains a bad spec in plain words (`port out of
  range (1-65535): 70000`, `range goes backwards: 90-80`) — never a Python
  message like `invalid literal for int()`.
- **Category** (Global only; was "File"): blank = the catch-all file; a new
  name creates `allowed_domains.d/<name>.conf` + `allowed_ips.d/<name>.conf`.
  Existing names come as ghost text and a dropdown (an AssistInput, like the
  project folder — section 8c).
- **Changing the type on edit moves the rule to the other file** (an ip rule
  always lands in `allowed_ips*`). This was a bug: edit used the old type's
  file, so an ip line was written into a domains file.
- **Every write is checked with the gateway's own loaders first**
  (`merge_allowlist.load_domain_set` / `load_ip_port_map` on the would-be file
  content), then written atomically. The TUI can't save a file the gateway
  can't load; duplicates are refused.
- **Delete asks first** (both tables), showing the rule and its file.
- **A file broken by hand** (the gateway rejects the whole allowlist): both
  tables show a sticky red message `<file>:<line> can't be loaded: <reason>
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
| Per-project rules | arrow(f) SOURCE(f) ENTRY(d) PORTS(f) PROTO(f) FILE(d) |
| Global rules | ENTRY(d) PORTS(f) PROTO(f) FILE(d) |
| Build & Images | IMAGE(d, tree-indented) STATE(f) SIZE(f) BUILT(f) SECTION(f) |
| Mounts | CONTAINER PATH(d) HOST SOURCE(d) MODE(f) TYPE(f) PERSIST(f) |
| Config | ENTRY(d) FILES(f) CHANGE(d) |

Mounts: TYPE is `bind`, `ovl` (overlay) or `dev`. The harness config folder
(`/opt/<harness>`, e.g. `/opt/pi`) is one `ovl` row, MODE `rw`, HOST SOURCE
`<lower> + <upper>` (the global config, then
`project_mounts/<id>/<harness>/config`); the project is at
`/work/<project>` (its own `.pi`, `.claude`, `.codex` inside; no separate
project-config row).
PERSIST `*` = kept on the host.

---

## 8. Directional navigation (arrows)

Principle: **arrows are logical and hierarchical; never randomly jump focus.**

### Levels
- L0: top tab bar (Sandboxes / Network Rules (Global) / Build & Images).
- L1: Sandboxes tab splits into left sandbox list and right pane (Network Log /
  Network Rules / Mounts / Config sub-tabs).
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
- **Tab / Shift+Tab** still work as a fallback. (Inside popups, tab /
  shift+tab are *the* way between fields — section 8c.)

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
  field with a fixed 26-col label column and a blank line between rows. The
  **row the user is on is highlighted**: a tinted band across the whole row
  (`$primary 22%`, the table cursor's blue family) plus the label in bold
  accent — so with several rows it's always clear which one keys act on
  (`.popup-box .row:focus-within`, one CSS rule for every popup); then the **action panel** in the
  keybar's style; forms with several fields end it with `tab:next
  shift+tab:prev` (`enter:create • space:select type • tab:next • shift+tab:prev`).
  No `esc` hint.
- **Field messages — one standard for errors and hints.** Every message
  about a field (`Popup.show_field_message`) is a bordered box **directly
  above the field**: its left edge on the field's, **as wide as the field**
  (text wraps), a small title, drawn **over** whatever is above (the row
  above, or the popup's top border for the first row) — nothing in the form
  moves, and it goes on the next key / edit.
  - **error** — red border + title `error`; the field's row label turns red
    and the field is focused. Gone as soon as the field is edited; moving to
    another field hides the box (the label stays red until fixed).
  - **note** — yellow border + title `note` (e.g. enter with a list open).
    Gone on the next key or focus change.
  ```
  │                           ╭ error ─────────────────────────────╮ │
  │ Entry                     │ enter the ports, e.g. 443 — a rule │ │  <- over the
  │                           │ without ports allows nothing       │ │     row above
  │ Ports                     ╰────────────────────────────────────╯ │
  │                           [443 · 80,443 · 8000-8100           ]  │
  ```
  Why above, not below: below is where a combo box's list opens, and one
  position for every message reads as one system. Implementation: the box is
  `overlay: screen; position: absolute` inside the popup box, so its offset is
  from the box's content origin — exact on the first frame. Its height is
  computed from the wrapped text (measuring raced the re-wrap). Pitfalls: an
  `absolute` widget mounted on the *screen* counts in the screen's `align:
  center middle` and moved the popup by a line; a plain overlay's resting
  spot (after the last row) moves during the first frames, so offsets
  measured from it came out a row off.
- **Tab / Shift+Tab vs ↑/↓** (popups only — not the main-page navigation):
  - `tab` / `shift+tab` move between fields (and **wrap**); with nothing
    focused, `tab` focuses the first field.
  - `↑`/`↓` never move between fields. On a **combo box** (a field with a
    dropdown: folder, Category, Type, Harness) the first `↓` **shows the
    list** — every option when the field is empty, so the user can look and
    pick instead of remembering names — and focus stays in the field; the
    next `↓` enters the list and `↑`/`↓` traverse it. **Lists never wrap**:
    `↓` on the last option stays there; `↑` on the first option goes back to
    the field (folder / Category — the list stays open, typing filters it,
    `↓` re-enters it) or, in a Select (Type / Harness), stays on it.
    In a plain single-line field (`↑`/`↓` with no dropdown) nothing happens.
- **Two-step tab** (every text field with ghost text or a dropdown —
  `widgets/assist_input.py`: project folder, rule category, IP prefix):
  1. ghost text showing, or the dropdown open → `tab` **accepts** it (the
     ghost text, else the dropdown's first option), closes the dropdown and
     stays in the field;
  2. nothing to accept → `tab` moves to the next field.
  `shift+tab` always moves back — it never accepts.
  *Ghost text* = the faded completion after the cursor, or — in an empty
  field whose placeholder is a real value (`/home/user`, `32`)
  — that placeholder. Descriptive placeholders ("blank =
  catch-all…") are never filled.
- **suppress_ghost**: `backspace` / `delete` set it (ghost text hidden,
  dropdown closed — so `tab` right after erasing moves on instead of
  refilling what was erased); `tab` / `shift+tab` leave it; any other key
  (typing, ←/→, home/end…) clears it and the ghost text comes back.
- **Select-all on entry**: focusing a field from another one selects its whole
  value (typing replaces it) and the dropdown stays closed; once the selection
  is gone (home, ←/→, typing) the dropdown shows the matches automatically.
  An empty field doesn't open it by itself (`↓` does). Coming back from the
  field's own dropdown keeps the cursor (no select-all).
- **Matches = only the options that start with what's typed.** Editing a rule
  in category `tui_added` lists only categories starting with `tui_added`
  (this was a bug: it listed `default_ai_services`, … — every category); the
  value itself isn't listed, so an exact name with no longer match shows no
  list.
- Dropdowns: `space` or `tab` picks (closes, cursor at the end); `esc` closes
  only the list. A Select (Type, Harness): `space` or `↓` opens,
  `space`/`tab` pick; ←/→ do nothing.
- **`enter` only ever confirms the form**, and **never while a combo box's
  list is open** — the norm for every combo box in every popup (folder,
  Harness, Type, Category, …), whatever row it's on. With a list open, enter
  does nothing: no pick, no submit (the user may think it picks the option
  and submit by mistake). A hint directly **above** the field (the list
  covers the space below) says (yellow `note` box) `tab/space: select • esc:
  close list`; it goes on the next key or focus change. Close the list (esc)
  or pick (space / tab), then enter submits. (`Popup.BLOCK_ENTER_IN_LIST`;
  the field's own key handler leaves enter / esc alone so the list state
  is intact when the popup checks it.)
- The keybar isn't touched while a popup is open (focus returns to the same
  widget on close, and that restore fires no new focus event).

### Create sandbox
```
╭ create sandbox ───────────────────────────────────────────────────────────╮
│ Project folder            /home/user/agent-sandbox/tu                     │
│                           ┌ tui-design/ ┐  <- folder dropdown (overlay)   │
│                           └ tui-python/ ┘                                 │
│ Harness                   pi                                            ▼ │
│ Route via Egress Gateway  [x]                                             │
│ Enable IPv6               [ ]                                             │
│                                                                           │
│ enter:create  space:toggle/select                                         │
╰───────────────────────────────────────────────────────────────────────────╯
```
- The folder box is an AssistInput (two-step tab, section 8c). Placeholder =
  the home dir (`/home/user`): `tab` in the empty box fills `/home/user/`;
  then the ghost text is the common prefix of the matching folders, which
  `tab` accepts; with nothing to accept `tab` moves on to Harness.
- Matching sub-folders appear in a dropdown under the box: `↓` enters it,
  `space` or `tab` picks one (fills the path, closes the list, cursor back in
  the box at the end — the user keeps typing and the list reopens for the new
  text).
- No hint text; checkbox labels carry no description.
- Create registers the sandbox and refreshes the list with the cursor on the
  new row; **nothing is copied** (`space` on it copies the start command).

### Edit sandbox (`e` on the sandbox list)
Same popup in edit mode: the folder is shown (fixed); harness, **Route via
Egress Gateway** and **Enable IPv6** can change (`enter:save`). The profile is
updated; the new settings apply the next time the sandbox starts.

### Config (right-pane sub-tab, after Mounts, `tab-config`)
```
 ENTRY                  FILES  CHANGE
 mcp.json                   1  changed
 npm                      214  changed
 sessions                  12  changed
```
- `#config-table`. What the selected sandbox's project wrote in its harness
  config folder `/opt/<harness>`: its own layer over the global config
  (`project_mounts/<id>/<harness>/config/`). One row per top-level entry,
  state like sessions included. No status column: there is no approval.
- FILES: files under the entry in the project's layer.
- CHANGE: `changed` (the project's own copy, or a new entry), `deleted`
  (hides the global entry), `replaced` (a folder that hides the global one's
  content).
- `d` undoes the selected entry (confirm): removes the project's copy
  (`podman unshare rm -rf`, `harness_config.reset`); the global version, if
  any, applies at the next start.
- Empty: `no changes — the project uses the global config`.
- F5 refreshes it (`refreshed config`).
- The same functions as the start script (`helper_scripts/harness_config.py`),
  so the TUI and the start never differ.

## 8d. Build & Images tree

Images show the layering as a tree with box-drawing connectors (no flat mode,
no panel title):
```
localhost/sandbox-base:latest
├─ localhost/pi:latest                      (FROM sandbox-base)
│  └─ localhost/pi/<project>:<tag>          (FROM ${HARNESS_IMAGE} = harness)
└─ localhost/claude:latest
localhost/egress-gateway:latest             (independent root, FROM debian)
```
Long refs wrap; continuation lines continue the `│` guides.
- Project images are built with `build_project_image.py --project=<id>`
  (the id starts with `--`, so it must use the `=` form or argparse reads it
  as an option — this was the "project image build error").
- The build log popup shows failures (exit code + last output line) in the
  error panel. Its action panel at the bottom: `esc:cancel build` while it
  runs, `space/enter/esc:close` once it's done.
- **The egress gateway image builds here too** (`b` / `r` on
  `localhost/egress-gateway:latest` runs `image_build/egress/build.sh`), **after
  a confirm** ("Build the egress gateway image? A running gateway keeps the
  old image until it restarts") — every sandbox's traffic goes through it. It
  wasn't allowed before only because it isn't built by
  `build_sandbox_image.py`. A running gateway keeps the old image until it
  restarts (the log says so: `g`, then `r`).
- Builds of images with child images confirm first, listing the children.
- `a` rebuilds the selected image **and every image built on it**
  (sandbox-base → harness images → their project images), in dependency
  order, after a confirm that lists the queue.

## 9. Focus after actions

**Every TUI edit action returns focus to the previously-focused element** (the
table), not the tab bar.

**After a delete the cursor stays at the same position** — the row that
moved up into the deleted row's place — or on the last row if that position
no longer exists; never back at the top. Every table and tree: sandbox list,
both rules tables (per-project keeps the *position*, not the deleted row's
bound id, which a reload may give to another bound), Config (by position,
not by name), Build & Images (after prune / rebuild). This applies to add/edit/delete in both rules tables,
sandbox stop/remove, and build actions.

In Textual this required: the form modal calls `self.dismiss()` (not
`app.pop_screen()`), and the `push_screen` callback is deferred with
`call_after_refresh` to run *after* the screen's own focus restoration settles
(otherwise the tab bar re-grabs focus).

---

## 10. Gateway status indicator

- Top bar (right, under the ⚙) shows `● gateway: running` / `○ gateway: stopped` /
  `? gateway: ?`, coloured running / stopped / muted (§13b).
- Painted **once on launch** (sync first paint).
- Updated live from podman events (section 11), after the gateway popup's
  actions, and on `r`. **No periodic podman poll.**

### Problems the gateway reports
The gateway's controller writes `egress/gateway/logs/gateway_status.json`
(projects it blocked, why it stopped itself, each with the problems and the
next step) and `egress/gateway/logs/controller.log` (every update, retry and
failure). `tui/controllers/gateway.py` reads both. One place shows the details:
the gateway popup. The other places only point to it with `(g)`:

| Where | Shows |
|---|---|
| Top bar, a project blocked | `● gateway: running · 1 project blocked (g)` (warning) |
| Top bar, stopped by an error | `○ gateway: exited by an error (g)` (stopped) |
| Sandbox list | `⊘` (error) instead of `●` on a running sandbox whose project is blocked: it runs, without network |
| Gateway popup (`g`) | `Stopped by` + `Next step`, or per blocked project `Blocked` (name) + `Why` + `Next step`; `Log` (the path); `l: log` |
| Gateway log popup (`l`) | the end of `controller.log`, ERROR lines (and their continuation lines) in the error colour, WARNING in the warning colour |

A blocked project produces no podman event, so the app checks the report's
modification time every 2 s (a stat, no podman; like the Network Log's timer)
and reloads the gateway status and the sandbox rows when it changed. The
sandbox info popup (`i`) is unchanged: the gateway popup is the one place.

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
| `tui/screens/rule_file_error.py` | Sticky message + `x:delete that line` for a rules file the gateway can't load |
| `tui/controllers/config_changes.py`, `tui/screens/config_changes.py` | Config sub-tab: the project's config changes per entry, undo |
| `tui/widgets/popup.py` | `Popup` base: priority esc, enter = submit, tab / shift+tab between fields, anchored errors |
| `tui/widgets/assist_input.py` | `AssistInput` + `AssistDropdown` — ghost text, two-step tab, suppress_ghost, auto dropdown |
| `tui/widgets/banner.py` | `InlineBanner` — the message line above the keybar (errors / warnings, next-step keys) |
| `tui/screens/rule_form.py` | Create/edit rule form (both rules tables) |
| `tui/screens/main_layout.py` | `SandboxList` (icon/NAME/HARNESS, wrapped) + `RightPane` (sub-tab bar with LEFT-exit) |
| `tui/screens/overlays.py` | `SearchOverlay` / `HelpOverlay` / `GatewayPopup` / `GatewayLogScreen` popups |
| `tui/controllers/gateway.py` | The gateway's report (blocked projects, why it stopped) and the end of its log |
| `tui/screens/network_rule_per_project.py` | Rules DataTable: bounds, expand/collapse, scroll-preserve, sort, wrapping, highlight |
| `tui/screens/network_rule_global.py` | Global rules DataTable (FILE, sort, colours, placeholder) |
| `tui/screens/build_images.py` | Build images table |
| `tui/screens/mounts.py` | Mounts table |
| `tui/sorting.py` | Reusable multi-column `SortEngine` (not yet wired to DataTable) |
| `tui/textutil.py` | `wrap_lines`/`wrap_cell`/`wrap_ports`/`fit_columns` |

---

## 13b. Colours — option 2 implemented (Okabe–Ito dark / light themes)

Goal: readable on dark *and* light terminals, and for colour-blind users.

Facts that shape it:
- Terminals report their background via **OSC 11** (`ESC ] 11 ; ? BEL` →
  `rgb:RRRR/GGGG/BBBB`); most modern ones (Windows Terminal, iTerm2, kitty,
  WezTerm, GNOME/VTE, xterm) answer, some (older conhost, some tmux setups)
  don't — need a timeout + fallback (`COLORFGBG` env, else assume dark).
- ~8% of men have red-green colour deficiency (deutan/protan); the old
  meanings leaned on red/green (stopped/running, error/ok) and gold/grey.

Options explored:
1. **Follow the terminal (ANSI 16).** Zero config, always matches the
   background. Weak control over contrast and colour-blind safety.
2. **Two built-in themes (dark/light), picked by OSC 11**, on the
   **Okabe–Ito** palette (designed for colour-blind readers): blue `#0072B2`,
   vermillion `#D55E00`, bluish-green `#009E73`, orange `#E69F00`, sky
   `#56B4E9`, reddish-purple `#CC79A7`, yellow `#F0E442`; each role gets the
   variant that meets WCAG ≥ 4.5:1 on that background. **← implemented.**
3. **Derived:** compute each role in OKLCH from the actual background.
   Works on any custom background; more code. Not done.

### Implementation (`tui/theme.py`)
- **Every colour is a role** — `theme.c("running")` — never a literal in a
  screen. Both palettes define every role (a test checks).
- **Which theme:** a saved setting (§ Settings below) → `$AGENT_SANDBOX_THEME`
  = dark | light → OSC 11 (asked once in `__main__`, before Textual takes the
  terminal; 0.15 s timeout) → `$COLORFGBG` → dark. Registered as Textual
  themes `sandbox-dark` / `sandbox-light` (so `$primary`, `$error`, … in CSS
  follow too).
- **Contrast is a test, not a runtime calculation** (`tests/unit_theme.py`):
  every text role ≥ 4.5:1 on its theme's background and surface; action bars
  key > text > separator with the separator ≥ 1.8:1; text on expanded-bound
  rows ≥ 3:1.

| Role | Dark (`#121212` bg) | Light (`#fafafa` bg) |
|---|---|---|
| text (normal) | `#d0d0d0` | `#444444` |
| muted | `#8f8f8f` | `#6b6b6b` |
| **key** (action bars, bold) | `#f0e442` yellow | `#00335c` deep blue |
| **sep** (the `•`) | `#5c5c5c` | `#a8a8a8` |
| running / success | `#2fb88f` bluish-green | `#00704f` |
| stopped / error | `#f07b3f` vermillion | `#b34700` |
| creating / warning / project | `#e69f00` orange | `#8a5a00` |
| baseline | `#a8a8a8` | `#5c5c5c` |
| domain / ip / @keyword | `#56b4e9` / `#cc79a7` / `#f0e442` | `#005a8c` / `#9c3f78` / `#7a5c00` |
| expanded bound bg (parent / member) | `#4b3f8f` / `#262044` | `#d9d2f5` / `#efebfb` |
| primary (borders, cursor) | `#0072b2` | `#0072b2` |

Colour is always paired with a second cue: status icons (●/○/◐), the SOURCE
column, red row label + boxed error text, the `error`/`note` box titles.

### Action bars (every bar: keybar lines 1 + 2, popup panels, message-line
keys, notes, help)
```
c: create • e: edit • d: delete • space: start/stop
```
- **Key names bold, in the `key` colour** — the highest contrast.
- **A space after the colon** (`c: create`), the action text in normal
  `text` contrast.
- The **`•`** between entries in `sep` — close to the background but still
  visible.
- Contrast order, highest → lowest: key, action text, `•` (tested).
- One formatter: `widgets/form.actions_markup(pairs)`; the keybar converts its
  `c:create  e:edit` strings (`keybar.bar`).

### Status: ● / ○
- Sandbox list: **`●` green** text = running, **`○` red** text = stopped,
  `◐` orange = creating, `·` = status not loaded yet, `⊘` error colour =
  running but its project is blocked by the gateway (no network; `g` says why).
- Gateway (top right, and its popup): `● gateway: running` (green),
  `○ gateway: stopped` (red), `? gateway: ?` (muted).

### Settings (`S` anywhere, or the ⚙ button)
```
 Agent Sandbox                                             [  ⚙  ]   <- click target
 Sandboxes  Network Rules (Global)  Build & Images     ● gateway: running
```
- The ⚙ sits top right **above the gateway status**, drawn as a wider
  (8-col: even, so a ⚙ that terminals draw 2 cells wide is centred) button so it's easy to click; `S` (shift+s) opens it from
  anywhere (global keybar: `S: settings`).
- The popup uses the create-form layout, one row per setting, each a
  two-value toggle (`Theme  [ dark ]  light`, `DNS filter  [ dnsmasq ]
  builtin`): `space` flips, `tab` / `shift+tab` move, `enter: save`, `esc`
  cancels. Action panel: `enter: save • space: toggle • tab: next •
  shift+tab: prev`.
- **Help panel** under the rows (replaces the old one-line DNS note): what
  the setting on the focused row does, then one `value: meaning` line per
  value in the action-bar format (value bold in the key colour). It follows
  focus, like the contextual keybar. Fixed height (the longest help fits),
  so the popup never moves; thick `$primary` left bar on a faint `$primary`
  tint, so it reads as information, not a field.
  ```
  │ Theme                      [ dark ]  light                  │
  │▒DNS filter ⟳▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒dnsmasq▒[ builtin ]▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒│ <- focused row
  │                                                             │
  │ ┃ Resolves sandbox DNS and updates firewall accordingly.    │ <- help for it
  │ ┃ dnsmasq: One process per sandbox (~5 MB RAM each).        │
  │ ┃ builtin: Single shared filter in gateway; constant memory.│
  │                                                             │
  │ ⚠ saving restarts the gateway: running sandboxes lose       │ <- yellow, only while
  │ network for a few seconds                                   │    a disruptive change
  │ enter: save • space: toggle • tab: next • shift+tab: prev   │    is pending
  ```
- **Disruptive settings** (a change restarts something / drops
  connections) — one standard for all of them, driven by one table
  (`DISRUPTIVE` in `screens/settings.py`):
  - a yellow `⟳` tag after the row label, always visible (like VS Code's
    "requires restart"), so the user knows before touching it;
  - a yellow `⚠ <what happens>` line above the action panel, only while a
    change to it is pending **and** would really disrupt now (e.g. the
    gateway runs) — like the Windows/Android "restart required" bar. Gone
    when toggled back. One 2-line slot per disruptive setting is reserved,
    so the popup never moves;
  - `enter` then asks y/n; `n` / `esc` return to the settings popup with
    the choices kept (nothing saved); `y` saves and restarts.
- Add a setting = one row + one `SETTING_HELP` entry (+ a `DISRUPTIVE`
  entry if a change interrupts something).
- DNS filter is saved to the repo's `settings.conf` (`DNS_FILTER=`). When
  the gateway is stopped it is just saved (used at the next start).
- Saved to `~/.config/agent-sandbox/settings.json` and applied at once
  (Textual theme + every table / bar repainted); a saved theme wins over
  the detected one. Tests use a temp settings file.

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

`tests/tui/` (in the repo's `tests/` folder) — dependency-free headless suites (Textual Pilot),
run from the repo folder:
```
tui-python/.venv/bin/python tests/tui/run.py              # UI suites (navigation, sandboxes, rules, global/build)
tui-python/.venv/bin/python tests/tui/run.py --podman     # + podman integration (throwaway alpine containers)
tui-python/.venv/bin/python tests/tui/run.py rules        # only suites matching a word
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
