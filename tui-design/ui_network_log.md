# ui_network_log.md — Network Log tab

> **Status: implementation removed (pending backend support).**
> The egress gateway does not yet emit a structured per-connection
> allowed/blocked log, so the Network Log tab cannot be implemented usefully
> yet. The tab currently renders a placeholder. Implementing it likely requires
> modifying the egress gateway (sing-box route-logging + a structured output
> the TUI can read). The design below is the target once that backend exists.

The live egress log for the **selected sandbox** only (right tab under `[Sandboxes]`).

`[!COMMENT]` applied:
- one line per entry (not the grouped sbx style).
- no `Proto` column.
- **port is its own column**.
- both **IP and Domain** hosts in the Host column.
- columns are **sortable** (click header; sort marker `^`/`v`).
- `allowed` = green, `blocked` = red.
- borderless aligned table.
- **tab badge counts NEW (unseen) entries**, not cumulative — max 3 chars,
  `99+` when above 99. The badge clears when the user views the tab. The tally
  line likewise reflects the new/unseen set (it resets on view); the log rows
  themselves remain visible as history.

> Note on `SOURCE`: the `[!COMMENT]` "per-project and baseline as a column"
> wording was resolved as applying to **Network Rules** (see
> `ui_network_rule_per_project.md`), because a logged connection is matched
> against the *merged* rule set, not a single source rule. The Network Log
> therefore has no SOURCE column. If you want the log to show *which merged
> rule* matched each connection, say so and I'll add a `RULE` column.

---

## 1. Resting layout

```
+----------------------------------------------------------------------------+
| Agent Sandbox                                       gateway: running        |
+----------------------------------------------------------------------------+
| [Sandboxes]*   [Network Rules (global)]   [Build & Images]                 |
+-----------------------------------+--------------------------------------------+
| [Sandbox]                         |  * Network Log (7)   Network Rules (2)   Mounts
|                                   |                                            |
| STATUS  PROJECT           HARNESS |  7 new   3 allowed   4 blocked            |
| ▶       photo_merge       pi      |                                            |
| ■       unknown_traf      pi      |  Date ^     Host                  Port  Hits  Status
|                                   |  ------------------------------------------------
|                                   |  01-12 16:47 api.anthropic.com      443   21   allowed
|   stop   exec   remove  info      |  01-12 16:47 platform.claude.com    443    6   blocked
|-----------------------------------|  01-12 16:47 claude.com             443    3   allowed
|   + New Sandbox                   |  01-12 16:46 download.docker.com    443    2   blocked
|                                   |  01-12 16:46 ports.ubuntu.com       80    99+  blocked
|                                   |  01-12 16:46 downloads.claude.ai    443   10   allowed
|                                   |  01-12 16:46 raw.githubusercontent.com 443  2   blocked
+-----------------------------------+--------------------------------------------+
| ^c quit   / search   n:new   ?:help                              v0.1        |
| > _                                                                          |
+----------------------------------------------------------------------------+
```

- `Date ^` header shows the active sort (newest first). Click any header to sort asc/desc.
- Host shows whatever the agent contacted — domain **or** raw IP.
- `Status` colored: allowed green, blocked red.
- The badge + tally are for the selected sandbox and count **new** entries
  (cleared on view).

---

## 2. Action: `/ search`

Filters the log inline by host (substring). Only the log frame changes:

```
|                                   |  / search [network-log]: anthropic         |
|                                   |  01-12 16:47 api.anthropic.com      443   21  allowed
|                                   |  01-12 16:47 platform.claude.com    443    6  blocked
```

`esc` clears the search and restores the full log.

---

## 3. Action: select a different sandbox

Right pane repopulates with that sandbox's log; left table and keybar unchanged. No shape change.
