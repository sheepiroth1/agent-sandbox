# TUI Design

This document records the design decisions for the `agent-sandbox` TUI (a
Textual app under `tui/`). It is written in plain English, with step-by-step
sequences and ASCII illustrations where they help.

Where this document conflicts with the older `ui_*.md` mockups, this document
is correct.

---

## 1. Screen layout

The screen has three vertical bands: a top bar, a tab area, and a bottom hint
bar.

```
+------------------------------------------------------------------------+
| Agent Sandbox                                    gateway: running       |  <- top bar
+------------------------------------------------------------------------+
| [Sandboxes]   [Network Rules (Global)]   [Build & Images]              |  <- top tab bar (L0)
+--------------------------+---------------------------------------------+
| STATUS  PROJECT  HARNESS |  Network Log  Network Rules  Mounts         |  <- right-pane sub-tabs (L1.5)
| running  photo_   pi     |                                             |
|          merge           |  <active sub-tab content here>              |
| stopped  ...      pi     |                                             |
+--------------------------+---------------------------------------------+
| enter:start  x:stop  e:exec  D:remove  i:info     ctrl-c:exit  /:search |  <- bottom hint bar
+------------------------------------------------------------------------+
         ^ contextual (left)                       common (right) ^
```

The bottom hint bar has two parts:

- **Left** = contextual hints. These change depending on which tab or panel has
  focus.
- **Right** = common hints, always the same: `ctrl-c:exit  /:search  ::cmd`.

There is **no input line** at the bottom. Search, command, and help are popups
(see section 4).

---

## 2. Bottom hint bar

### Decision

- One line at the bottom.
- Left side: contextual hints that swap per tab/panel.
- Right side: fixed common hints: `ctrl-c:exit  /:search  ::cmd`.
- `?:help` is not shown in the bar, but pressing `?` still opens the help popup.

### Contextual hints by location

| Focus location | Left hint |
|---|---|
| Sandbox list | `enter:start  x:stop  e:exec  D:remove  i:info  n:new  r:refresh` |
| Right pane — Network Rules | `a:add  e:edit  d:delete  space:toggle  A:toggle all` |
| Right pane — Mounts / Network Log | `/:filter  esc:back` |
| Network Rules (Global) tab | `a:add  e:edit  d:delete  t:toggle` |
| Build & Images tab | `b:build  r:rebuild  R:rebuild-all  l:log` |

### How it is built

1. `widgets/keybar.py` defines `KeyBar`, a horizontal container with two
   children: `#kb-left` (fills available width) and `#kb-right` (auto width).
2. `#kb-right` holds the fixed common string.
3. `set_left(text)` updates `#kb-left`.
4. The app calls `_update_keybar_for_focus()` whenever focus changes or a tab is
   activated. That method picks the right hint string from the table above and
   calls `set_left()`.

---

## 3. Sandbox list (left panel)

### Decision

- Three columns: **STATUS**, **PROJECT**, **HARNESS**.
- Render as a table.
- Words must not be cut off. To achieve this:
  - each column has a **maximum width** (a cap), and
  - text longer than the cap **wraps to a new line** inside the cell.
- No glyph column (no `▶`/`■`/`●`). Status is a colored word in the STATUS
  column.
- No `Sandbox` title text.
- `HARNESS` is shown in full, never abbreviated to `HARN`.

### Column setup

```
Column    Width   Contents
STATUS    10      "running" (green), "creating" (yellow), "stopped" (red)
PROJECT   24      project name, wrapped with newlines if longer than 24
HARNESS   12      harness name, wrapped if longer than 12
```

Panel width is 50 (columns total 46 + border and padding).

### How wrapping works

1. `_wrap(text, width)` calls Python's `textwrap.wrap` with
   `break_long_words=True` and `break_on_hyphens=True`.
2. It joins the resulting lines with `\n`.
3. The DataTable renders a cell containing `\n` as multiple lines, and the row
   grows taller to fit. So nothing is truncated.

Example: the project name `home-user-my_project-photo_merge` (32 chars) in a
24-wide column becomes two lines:

```
home-user-my_project-
photo_merge
```

### Row construction

`_row_cells(row)` returns a 3-tuple:

```
( colored status word,
  wrapped project name,
  wrapped harness name )
```

