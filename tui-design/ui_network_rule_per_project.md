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
- **collapsable bound units**: overlapping rules group into a bound; collapsed
  shows the **most-permissive (superset)** rule with a `>` arrow and uses it as
  the sort key; `→` expands to show members (also sorted by the active column),
  `←` collapses back. A gutter column keeps alignment (see §1).

---

## Prerequisite: source tracking in the merge

The merged rule set is a union, so today `merge-allowlists.py` cannot tell
which entries came from baseline vs project. **Design requirement:** extend
`merge-allowlists.py` so each merged entry carries its source(s) —
`baseline`, `project`, or `both`. The TUI reads that to render the `SOURCE`
column and the 2-row merged entries below. (Not implemented in this design
pass.)

---

## 1. Resting layout — collapsable bound units

Rules that **overlap** form a **bound unit**: one rule is the **superset**
(the most permissive — a wildcard over an exact host, a broader CIDR, an
all-ports over specific ports). The unit is **collapsible**:

- **Collapsed (default):** only the **most-permissive (superset)** rule is
  shown, prefixed with a `>` arrow. The superset's value in the active sort
  column is the unit's sort key for the whole table.
- **`→` expands** the bound: the member rules appear below, each on its own
  row, **also sorted by the selected column**. The arrow becomes `v`. The user
  cycles through the members with `↑`/`↓`.
- **`←` collapses** the bound again; `↑`/`↓` return to cycling through the
  main table (unit to unit).

A leading **gutter column** holds the arrow (`>` collapsed / `v` expanded / blank
for single-entry rows) so the rest of the columns stay aligned. Single-entry
rows have a blank gutter and behave as ordinary rows.

Within an expanded bound, the **project** sub-rows are editable; **baseline**
sub-rows are faded/view-only (edit them on the global tab).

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
| ■       unknown_traf      pi      |    SOURCE   ENTRY                  PORTS   CATEGORY       OVERLAP
|                                   |    ------------------------------------------------------------
|                                   |        baseline   *.exa.ai               443    ai-services     -
|                                   |        baseline   *.openai.com           443    ai-services     -
|                                   |    >   baseline   *.github.com           443    code-containers -     <- collapsed bound (superset)
|                                   |        project   raw.githubusercontent.com 443 -               domain
|                                   |    v   baseline   *.docker.com            443    code-containers -     <- expanded bound
|                                   |        project   registry-1.docker.io    443    -               domain
|                                   |        baseline   @wsl-host              11434  -               -
|   stop   exec   remove  info      |                                            |
|-----------------------------------|                                            |
|   + New Sandbox                   |                                            |
+-----------------------------------+--------------------------------------------+
| ^c quit   / search   a:add   e:edit   d:delete   ?:help          v0.1        |
| > _                                                                          |
+----------------------------------------------------------------------------+
```

Reading the collapsed `*.github.com` bound: the wildcard is the superset (it
covers any project exact like `api.github.com`), so it is the row shown and the
sort key. Press `→` to expand and see the exact-host members beneath, sorted by
the active column.

### Sorting collapsable bound units

Sorting operates on **units**, never splitting a bound across the table.

- **Collapsed unit** sorts by its **superset** row's value in the chosen column
  (the most-permissive rule — the one already shown). This is the natural key
  because the superset is the representative rule.
- **Expanded unit**: the member rows inside the bound are **also sorted by the
  selected column** (intra-unit sort), and the unit as a whole still occupies
  one contiguous block, positioned by its superset's value. So the table sort
  orders units by their superset; the intra-bound sort orders members within
  each block by the same column.
- "Most permissive = superset" is determined by: wildcard > exact; larger CIDR
  > smaller; all-ports > a port set; more ports > fewer. Ties (e.g. the same
  entry in both baseline and project — identical host+ports) pick baseline as
  the representative (stable/shared layer).

This matches your idea: the most-permissive rule is the visible row and the
sort key for the table; expanding reveals the rest, also sorted by the chosen
column; `→`/`←` expand/collapse and cycle.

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
