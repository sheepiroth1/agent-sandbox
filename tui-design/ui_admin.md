# ui_admin.md — Admin command line

Admin actions don't get a tab; they live in the bottom `>` input line in
**command mode** (press `:`). It is its own dedicated row — the "another room
for this at the bottom." Available from any tab/page.

`[!COMMENT]` applied:
- admin `:` commands get their own bottom row (the `> _` input in command mode).
- destructive ops confirm inline.

---

## 1. Command mode

Press `:`; the bottom line enters command mode. Typing a command + `enter` runs
it. Destructive commands confirm inline before executing.

```
| ^c quit   / search   n:new   ?:help                              v0.1        |
| : gateway stop                                                              |
+----------------------------------------------------------------------------+
| egress gateway: running -> stop?  y:yes  n:no  esc:cancel                   |
+----------------------------------------------------------------------------+
```

`esc` exits command mode without running. `:` and `/` (search) toggle the same
bottom line between modes.

---

## 2. Command table

All commands shell out to existing scripts — no new operations.

| Command | Runs | Notes |
|---|---|---|
| `:build sandbox-base` | `build_sandbox_image.py --sandbox-base` | cascades staleness to every harness/project image |
| `:build harness <h>` | `build_sandbox_image.py --harness <h>` | |
| `:build project <id>` | `build_sandbox_image.py --harness pi --project <id>` | |
| `:gateway start` | `egress/gateway/start_gateway.py` | |
| `:gateway stop` | `egress/gateway/stop_gateway.sh` | confirms inline |
| `:gateway restart` | stop + start | confirms inline |
| `:gc_instances` | `egress/gc_instances.py` | removes stale WireGuard instances |
| `:image prune` | `podman image prune` | confirms; never removes images in use |
| `:status` | prints gateway + image + sandbox summary to a lower popup | non-destructive |

The gateway indicator at top-right (`gateway: running` / `gateway: stopped`)
updates from `podman inspect egress-gateway` on a timer and after any
`gateway` command.

---

## 3. Layout-change summary

| Action | What changes |
|---|---|
| `:` | Bottom line enters command mode |
| destructive command | Inline confirm strip appears; nothing else moves |
| command runs | Top-right gateway dot may update; `:status` opens a lower popup |