Every place that adds a sandbox row (`refresh_rows`, the async status refresh,
and search) uses this same helper, so wrapping is consistent.

---

## 4. Popups for search, command, help

### Decision

- Pressing `/` opens a **search popup**.
- Pressing `:` opens a **command popup**.
- Pressing `?` opens a **help popup**.
- Each popup is a centered, bordered box. Escape closes it. Enter submits
  (search/command).

### How it works (step sequence)

1. User presses `/` (or `:` or `?`).
2. `app.py` `on_key` checks: is a modal already open? Is focus already on an
   `Input` (so the user is typing in a form)? If yes, do nothing.
3. Otherwise, push the matching overlay screen:
   - `/` → `SearchOverlay`
   - `:` → `CommandOverlay`
   - `?` → `HelpOverlay`
4. The overlay shows an `Input` (search/command) or a `Static` (help).
5. User types and presses enter (search/command) or any key (help).
6. The overlay pops itself, then calls the app handler:
   - search → `_handle_search(needle)`
   - command → `_run_admin_command(line)`

The popups are defined in `screens/overlays.py`.

---

## 5. Sandbox actions: start, exec, remove

### Decision

- `enter:start` and `e:exec` **copy a command to the clipboard**. The user
  pastes it into their own console and runs it. The TUI does not launch or exec
  directly, and it does not exit.
- `D:remove` stops the container (if running), removes it with `podman rm -f`,
  and unregisters the profile. It asks for confirmation first.

### start — step sequence

1. User selects a sandbox row and presses `enter`.
2. The `DataTable` consumes `enter` for row selection, so `action_start` is
   reached via `on_data_table_row_selected`.
3. If the sandbox is already running, fall back to `action_exec_sandbox`
   (copy the exec command).
4. Otherwise, build the launch command:
   ```
   cd '<project_path>' && python3 '<START_SCRIPT>' --harness <h> [--ipv6] [--bypass-egress]
   ```
5. Copy it to the clipboard with `clipboard.copy_text`.
6. Notify: `copied (clip.exe): <command>`.

### exec — step sequence

1. User presses `e` on a sandbox row.
2. If there is no running container, notify "no running container to exec
   into".
3. Otherwise, build `podman exec -it <container> sh` and copy it to the
   clipboard.
4. Notify.

### remove — step sequence

1. User presses `D` on a sandbox row.
2. Push a `ConfirmScreen` modal: "remove sandbox '<name>'?".
3. If the user confirms:
   - `sbc.remove(prof)` stops the container if running, runs `podman rm -f`,
     and calls `state.remove(id)`.
   - Refresh the sandbox list.
   - Refocus the sandbox table.

> The clipboard itself works: `clip.exe` on WSL was verified by reading back
> the Windows clipboard.

---

## 6. Network rules (per-project)

### Decision

- Remove the `OVERLAP` column. Overlap is still computed live in the add/edit
  form, just not shown as a column.
- Expand/collapse must not use arrow keys (arrows are for navigation). Use
  **spacebar** to toggle the current row's bound.
- Provide a key to expand/collapse all: **`A`** (Shift+A).

### Columns

```
arrow  SOURCE  ENTRY  PORTS  CATEGORY
```

(`OVERLAP` is gone.)

### Expand / collapse

| Key | Action |
|---|---|
| `space` | Toggle the current bound: expand if collapsed, collapse if expanded. |
| `A` | Toggle all: if any multi-bound is collapsed, expand all; otherwise collapse all. Notifies the count. |

The old `right`/`left` bindings for expand/collapse were removed because they
conflicted with arrow navigation.

---

## 7. Network rules (global) title

### Decision

- `(global)` → `(Global)`.

Applied to both the top tab label and the screen title.

---

## 8. Directional navigation

The guiding principle: **arrows should be logical. Do not randomly jump focus
around.** Navigation is hierarchical. Focus moves between a parent (a tab bar)
and its children (tables), and between left/right siblings.

### Levels

```
L0  top tab bar:   Sandboxes | Network Rules (Global) | Build & Images
        |
        v  (DOWN enters the active top tab)
L1  Sandboxes tab splits into two panels:
        left  = sandbox list (table)
        right = right pane, which has its own sub-tab bar (L1.5):
                  Network Log | Network Rules | Mounts
        |
        v  (DOWN enters the active sub-tab's table)
L2  a table (Network Rules table, Mounts table, etc.)
```

