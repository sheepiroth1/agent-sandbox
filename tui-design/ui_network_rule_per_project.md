# ui_network_rule_per_project.md — Network Rules (per-project tab)

The right tab under `[Sandboxes]`. Shows the **merged** allowlist (baseline ∪
this project) for the selected sandbox, with a `SOURCE` column. Adding, editing,
and deleting applies to **project rows only**; baseline rows are view-only
(faded).

`[!COMMENT]` applied:
- `SOURCE` column distinguishes baseline / project (the `[!CHANGE]` column).
- no `Proto` column. **one line per entry**.
- both **IP and Domain** entries in one list (filterable).
- **port is its own column** (single / range / list).
- columns **sortable** (click header → `^`/`v`).
- `category` is its own column.
- `a:add` / `e:edit` / `d:delete` appear **only when this tab is focused**.
- baseline rows are **faded** (bold selection possible, but not editable here).
- "conflict" → **overlap**: shows the overlap type (`domain`, `port`, `ip`, or
  multiple like `port, ip`); `overlap: -` when none. Adding is **never blocked**
  (no impact — union merge).
- the `parsed:` line in the add form is removed.
- **no extra elements**: no `effective for this sandbox: … domains/IPs` tally
  line — only what is asked for.

---

## Prerequisite: source tracking in the merge

The merged rule set is a union, so today `merge-allowlists.py` cannot tell
which entries came from baseline vs project. **Design requirement:** extend
`merge-allowlists.py` so each merged entry carries its source(s) —
`baseline`, `project`, or `both`. The TUI reads that to render the `SOURCE`
column and the 2-row merged entries below. (Not implemented in this design
pass.)

---

## 1. Resting layout — merged view with bound 2-row entries

When the **same entry** (same host + ports) exists in both baseline and project,
the two rows are **kept separate but bound together as a single unit** for
selection and sorting (no visually-merged cells — Textual `DataTable` cannot
row-span). The bound is shown with a distinct **bound selection color**
(different from single-entry rows). Within a bound, the user **sub-selects**
each individual rule (the baseline sub-row is faded/view-only; the project
sub-row is editable). Single-source entries are ordinary one-row units.

