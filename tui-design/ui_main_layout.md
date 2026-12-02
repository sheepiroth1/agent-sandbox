# ui_main_layout.md — Main layout (shell + sandbox list)

The default screen and the shared chrome every other tab/page sits in.

`[!COMMENT]` applied (from `docker_sbx_ui.md` + this file's review):
- top row `Sandbox` / `Image` / `Network Rules (global)` reused as top-level function tabs.
- sandboxes as a **borderless aligned table**: `STATUS` + `PROJECT` + `HARNESS` columns; new ones appended below.
- status as meaningful icons, not `>`/`#`/`o` glyphs: **▶ green play** = running, **■ red square** = stopped, **● yellow circle** = creating. (Rendered in color in the real UI.)
- **no image-state column, no time column** — starting auto-builds if needed.
- selected row is **bolded** (no arrow marker). `<-run` (← is the enter symbol) on the selected row means *press `enter` to run*; it flips to `stop` when that sandbox is already running.
- `* harness: pi` header line removed (harness is a column).
- left-side actions `stop exec remove info` live on the left panel, **not** repeated in the keybar. `+ New Sandbox` is `n:new`.
- `↑↓ select` / `Tab right-tabs` removed from the keybar (navigation is implied).
- `/ search` is a dedicated focused bottom element, scoped to the in-focus frame.
- `b build` removed from this screen (Build is its own top tab — see `ui_build_images.md`).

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
| STATUS  PROJECT           HARNESS |  7 total   3 allowed   4 blocked          |
| ▶       photo_merge       pi      |                                            |
| ■       unknown_traf      pi      |  Date              Host             Port Hits Status
| ●       pi_podman_test    pi      |  -----------------------------------------------
| ■       keepass           pi      |  01-12 16:47  api.anthropic.com      443  21  allowed
|                                   |  01-12 16:47  platform.claude.com     443   6  blocked
|                                   |  01-12 16:47  claude.com              443   3  allowed
|   stop   exec   remove  info      |  01-12 16:46  download.docker.com     443   2  blocked
|-----------------------------------|  01-12 16:46  ports.ubuntu.com        80   99+ blocked
|   + New Sandbox                   |  01-12 16:46  downloads.claude.ai     443  10  allowed
|                                   |  01-12 16:46  raw.githubusercontent.com443  2  blocked
+-----------------------------------+--------------------------------------------+
| ^c quit   / search   n:new   ?:help                              v0.1        |
| > _                                                                          |
+----------------------------------------------------------------------------+
```

- `photo_merge` is **bolded** and carries `<-run` (it is stopped → `enter` runs it). The whole right pane is scoped to it.
- Top tabs: `[Sandboxes]*` active. `[Network Rules (global)]` → `ui_network_rule_global.md`. `[Build & Images]` → `ui_build_images.md`.
- Right tabs (under `[Sandboxes]`): `* Network Log` active → `ui_network_log.md`; `Network Rules` → `ui_network_rule_per_project.md`; `Mounts` → `ui_mounts.md`.
- Lists are borderless, column-aligned tables. `allowed` renders **green**, `blocked` **red**. Hits cap at `99+`.
- The bottom `> _` line is the dedicated input: `/` = search the in-focus frame, `:` = admin command (`ui_admin.md`).
- `exec` does **not** hand the tty over. It copies the `podman exec -it <container> sh` command to the clipboard and notifies; the user pastes it into their own console. (See §2b.)

---

## 2. Action: `enter` — start / enter the container  `[!CHANGE]`

`enter` on the selected sandbox starts it (auto-building the image first if stale/missing — no separate build gate) and hands the terminal to the container's tty, exactly like `agent_sandbox_start.py --harness pi`. If already running, `enter` instead behaves like `exec` (§2b): copies the `podman exec` command to the clipboard for the user to paste.

`[!COMMENT]`: do **not** change the layout to show the start log. Show a **popup in the lower third** (dismissible) or nothing. The main layout stays put:

```
| ▶       photo_merge       pi      |  (right pane unchanged)                    |
|                                   |                                            |
|                                   |  +-- starting --------------------------+  |
|                                   |  | agent_sandbox_start.py --harness pi   |  |
|                                   |  | [●] container starting… handing tty   |  |
|                                   |  |                       esc: dismiss    |  |
|                                   |  +----------------------------------------+  |
+-----------------------------------+--------------------------------------------+
| ^c quit   / search   n:new   ?:help                              v0.1        |
| > _                                                                          |
+----------------------------------------------------------------------------+
```

On return: the row's icon flips (▶ running), `<-run` → `stop`, the Network Log refreshes with the session's traffic, popup dismisses.

---

## 2b. Action: `e` exec — copy command to clipboard

`e` (or `enter` on an already-running sandbox) does **not** hand the tty over.
It builds the exec command (`podman exec -it <container> sh`), copies it to the
system clipboard, and shows a notification. The user pastes it into their own
console to drop into the running container. No layout change:

```
| ▶       photo_merge       pi      |  (right pane unchanged)                    |
|                                   |                                            |
+-----------------------------------+--------------------------------------------+
| copied (clip.exe): podman exec -it photo_merge-pi-2a3b sh                   |
+----------------------------------------------------------------------------+
```

Clipboard tool is auto-detected: `clip.exe` on WSL, then `xclip` / `xsel` /
`wl-copy` / `pbcopy`. If none is found, the notification shows the command text
inline so the user can copy it manually.

---

## 3. Action: `info` — sandbox detail (new page)

`info` opens a **new page** (same left-panel shape) with the selected sandbox's details. No `<- back` button — `esc` returns.

```
+----------------------------------------------------------------------------+
| Agent Sandbox                                       gateway: running        |
+----------------------------------------------------------------------------+
| [Sandboxes]*   [Network Rules (global)]   [Build & Images]                 |
+-------------------------------+--------------------------------------------+
| [Sandbox]                     |  info                                      |
|                               |                                            |
| STATUS  PROJECT           HARN|  container   photo_merge-pi-2a3b           |
| ▶       photo_merge       pi  |  status      running                       |
|                               |  image       localhost/pi/...photo_merge.. |
|                               |  instance    2a3b                          |
|                               |  IP          10.100.0.12                   |
|                               |  net         agent-net-12                  |
|                               |  secrets     STRATA-API-KEY, EXA_API_KEY   |
|                               |  sessions    3                             |
|                               |  trust       trusted                       |
+-------------------------------+--------------------------------------------+
| ^c quit   / search   esc:back   ?:help                           v0.1      |
| > _                                                                          |
+----------------------------------------------------------------------------+
```

---

## 4. Action: select a different sandbox

Only the **right pane repopulates**; the left table and keybar stay. The newly selected row becomes bolded; its action label reflects running state (`<-run` if stopped, `stop` if running):

```
| ■       unknown_traf      pi      |  * Network Log (12)  Network Rules (5)  Mounts
|                                   |  12 total   4 allowed   8 blocked
```

---

## 5. The bottom input line (search vs command)

`> _` is one focused input that morphs by mode.

Search mode (`/`) — searches the **in-focus frame** only:
```
| / search [sandbox]: photo_                                                  |
```
- sandbox list → filter by project name
- Network Log → filter by host
- Network Rules → filter by entry
- Mounts → filter by path

Typing **changes the displayed rows in that frame** inline (yes — it filters the affected frame's contents in place; the other frames are untouched).

Command mode (`:`) — admin, see `ui_admin.md`:
```
| : gateway stop                                                              |
```