For Network Rules (Global) and Build & Images, L1 is just the single table.

### Arrow rules

**UP — go to the parent tab bar.**

- From any table at row 0 → its containing tab bar.
- Right-pane table at row 0 → right-pane tab bar (not the top tab bar, because
  the right pane has its own sub-tab level).
- Right-pane tab bar → top tab bar.

**DOWN — enter the active tab's content, on the first data row.**

- Top tab bar → active top tab's primary table (Sandboxes → sandbox table,
  Global → `gr-table`, Build → `bi-table`), cursor on row 0 (the first data
  row, skipping the header).
- Right-pane tab bar → active sub-tab's table, cursor on row 0.
- Inside a table, DOWN moves down the rows. At the last row, DOWN **stays**
  (it does not jump to another panel).

**RIGHT — move right.**

- Sandbox table → right-pane tab bar (so the user can pick a sub-tab).
- Right-pane tab bar → switch to the next sub-tab.
- Top tab bar → switch to the next top tab.

**LEFT — move left / exit the right pane.**

- Right-pane table → right-pane tab bar (go up one level first, so the user can
  switch sub-tabs). LEFT again from the tab bar → sandbox table.
- Right-pane tab bar → switch to the previous sub-tab. If already on the
  leftmost sub-tab (Network Log), LEFT exits to the sandbox table.
- Sandbox table → nothing (left edge).
- Top tab bar → switch to the previous top tab.

Global and Build tables are single panels: LEFT and RIGHT do nothing.

### Navigation diagram (Sandboxes tab)

```
                      top tab bar
                     /            \
               (UP) /              \ (DOWN)
                   v                v
        sandbox table          right-pane tab bar
            |                    /    |    \
      (RIGHT)                  /     |     \
            v                 v      v      v
        right-pane       Network   Network  Mounts
         tab bar           Log     Rules    (tables)
                             |
                        (DOWN into table)
                             v
                        the table (row 0)
```

### Worked example: from sandbox list to the Network Rules table

1. Focus is on the sandbox table.
2. Press RIGHT → focus moves to the right-pane tab bar.
3. Press RIGHT (if not already on Network Rules) → the right-pane tab bar
   switches to the Network Rules sub-tab.
4. Press DOWN → focus moves into the Network Rules table, on row 0.

### Worked example: from the Network Rules table back to the sandbox list

1. Focus is inside the Network Rules table.
2. Press LEFT → focus moves up to the right-pane tab bar.
3. Press LEFT (you are on Network Log, the leftmost) → focus exits to the
   sandbox table.
   - If you are not on the leftmost sub-tab, LEFT first switches to the
     previous sub-tab; press LEFT again to reach Network Log, then once more to
     exit.

### How it is implemented

- `widgets/navigable_table.py` defines `NavigableDataTable`. It overrides
  `_on_key` so that at an edge (row 0 for UP, last row for DOWN, always for
  LEFT/RIGHT on row-cursor tables) it calls an optional callback
  (`on_up`/`on_down`/`on_left`/`on_right`) and stops the key. Otherwise it lets
  the default DataTable handler run (so in-bounds DOWN moves the cursor).
- Each table sets its callbacks:
  - Sandbox table: `on_up`→top tabs, `on_right`→right-pane tab bar.
  - Right-pane tables (Network Rules, Mounts): `on_up`→right-pane tab bar,
    `on_left`→right-pane tab bar.
  - Global and Build tables: `on_up`→top tabs.
