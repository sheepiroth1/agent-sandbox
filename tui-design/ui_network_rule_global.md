# ui_network_rule_global.md — Network Rules (global / baseline tab)

A separate **top-level** tab (`[Network Rules (global)]`). This is the baseline
allowlist editor — the only place baseline entries are added / edited / removed.
It manages the rules only; it has **nothing to do with the selected sandbox**
and does **not** evaluate conflicts against any project.

`[!COMMENT]` applied:
- `CONFLICT` column removed — this tab is pure rule management, not evaluation.
- **category** is a searchable dropdown, **blank by default**. Typing a name not
  in the list **creates** it (writes `allowed_domains.d/<name>.conf` +
  `allowed_ips.d/<name>.conf`); duplicate names are refused inline. No separate
  `c:new category` action.
- `type` (in the add/edit form) is **domain / ip / ip-cidr**.
- port is its own column; both IP and Domain; one line per entry; sortable.
- borderless aligned table; search is the dedicated bottom line.

---

## 1. Resting layout

```
+----------------------------------------------------------------------------+
| Agent Sandbox                                       gateway: running        |
+----------------------------------------------------------------------------+
| [Sandboxes]   * [Network Rules (global)]   [Build & Images]                 |
+----------------------------------------------------------------------------+
|  source: baseline    type: [All v]    category: [All v]                     |
|                                                                            |
|  ENTRY                       PORTS    CATEGORY                              |
|  -----------------------------------------------------------------------   |
|  *.exa.ai                     443      ai-services                          |
|  *.openai.com                 443      ai-services                          |
|  *.anthropic.com              443      ai-services                          |
|  *.github.com                 443      code-containers   <- selected         |
|  *.npmjs.org                  443      pkg-managers                        |
|  registry.npmjs.org           443      pkg-managers                        |
|  @wsl-host                    11434    -                                   |
|  10.0.0.0/8                   80,443   -                                   |
|                                                                            |
|  selected: *.github.com:443   category: code-and-containers.conf            |
|   a:add   e:edit   d:delete   /:filter                                      |
+----------------------------------------------------------------------------+
| ^c quit   / search   a:add   e:edit   d:delete   esc:back          v0.1 |
| > _                                                                          |
+----------------------------------------------------------------------------+
```

- `source:` is fixed to `baseline` here (this tab only edits baseline).
- `type:` filter: All / Domains / IP:port.
- `category:` filter: All, or one of the `.d/*.conf` categories, or `catch-all`
  (entries in `allowed_domains.conf` itself, shown as `-`).
- `CATEGORY` column is **editable**: change it to move an entry between the
  catch-all file and a `.d/<category>.conf`.
- No `SOURCE` column (everything is baseline). No `CONFLICT` column.

---

## 2. Action: `a` add baseline rule

New-page form (same shape as the per-project add, but source fixed to baseline,
plus a category picker):

```
|  add rule - baseline                                                       |
|  type    ( ) domain   ( ) ip   (*) ip-cidr                                 |
|  entry   [*.docker.com               ]                                    |
|  ports   [443                         ]                                    |
|  category [____________________]   (blank = catch-all; type to search/create)|
|                                                                            |
|   enter:save   esc:cancel                                                  |
```

- `type` = **domain** / **ip** / **ip-cidr**.
- `category` is a searchable dropdown, **blank by default** (blank → catch-all
  `allowed_domains.conf`). Typing a name not in the list **creates** it (writes
  `allowed_domains.d/<name>.conf` + `allowed_ips.d/<name>.conf`); duplicates
  refused inline.
- `enter:save` appends to the chosen file (comments preserved). The gateway
  hot-reloads on file change — no restart needed.

---

## 3. Action: `e` edit / `d` delete

`e` opens the new-page form pre-filled; saving replaces that exact line
(byte-exact, comments preserved). Changing `category` moves the entry between
files (the form notes the move: `moves: ai-services → catch-all`).

`d` is an inline confirm:
```
| delete "*.docker.com:443" (baseline, cloud-storage)?  y:yes  n:no  esc:cancel |
```

---

## 4. Layout-change summary

| Action | What changes |
|---|---|
| `type:` / `category:` filter | List filters; shape unchanged |
| click column header | Sort marker flips asc/desc |
| `a` add | New page form; type = domain/ip/ip-cidr; category searchable dropdown |
| type new category name in `category` | Creates `.d/<name>.conf` on save (refuses duplicates) |
| `e` edit (change category) | New page form; notes the file move |
| `d` delete | Inline confirm |