```
+----------------------------------------------------------------------------+
| Agent Sandbox                                       gateway: running        |
+----------------------------------------------------------------------------+
| [Sandboxes]*   [Network Rules (global)]   [Build & Images]                 |
+-----------------------------------+--------------------------------------------+
| [Sandbox]                         |  Network Log (7)   * Network Rules (9)  Mounts
|                                   |                                            |
| STATUS  PROJECT           HARNESS |  source: [All v]   type: [All v]          |
| ▶       photo_merge       pi      |                                            |
| ■       unknown_traf      pi      |  SOURCE    ENTRY                  PORTS    CATEGORY       OVERLAP
|                                   |  ---------------------------------------------------------------
|                                   |  baseline   *.exa.ai               443      ai-services     -
|                                   |  baseline   *.openai.com           443      ai-services     -
|                                   |  baseline   *.github.com           443      code-containers -
|                                   |  ┌ baseline   api.github.com         443      code-containers -   ┐ bound (2 rows)
|                                   |  └ project                                                         ┘ sub-selectable
|                                   |  project   raw.githubusercontent.com 443   -               domain
|   stop   exec   remove  info      |  baseline   @wsl-host              11434    -               -
|-----------------------------------|                                            |
|   + New Sandbox                   |                                            |

```
+----------------------------------------------------------------------------+
| Agent Sandbox                                       gateway: running        |
+----------------------------------------------------------------------------+
| [Sandboxes]*   [Network Rules (global)]   [Build & Images]                 |
+-----------------------------------+--------------------------------------------+
| [Sandbox]                         |  Network Log (7)   * Network Rules (9)  Mounts
|                                   |                                            |
| STATUS  PROJECT           HARNESS |  source: [All v]   type: [All v]          |
| ▶       photo_merge       pi      |                                            |
| ■       unknown_traf      pi      |  SOURCE    ENTRY                  PORTS    CATEGORY       OVERLAP
|                                   |  ---------------------------------------------------------------
|                                   |  baseline   *.exa.ai               443      ai-services     -
|                                   |  baseline   *.openai.com           443      ai-services     -
|                                   |  baseline   *.github.com           443      code-containers -
|                                   |  baseline   api.github.com         443      code-containers -   <- merged entry
|                                   |  project                                                        <- (row 2)
|                                   |  project   raw.githubusercontent.com 443   -               domain
|   stop   exec   remove  info      |  baseline   @wsl-host              11434    -               -
|-----------------------------------|                                            |
|   + New Sandbox                   |                                            |
+-----------------------------------+--------------------------------------------+
| ^c quit   / search   a:add   e:edit   d:delete   ?:help          v0.1        |
| > _                                                                          |
+----------------------------------------------------------------------------+
```

Reading the bound 2-row unit for `api.github.com:443`:
- Two physical rows: `baseline` (sub-row 1) + `project` (sub-row 2), same
  ENTRY/PORTS, different SOURCE/CATEGORY/OVERLAP.
- The pair is one **selection unit**: highlighting either sub-row highlights
  the whole bound in a **bound selection color** (distinct from single-row
  selection). `↑`/`↓` move between units (baseline→project within the bound, or
  to the next unit).
- Within a bound, `←`/`→` (or a second `↑`/`↓` pass) **sub-selects** an
  individual rule so `e`/`d` act on just that sub-row. The baseline sub-row is
  faded/view-only; only the project sub-row is editable here.

The `project` sub-row of a bound is editable; the `baseline` sub-row is faded
and not editable from this tab. Pure `baseline` rows (single-source) are also
faded; `e`/`d` on them pops a hint: *edit baseline in Network Rules (global)
tab — press `g`*.

### Sorting bound units

Sorting operates on **units**, not rows. For a given sort column the unit has
one key; rows inside a bound stay together (the bound never splits across the
table). Two approaches:

- **Primary-sub-row key (simpler).** Each bound has a deterministic intra-unit
  order (baseline before project). The unit's sort key = that primary
  sub-row's value in the chosen column. Shared columns (ENTRY, PORTS) are
  identical across sub-rows so the key is unambiguous; per-sub-row columns
  (SOURCE, CATEGORY, OVERLAP) use the primary sub-row's value. This is your
  "use the first row as the sorting criteria for the whole table" idea, with
  "first row" = the primary sub-row in a fixed intra-unit order.
- **Sort-within-bound then first-row key (your wording).** Apply the sort to
  the sub-rows inside the bound first (so the two rows have a defined order for
  that column), then use the now-first sub-row's value as the unit's key for
  the table. This makes the intra-unit order depend on the sort column (e.g.
  sorting by CATEGORY puts the sub-row with the smaller category first), which
  changes which sub-row is "primary" per sort. More dynamic, slightly more
  complex to render consistently.

Recommendation: **primary-sub-row key** — simpler, the bound's visual order
stays stable (baseline on top, project below) regardless of sort column, and
sorting still groups same-host pairs as one unit. The intra-unit order only
flips if the user explicitly sorts by SOURCE and wants project-first, which can
be a toggle rather than automatic.

Open question for you: when sorting by a per-sub-row column (CATEGORY /
OVERLAP), should the unit's key be the **baseline** sub-row's value or the
**project** sub-row's (the editable one)? Default suggestion: baseline, since
it's the stable/shared layer.

---

## 2. Action: `a` add rule — new page, per-project only

`a` opens a **new page** with the add form. Source is fixed to `project`
(the selected sandbox). No `parsed:` line. Overlap (not conflict) is shown
with its type; adding is always allowed.

```
+----------------------------------------------------------------------------+
| Agent Sandbox                                       gateway: running        |
+----------------------------------------------------------------------------+
| [Sandboxes]*   [Network Rules (global)]   [Build & Images]                 |
+-------------------------------+--------------------------------------------+
| [Sandbox]                     |  add rule - project: photo_merge           |
|                               |                                            |
| STATUS  PROJECT           HARN|  type    ( ) domain   (*) ip:port          |
| ▶       photo_merge       pi  |  entry   [api.github.com             ]     |
|                               |  ports   [443                         ]     |
|                               |                                            |
|                               |  overlap:   domain, port                  |
|                               |             *.github.com:443               |
|                               |                                            |
|                               |   enter:save   esc:cancel                  |
+-------------------------------+--------------------------------------------+
| ^c quit   / search   enter:save   esc:cancel                     v0.1     |
| > _                                                                          |
+----------------------------------------------------------------------------+
```

- Live validation via `normalize_domain` + `parse_port_spec` on every keystroke.
- `overlap:` lists the type(s) (`domain`, `port`, `ip` — multiple shown as
  `port, ip`) and the overlapping entry; `overlap: -` when none.
- Adding is **never blocked** — overlap is informational only (union merge has
  no impact). `enter:save` appends to
  `project-allowlist/<id>/allowed_domains.conf` (comments preserved), the list
  refreshes, and the merge/source/overlap recompute.

---

## 3. Action: `e` edit / `d` delete (project rows)

`e` on a project row (including the project row of a merged 2-row entry) opens
the same new-page form pre-filled; saving **replaces that exact line**
(byte-exact, comments preserved).

`d` is an inline confirm (no screen change):
```
| delete "api.github.com:443" (project) from photo_merge?  y:yes  n:no  esc:cancel |
```

`e`/`d` on a baseline row → faded + hint:
```
| baseline entries are edited in the Network Rules (global) tab - press g     |
```

---

## 4. Layout-change summary

| Action | What changes |
|---|---|
| `source:` / `type:` filter | List filters; shape unchanged |
| click column header | Sort marker flips asc/desc |
| `a` add | New page form; source fixed to project |
| `e`/`d` on project row | New-page form / inline confirm |
| `e`/`d` on baseline row | Faded + hint to use the global tab |
| select different sandbox | Merged list repopulates for that project |
