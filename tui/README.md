# agent-sandbox TUI

Terminal UI for managing agent sandboxes, egress allowlists, and images. Runs
on the host (not inside a container) and drives the existing repo scripts.

## Install

```sh
python3 -m venv tui/.venv
tui/.venv/bin/pip install -e tui
```

This creates `tui/.venv/bin/agent-sandbox`.

## Run

From the repo root:

```sh
./agent-sandbox
```

Or directly:

```sh
tui/.venv/bin/agent-sandbox
```

## Layout

- **Top tabs**: Sandboxes · Network Rules (global) · Build & Images
- **Sandboxes tab**: left = sandbox list (status icon, project, harness);
  right = sub-tabs Network Log / Network Rules / Mounts, scoped to the
  selected sandbox.
- **Bottom line**: `/` search (filters the in-focus frame) · `:` admin command.

See `tui-design/*.md` for the full design and `tui-design/implementation_plan.md`
for the milestone plan.

## Notes

- Reuses the repo's existing Python modules (`helper-scripts/project_image.py`,
  `agent-sandbox-start.py`, `egress/sing-box/scripts/merge-allowlists.py`) —
  imported by path, never re-implemented.
- Shells out to the existing scripts for all actions (start/build/gateway/etc.).
- Profile cache: `~/.config/agent-sandbox/sandboxes.json`.
