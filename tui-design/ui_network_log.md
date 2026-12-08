# ui_network_log.md — Network Log tab

> **Status: implemented** (`tui/screens/network_log.py`, queries in
> `tui/controllers/logs.py`, tests in `tests/test_network_log.py`).
> The backend is in `network_log_plan.md` (repo root): a `netlog` process in
> the gateway joins the gateway tools' logs into
> `egress/gateway/logs/netlog.db` (SQLite, 3 days of history), and the TUI
> reads it with queries every 2 seconds.
>
> As implemented (TUI conventions over the mockup below): column headers are
> upper case with the TUI's sort markers (`DATE ▼1`), `s` opens the sort
> popup like the other tables, and the global `/` (search) filters it by host.
> A PROTO column (tcp / udp) follows PORT. Hits above 99 show `99+`. The last-viewed time per project is kept in
> `~/.config/agent-sandbox/settings.json` (`netlog_viewed`).

The live egress log for the **selected sandbox's project** (right tab under
`[Sandboxes]`). The allowlist is per project, so allowed/blocked is a project
decision: every sandbox of the project shows here, whichever row is selected.
Two rows of the same project (e.g. two harnesses) show the same log: they use
the same rules, so which sandbox or harness made a connection is not shown.

Changes from the per-sandbox design:
- a host blocked at DNS (the name is not allowed, so the client never
  connected) has no port: the Port column shows `-`.
- a connection blocked because the name it sent is not allowed (on an allowed
  address) shows that name (TLS SNI / HTTP Host) as host; status
  `blocked (name)`.

`[!COMMENT]` applied:
- one line per entry (not the grouped sbx style).
- ~~no `Proto` column~~ — changed: a `PROTO` column (`tcp` / `udp`) after PORT; TCP and UDP to the same host and port are separate rows. No ICMP (sandboxes cannot send it). No higher-level protocol (that would need a protocol reader).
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
|   stop   exec   remove  info      |  01-12 16:47 platform.claude.com    -      6   blocked
|-----------------------------------|  01-12 16:47 claude.com             443    3   allowed
|   + New Sandbox                   |  01-12 16:46 download.docker.com    -      2   blocked
|                                   |  01-12 16:46 ports.ubuntu.com       80    99+  blocked
|                                   |  01-12 16:46 downloads.claude.ai    443   10   allowed
|                                   |  01-12 16:46 cdn.example.net        443    2   blocked (name)
+-----------------------------------+--------------------------------------------+
| ^c quit   / search   n:new   ?:help                              v0.1        |
| > _                                                                          |
+----------------------------------------------------------------------------+
```

- `Date ^` header shows the active sort (newest first). Click any header to sort asc/desc.
- Host shows whatever the agent contacted — domain **or** raw IP. For a
  connection by IP, the name the project looked up for that IP is shown when
  there is one.
- Port `-`: blocked at DNS, so the client never connected.
- `Status` colored: allowed green, blocked red. `blocked (name)`: the address
  is allowed but the name sent (TLS SNI / HTTP Host) is not.
- The badge + tally are for the selected sandbox's project and count **new**
  entries (cleared on view).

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

Right pane repopulates with that sandbox's project log (unchanged if the new
row is the same project); left table and keybar unchanged. No shape change.