- The top tab bar and right-pane tab bar do not have arrow callbacks (they are
  not tables). Their UP/DOWN are handled in `app.py` `on_key`, but only when
  the tab bar widget itself is focused (checked by identity, not by "is focus
  somewhere inside"). This prevents DOWN inside a right-pane table from being
  hijacked.
- The right-pane tab bar's LEFT-exit: `RightPane` overrides
  `action_previous_tab` on its `ContentTabs` instance. If the active sub-tab is
  the leftmost (`tab-netlog`), LEFT calls `app._focus_table()`. Otherwise LEFT
  calls the original action (switch to the previous sub-tab).
- Tab and Shift+Tab still work as a fallback.

---

## 9. Gateway status indicator

### Decision

- The top bar shows `gateway: running` / `stopped` / `?`, colored
  green/red/grey. It must be visible.

### How it works

1. On mount, do an immediate **synchronous** refresh (`_refresh_gateway()`) so
   the status paints right away (~50ms).
2. Then start a 1-second interval that calls `_refresh_gateway_async()`.
3. `_refresh_gateway_async()` runs the `podman inspect egress-gateway` call in
   a worker thread, then updates the `#gw` Static on the UI thread.
4. Refreshes are skipped while a modal is open.

### Bug fixed here

The original guard `self.screen is not self` was always true (Textual always
has a default `Screen` on the stack), so refreshes were silently skipped and
the gateway stayed at the placeholder `gateway: …`. Replaced with
`isinstance(self.screen, ModalScreen)`.

---

## 10. Responsiveness

### Decision

- The TUI must not hang. Auto-refresh gateway at 1s, container status at 2s.
- Explore using `podman events` (a notify stream) instead of polling.

### Two root causes of hangs (both fixed)

**Cause 1: N podman calls per refresh.**
`list_rows()` called `podman ps -a` once per profile, synchronously on the UI
thread.

Fix: `list_rows_fast()` calls `podman ps -a` **once** and maps every profile
by container-name prefix.

**Cause 2: a feedback storm in the Network Rules tab.**
`on_data_table_row_highlighted` fired for every DataTable (including the rules
and mounts tables). Each highlight triggered
`sync_right_panes → set_project → refresh_rules → _render → move_cursor →
another RowHighlighted`, freezing the UI.

Fix (three guards):
1. `on_data_table_row_highlighted` only reacts to the sandbox table
   (`event.data_table.id == "sandbox-table"`).
2. `set_project` does nothing when the project id has not changed.
3. `refresh_rules` has a `_rendering` flag to prevent re-entrancy.

### Async refresh — step sequence

1. A timer fires (status every 2s, gateway every 1s).
2. If a modal is open, skip.
3. Otherwise, start a worker (`run_worker`).
4. The worker runs the podman call in a thread (`run_in_executor`).
5. When the call returns, update the table/gateway on the UI thread.
6. The table update preserves the cursor row.
7. Auto-refresh never calls `_focus_table()`, so it never steals focus.

### podman events

`podman events --format json --filter type=container` was tried rootless under
WSL. It returns immediately with no stream and is fragile to tail/debounce
from the UI loop. Decision: **keep the short poll** (status 2s, gateway 1s).
Noted in a comment in `app.py`.

---

## 11. Files

| File | What it does |
|---|---|
| `tui/app.py` | App shell, key bindings, contextual keybar, tab-bar arrow dispatch, async refresh, sandbox actions, overlay wiring |
| `tui/widgets/keybar.py` | Two-segment bottom hint bar |
| `tui/widgets/navigable_table.py` | `NavigableDataTable` — arrow focus hand-off at table edges |
| `tui/screens/main_layout.py` | `SandboxList` (STATUS/PROJECT/HARNESS, wrapped) and `RightPane` (sub-tab bar with LEFT-exit) |
| `tui/screens/overlays.py` | `SearchOverlay`, `CommandOverlay`, `HelpOverlay` popups |
| `tui/screens/network_rule_per_project.py` | Rules table: no OVERLAP column; space/A expand/collapse; arrow callbacks to right-pane tab bar |
| `tui/screens/network_rule_global.py` | Global rules table (NavigableDataTable, UP→top tabs); `(Global)` title |
| `tui/screens/build_images.py` | Build images table (NavigableDataTable, UP→top tabs) |
| `tui/screens/mounts.py` | Mounts table; arrow callbacks to right-pane tab bar |
| `tui/controllers/sandbox.py` | `list_rows_fast` (single podman ps), `remove`, `start_argv`, `exec_argv` |

Deleted: `tui/widgets/inputline.py` (replaced by popups), and the old
single-line `keybar.py` (re-created as the two-segment bar).

---

## 12. Still needs live manual testing

The headless Textual pilot cannot fully verify these:

- Clipboard paste of the start/exec command in a real WSL terminal.
- The live feel of arrow navigation at every edge (especially the right-pane
  tab bar LEFT-exit and DOWN-into-table).
- Real container-status auto-refresh (2s) preserving the cursor row and not
  stealing focus while typing in a form.
- `HelpOverlay` dismiss-on-any-key in a real terminal.
