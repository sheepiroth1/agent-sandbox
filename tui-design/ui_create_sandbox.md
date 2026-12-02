# ui_create_sandbox.md — New Sandbox page

A **new page** reached from `n:new` (or `+ New Sandbox` on the Sandboxes
screen). Full-page form — no left `[Sandbox]` panel.

`[!COMMENT]` applied:
- create sandbox is a **new page**, full-page form (no left `[Sandbox]` panel).
- fields: **project folder** (suggest based on OS path), **harness** (populated
  from available Containerfiles), **egress gateway** checkbox (default **on**),
  **ipv6** checkbox (default **off**). That is all — no `--base-image`, no
  `exec` (exec is already on the left panel after creation).
- **enforce the agent-sandbox path** — not allowed to create there.
- **no `preview`**, **no `id`**, **no `image`**, **no `no-go`** lines. If
  something is wrong (e.g. the path is inside `AGENT_SANDBOX_ROOT`), show it in
  a **message box below** the form.
- **no `s:save`** — only `enter:create`, which registers the profile and starts
  it (auto-building if needed), then hands the terminal to `pi`.

---

## 1. Resting layout

```
+----------------------------------------------------------------------------+
| Agent Sandbox                                       gateway: running        |
+----------------------------------------------------------------------------+
| [Sandboxes]*   [Network Rules (global)]   [Build & Images]                 |
+----------------------------------------------------------------------------+
|  create sandbox                                                            |
|                                                                            |
|  project folder [____________________]    browse...                        |
|  harness        [pi v]                                                     |
|  [x] egress gateway (use the egress gateway + network rules)              |
|  [ ] ipv6                                                                  |
|                                                                            |
|   enter:create   esc:cancel                                                |
|                                                                            |
|  (message box appears here only on error)                                  |
+----------------------------------------------------------------------------+
| ^c quit   / search   enter:create   esc:cancel                    v0.1     |
| > _                                                                          |
+----------------------------------------------------------------------------+
```

- **project folder** picker: suggests paths based on the OS / recent dirs.
  Typing a path or picking via `browse…`.
- **harness** dropdown populated from `HARNESS_LAYER_DIR/*/Containerfile`
  (today: `pi`; any new harness folder appears automatically).
- **egress gateway** checkbox, default `[x]` (on) → managed network through the
  gateway with network rules; unchecked → `--bypass-egress` (direct podman
  networking).
- **ipv6** checkbox, default `[ ]` (off).

---

## 2. Action: error — path inside agent-sandbox (no-go)

No layout change; a **message box** appears below the form:

```
|   enter:create   esc:cancel                                                |
|                                                                            |
|  +-- error ------------------------------+                                 |
|  | /home/user/agent-sandbox is inside the |                                 |
|  | sandbox folder (no-go area). Choose a  |                                 |
|  | project folder outside it.             |                                 |
|  |                          esc: dismiss   |                                 |
|  +----------------------------------------+                                 |
+----------------------------------------------------------------------------+
```

`enter:create` is dimmed while the error is shown. The check reuses
`agent-sandbox-start.py:inside_sandbox_dir()`. Other errors (invalid harness,
unreadable folder, etc.) surface in the same message box.

---

## 3. Action: `enter:create`

Registers the profile in `sandboxes.json` and starts the sandbox (auto-building
the image first if stale/missing), then hands the terminal to `pi` — same
lower-third popup as a normal start (`ui_main_layout.md` §2). On return, the
new sandbox appears in the left list (▶ running) and is selected; the page
returns to the main screen.

```
|  +-- starting --------------------------+                                  |
|  | agent-sandbox-start.py --harness pi   |                                 |
|  | [●] container starting… handing tty   |                                 |
|  |                       esc: dismiss    |                                 |
|  +----------------------------------------+                                 |
```

No `s:save` / draft concept — creation and start are one action.

---

## 4. Layout-change summary

| Action | What changes |
|---|---|
| type / pick folder, harness, checkboxes | Form fields update; no preview lines |
| error (no-go / invalid) | Message box appears below the form; `enter:create` dims |
| `enter:create` | Lower-third start popup; on return → main screen with new row selected |
