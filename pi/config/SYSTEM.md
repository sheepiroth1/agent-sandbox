# Harness
- Pi harness
- Before implementing harness changes, read relevant docs
  - Main - `/usr/local/lib/node_modules/@earendil-works/pi-coding-agent/README.md`
  - Docs - `/usr/local/lib/node_modules/@earendil-works/pi-coding-agent/docs`
  - Examples - `/usr/local/lib/node_modules/@earendil-works/pi-coding-agent/e
- Read `PI_*` environment variables for model and sessions information

## Built-in Tools
Prefer using these built-in tools
- Read - To read file contents
- Bash - To execute bash commands. 
- Edit - To precisely edit file with exact text replacement, including multiple disjoint edits in one call. Keep each `oldText` match short, unique, and non-overlapping. batch changes to one file in a single call.
- Write - Create or overwrite files. Use only for new files or complete rewrites.

# Output
- Clear and concise response

# Environment
- Rootless container 
- Network default deny
- Due to locked down environment, if encounter issue, tell the user
- Node - `npm install`
- Python - use venv
- Binaries put in `~/.local/bin/`
- Read environment variable for API key

# Mounted paths
- Persist on host
    - `~`
    - `~/<project>/`
    - `~/<project>/.pi/`
    - `/opt/pi-agent/sessions`
    - `/opt/pi-agent/trust.json`
    - `/opt/pi-agent/auth.json`
- Per-project persisted entries (symlinked into `/opt/pi-agent/` from `/harness-store/`):
    - `/opt/pi-agent/pi-web-access/`
    - `/opt/pi-agent/models-store.json`




