# agent-sandbox TUI

Terminal UI for managing agent sandboxes, egress allowlists, and images. Runs
on the host (not inside a container) and drives the existing repo scripts.

## Install

```sh
python3 -m venv tui-python/.venv
tui-python/.venv/bin/pip install -e tui-python
```

This creates `tui-python/.venv/bin/agent-sandbox`.

## Run

From the repo root:

```sh
./agent-sandbox
```

Or directly:

```sh
tui-python/.venv/bin/agent-sandbox
```

## Layout

- **Top tabs**: Sandboxes · Network Rules (global) · Build & Images
- **Sandboxes tab**: left = sandbox list (status icon, project, harness);
  right = sub-tabs Network Log / Network Rules / Mounts, scoped to the
  selected sandbox.
- **Bottom bar**: the focused tab's actions, then `/` search (filters the
  in-focus table) · `g` gateway · `esc` back · `ctrl-c` exit.

## Tests

```sh
tui-python/.venv/bin/python tui-python/tests/run.py           # headless UI suites
tui-python/.venv/bin/python tui-python/tests/run.py --podman  # + podman integration
```

See `tui-design/*.md` for the full design and `tui-design/implementation_plan.md`
for the milestone plan.

## Notes

- Reuses the repo's existing Python modules (`helper_scripts/project_image.py`,
  `agent_sandbox_start.py`, `helper_scripts/merge_allowlist.py`) —
  imported by path, never re-implemented.
- Shells out to the existing scripts for all actions (start/build/gateway/etc.).
- Profile cache: `~/.config/agent-sandbox/sandboxes.json`.
