# Common harness template — design

Status: implemented on branch `harness-template` (not committed yet). Code:
`helper_scripts/harness_config.py` (overlay, lower folder, JSON merge, changes, undo),
`agent_sandbox_start.py` (`main()`, `harness_mounts()`, `migrate_legacy_layout()`),
`image_build/sandbox_base/` (entrypoint, startup scripts, check), the three harness
Containerfiles, `image_build/project_layer/Containerfile.example`, the TUI Config tab.

## 1. Decisions

- A harness is `image_build/harness_layer/<name>/Containerfile`, a plain Containerfile:
  `FROM localhost/sandbox-base`, install the harness, `ENV <its own var>=/opt/<name>`, its
  startup scripts, `CMD ["<name>"]`. No labels; nothing else names a harness
  (`harness_contract.py` is gone).
- The config folder is `/opt/<harness>` for every harness (`/opt/pi`, `/opt/claude`,
  `/opt/codex`), outside HOME, set by `PI_CODING_AGENT_DIR`, `CLAUDE_CONFIG_DIR`, `CODEX_HOME`.
- Global harness config: `<repo>/<harness>/config/` (was `<harness>/agent/`). The host's config
  is not part of any image build (`merge-settings.js`, `finalize_agent.sh` and the
  `host-settings` build context are gone).
- Changes made in the sandbox (`codex mcp add`, `pi install`, `pi mcp add`, `claude mcp add`,
  settings, logins, sessions) are allowed, kept, and affect only that project. No shared login.
- Project config is the project's own `.pi` / `.claude` / `.codex`, used as it is (no copy, no
  extra mount). The harness merges global and project config itself.
- The project is mounted at `/work/<project>`, not in HOME. HOME is
  `project_mounts/<id>/home/`, shared by the project's harnesses.
- No review for now: no approval prompt, no `approved.json`, no `--approve-config`. The TUI
  Config tab shows what the project changed and can undo it.
- Per-project extensions: `RUN pi install ...` in the project's Containerfile (into `/opt/pi`
  in the image), or installed in the sandbox (kept in the project's layer).
- Project layer build arg: `HARNESS_IMAGE` (was `AGENT_IMAGE`).

## 2. Mounts

| Container | Host | Mode |
|---|---|---|
| `/opt/<h>` | overlay: lower `<repo>/<h>/config/`, or (image has files in `/opt/<h>`, pi) `<repo>/<h>/.cache/lower-<image id>-<hash>` = the image's `/opt/<h>` (hard links of `.cache/image-<id>`) with `config/` on top, JSON files in both merged; upper `project_mounts/<id>/<h>/config/` | rw, changes kept per project; global never changes |
| `/work/<project>` | the project (with its own `.pi`, `.claude`, `.codex`) | rw |
| `~` | `project_mounts/<id>/home/` | rw, kept |

JSON merge (pi `settings.json`): objects key by key, lists joined (image first, no duplicates),
the global value wins scalars. The overlay's work folder is per run
(`project_mounts/<id>/<h>/.work/<run>/`, removed after, not visible in the container). Runs of
the same project and harness at the same time share the upper folder (a NOTE is printed).

## 3. Startup scripts

- `sandbox-base`: `ENTRYPOINT /usr/local/bin/sandbox-entrypoint`. As root: `sandbox-startup-check
  --verify`, then `/etc/sandbox/startup_scripts.d/root/*` in name order; then `setpriv` to
  `HOST_UID`/`HOST_GID` (no capabilities) and `/usr/local/lib/sandbox/run-user`:
  `startup_scripts.d/user/*` in order, then `exec` the command (image `CMD`, or `sh -c <--exec>`).
  A failing script stops the start.
- The start script runs podman with `--init`, `--user 0`, no `--entrypoint`, no command unless
  `--exec`. It sets `SANDBOX_EGRESS=1` unless `--bypass-egress`.
- Each layer's build folder has `startup_scripts.d/root/` and `user/` (`.gitkeep` when empty),
  copied in at build. Ranges: base 000-099, harness 100-199, project 200-299. Names `NNN-<name>`.
- Base `root/010-wireguard`: brings up the tunnel (`sandbox_wg_up`) when `SANDBOX_EGRESS=1`.
- `sandbox-startup-check base|harness|project` (one POSIX sh script) at build: name format, no
  two scripts with the same number in a folder, new scripts in the layer's range, root-owned
  executable files writable only by root, lower layers' scripts unchanged and not removed.
  Records layer, path, sha256 in `/etc/sandbox/startup_scripts.d/.manifest`.
- `--verify` at start: exactly the scripts of the build, unchanged. Scripts are root's and the
  harness runs as the user, so they cannot change at run time.

## 4. Old data

`migrate_legacy_layout()` at the next start: `project_mounts/<id>/<h>/<entry>` (pi sessions,
`trust.json`, other stores) to `config/<entry>`; `persist.conf`, `.persist_report.tsv`,
`approved.json` removed; old `.pi` / `project/` copies left in place with a NOTE; `~/.claude`,
`~/.claude.json`, `~/.codex` in the project HOME to `config/`; pi session folder
`--home-<user>-<name>--` to `--work-<name>--`.

## 5. Verified

- Images rebuilt (sandbox-base, pi, claude, codex).
- Checker error cases stop the build: number outside the layer's range, two scripts with the
  same number, bad name, a lower layer's script changed. A script not in the manifest is
  refused at start. The user cannot modify the scripts at run time.
- pi `settings.json` merged: the image's 4 packages plus the user's settings.
- Tunnel comes up through `010-wireguard`.
- `codex mcp add` kept per project; the global folder unchanged.
- TUI suite 358/358.
- Network tests: single port, tunnel bypass, IPv6 single port, multi-sandbox pass.

## 6. Known gaps

1. No review: the harness in the sandbox can change the project's harness config (add an MCP
   server, install an extension) and it runs in later runs of that project. The Config tab
   shows it and can undo it. Future: a review.
2. Sandboxes of the same project and harness at the same time share the upper folder.
3. A project's own copy of a file stops following later edits of the global file.
4. HOME start-up files (`.bashrc`, `.gitconfig`, `.npmrc`) are not covered.
5. The project folder (`.git/hooks`, `.claude`, ...) is not monitored (future).
