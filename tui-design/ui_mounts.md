# ui_mounts.md — Mounts tab

The right tab under `[Sandboxes]`. Shows which host files/folders are
bind-mounted or symlinked into the selected sandbox. Replaces the sbx
"Filesystem Rules".

`[!COMMENT]` applied:
- left side uses the standard `[Sandbox]` panel layout (same as other tabs).
- `KEEP` column dropped; a single `PERSIST` flag (`*`) marks host-persisted mounts.
- the per-mount "inspect" overlay is removed (not needed).
- `/ search` is the shared bottom element; typing changes the displayed rows
  in the Mounts frame only.
- borderless aligned table.

---

## 1. Resting layout

```
+----------------------------------------------------------------------------+
| Agent Sandbox                                       gateway: running        |
+----------------------------------------------------------------------------+
| [Sandboxes]*   [Network Rules (global)]   [Build & Images]                 |
+-----------------------------------+--------------------------------------------+
| [Sandbox]                         |  Network Log (7)   Network Rules (2)   * Mounts
|                                   |                                            |
| STATUS  PROJECT           HARNESS |  CONTAINER PATH                HOST SOURCE            MODE TYPE
| ▶       photo_merge       pi      |  ---------------------------------------------------------------
| ■       unknown_traf      pi      |  ~                             PM/<id>/home            rw  bind  *
|                                   |  ~/<project>                   /home/user/.../photo    rw  bind  *
|                                   |  ~/<project>/.pi               PM/<id>/pi/.pi          rw  bind  *
|                                   |  /opt/pi-agent/models.json     .../pi/agent/models.json ro  bind  *
|   stop   exec   remove  info      |  /opt/pi-agent/APPEND_SYSTEM.. .../APPEND_SYSTEM.md    ro  bind  *
|-----------------------------------|  /opt/pi-agent/SYSTEM.md       .../SYSTEM.md            ro  bind  *
|   + New Sandbox                   |  /opt/pi-agent/web-search.json .../web-search.json      ro  bind  *
|                                   |  /opt/pi-agent/auth.json       .../auth.json            rw  bind  *
|                                   |  /opt/pi-agent/sessions        PM/<id>/pi/sessions      rw  bind  *
|                                   |  /opt/pi-agent/trust.json      PM/<id>/pi/trust.json    rw  bind  *
|                                   |  /opt/pi-agent/pi-web-access/  -> /harness-store/...     rw  link  *
|                                   |  /opt/pi-agent/models-store..  -> /harness-store/...     rw  link  *
|                                   |  /etc/wireguard/wg0.conf       gateway/instances/<i>/.. ro  bind
|                                   |  /dev/net/tun                  device                  -   dev
|                                   |                                            |
|                                   |  PM = ~/agent-sandbox/project_mounts/<id>  * = persisted on host
+-----------------------------------+--------------------------------------------+
| ^c quit   / search   ?:help                                      v0.1        |
| > _                                                                          |
+----------------------------------------------------------------------------+
```

- `HOST SOURCE` = host path. `PM/<id>/...` = `project_mounts/<id>/...` (resolved
  live from `paths.env`).
- `MODE` = `ro` / `rw` / `-`. `TYPE` = `bind` / `link` (symlink to
  `/harness-store/<name>`) / `dev`.
- `*` = persisted on the host after the container exits. Device-only rows
  (`/dev/net/tun`) carry no `*` and no persist flag — not tracked, per your note.
- The list is derived from `agent_sandbox_start.py`'s `mount_args` + the
  entrypoint persist-link loop, so it cannot drift from reality.

---

## 2. Action: `/ search`

Filters the Mounts frame inline by container path or host source. Only this
frame changes:

```
|                                   |  / search [mounts]: /opt/pi-agent         |
|                                   |  /opt/pi-agent/models.json   .../models.json   ro bind *
|                                   |  /opt/pi-agent/APPEND_SYSTEM.. .../APPEND_SYSTEM.md ro bind *
|                                   |  /opt/pi-agent/SYSTEM.md     .../SYSTEM.md     ro bind *
```

`esc` restores the full list.

---

## 3. Action: select a different sandbox

Mounts list repopulates for that sandbox; left table and keybar unchanged.
