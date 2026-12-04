# Plan: Pi extensions installed in the image

Status: implemented and tested (see "Tested after implementation").

## Goal

Extensions are installed by the Containerfiles, not on the host:

- the harness image (`image_build/harness_layer/pi/Containerfile`) installs the
  extensions every project gets;
- a project image (`image_build/project_layer/<project-id>/Containerfile`),
  built on top of it, adds its own.

The host keeps Pi's preferences, models and credentials, but no installed
packages and no package list. Adding an extension means putting its install
command in one of the two Containerfiles, with `RUN ` in front:

```dockerfile
RUN pi install npm:ext
RUN pi install https://github.com/user/ext
```

The same applies to any other command that installs or changes extensions
(`pi remove`, a pinned `pi install npm:ext@1.2.3`, ...).

## How it works

### One agent folder in the image: `/opt/pi-agent`

The pi Containerfile sets

```dockerfile
ENV PI_CODING_AGENT_DIR=/opt/pi-agent
```

so every `pi install` in the build writes there:

| What | Where |
|---|---|
| npm packages | `/opt/pi-agent/npm/node_modules/<name>` |
| git packages | `/opt/pi-agent/git/<host>/<path>` |
| the package list | `/opt/pi-agent/settings.json` (`packages`) |

The same `ENV` is in effect when the container runs, so Pi at run time reads
the folder the build filled. Pi loads the packages itself, from its own
settings. No `-e`, no launcher.

### Why not `~/.pi/agent`

1. **HOME is a mount.** In the container, HOME is the host's `$HOME` path,
   bind-mounted from `project_mounts/<project-id>/home/`. A bind mount hides
   everything the image has under that path, so anything a Containerfile
   installs in `~/.pi/agent` is invisible at run time.
2. **The image does not know HOME.** HOME is the host user's `$HOME`, chosen
   at start time. The Containerfiles are written without it.
3. A folder outside HOME avoids both. `/opt` is not mounted, so the image's
   content stays visible.

Possible addition: the start script makes `project_mounts/<id>/home/.pi/agent` a
symlink to `/opt/pi-agent`, so tools that hard-code `~/.pi/agent` still find
it. HOME is writable by the agent, so the script would have to check and
recreate the link at every start. Not needed for Pi itself
(`PI_CODING_AGENT_DIR`); only add it if something needs the path.

### settings.json: host preferences + harness packages + project packages

The host's `pi/agent/settings.json` holds only preferences (provider, model,
thinking levels, theme, compaction, `extensions: ["+builtin:mcp"]`, ...). It
has no `packages`.

Harness image:

```dockerfile
ENV PI_CODING_AGENT_DIR=/opt/pi-agent
RUN pi install npm:@juicesharp/rpiv-ask-user-question
RUN pi install npm:pi-web-access
...
# Host preferences last, so changing them does not rerun the installs above.
COPY --from=host-settings settings.json /tmp/host-settings.json
RUN <merge /tmp/host-settings.json into /opt/pi-agent/settings.json, keep "packages">
```

`build_sandbox_image.py` passes the host file with
`--build-context host-settings=<harness>/agent` (podman 5.7 supports it), so
`pi/agent/` does not have to be inside `harness_layer/pi/`.

Project image (`FROM ${AGENT_IMAGE}`, so it starts with the harness's
`/opt/pi-agent` and its `ENV`):

```dockerfile
RUN pi install npm:ext
```

`pi install` reads the existing settings.json and appends to `packages`.

Tested (throwaway container): a settings.json with only preferences, then
three `pi install` runs (plan-mode, pi-web-access, plan-mode again). The
preferences were kept, `packages` became `[plan-mode, pi-web-access]`, and the
second plan-mode install added no duplicate.

Result, in order: host preferences, then harness packages, then project
packages. One file, in the image.

Order note: if the merge step came before the installs, any settings change
would rerun every `pi install`. With the merge last, a settings change rebuilds
only that step. The harness image ID still changes, so project images go stale
and are rebuilt (their tag includes the harness image ID). The start script
already refuses a stale project image.

### Run time: what the start script mounts

Single entries on top of `/opt/pi-agent`, no mount over the whole folder (it
would hide `npm/`, `git/` and `settings.json`):

| Container path | Host | Mode |
|---|---|---|
| `/opt/pi-agent/auth.json` | `pi/agent/auth.json` | rw |
| `/opt/pi-agent/models.json` | `pi/agent/models.json` | ro |
| `/opt/pi-agent/APPEND_SYSTEM.md` | `pi/agent/APPEND_SYSTEM.md` | ro |
| `/opt/pi-agent/web-search.json` | `pi/agent/web-search.json` (extension config) | ro |
| `/opt/pi-agent/sessions` | `project_mounts/<id>/pi/sessions` | rw |
| `/opt/pi-agent/trust.json` | `project_mounts/<id>/pi/trust.json` | rw |

`settings.json` is not mounted; it comes from the image.

Which host entries get mounted: every top-level entry of `pi/agent/` except
`settings.json`, `npm`, `git`, `sessions` and Pi's own run-time files (`tmp`,
`bin`, `models-store.json`). That is close to what `AGENT_DIR_NOT_READ_ONLY`
does today.

### Ownership in the image

- `npm/`, `git/`, `settings.json`: owned by root, not writable by the
  container user (the host UID). The agent cannot change the installed
  extensions or the package list. If settings.json is changed with
  `/settings` inside a container, the save fails, as it does today with the
  read-only mount.
- `/opt/pi-agent` itself: writable by everyone (`chmod 1777`), because Pi
  writes lock files, `tmp/`, `bin/`, `models-store.json` there, and extensions
  write state (pi-web-access `last-seen-version.json`, plan-mode state, ...).

### State written in `/opt/pi-agent`: lost unless mounted

`/opt/pi-agent` has no host folder behind it. A host folder cannot be mounted
over all of it, because that would hide the image's `npm/`, `git/` and
`settings.json`. So whatever Pi or an extension writes there, other than the
mounted entries above, lands in the container's writable layer and is deleted
when the container stops (`podman run --rm`).

Today such writes land in `project_mounts/<id>/pi/temp-files/` and persist. In
the existing projects, temp-files holds only `models-store.json` (Pi's model
catalog cache, rebuilt on demand), so little is lost now.

Side effect, a security gain: temp-files is writable by the agent and persists,
and Pi loads extensions from `<agent folder>/extensions/` automatically. An
agent could drop a file there today and it would load at every later start of
that project. With `/opt/pi-agent`, such a file is gone when the container
stops.

But some state is worth keeping: caches (web search results, fetched pages,
model catalog) save tokens, API calls and time. Chosen design: keep the
listed entries in HOME, which already persists per project, through symlinks.
Two parts.

**1. Persist: listed entries live in HOME.** `pi/persist.conf` lists
entry names of `/opt/pi-agent`, one per line (`#` comments allowed). A
trailing `/` marks a folder. Example:

```
# Entries of /opt/pi-agent kept per project in HOME (/harness-store/)
models-store.json
pi-web-access/
```

- The file is global (applies to every project). What it keeps is stored per
  project, because HOME is per project (`project_mounts/<project-id>/home/`).
- Default: empty, so nothing is kept unless listed.
- `pi/` is the harness's host folder, so the harness is in the path. Another
  harness gets `<harness>/persist.conf` and its own `/harness-store/`,
  so several harnesses can work on one project without mixing their caches.

At start:

1. The start script reads `pi/persist.conf` and checks every entry. Never
   allowed: `npm`, `git`, `settings.json`, `extensions`, `skills`, `prompts`,
   `themes` (they would let the agent change what Pi loads), the entries the
   start script mounts (`auth.json`, `models.json`, `APPEND_SYSTEM.md`,
   `web-search.json`, `sessions`, `trust.json`), and anything with `/` inside
   the name or `..`. It stops with an error on such an entry.
2. For a folder entry, the start script creates
   `project_mounts/<project-id>/home//harness-store/<entry>/` on the host, as the
   user, if missing. (Created on the host, not in the container: a folder
   created by root in the container would not be owned by the user.)
3. It passes the checked list to the container (environment variable).
4. The entrypoint, still root, creates one symlink per entry in the image's
   `/opt/pi-agent` (the container's writable layer, gone at exit):
   `/opt/pi-agent/<entry>` -> `/harness-store/<entry>`. If the image
   already has something at that path, it is replaced by the link.
5. Then it drops to the user and starts the command, as today.

What happens on writes:

- **Folder entry**: everything the extension writes in it lands in HOME and
  persists. Renames inside the folder work.
- **File entry, first start**: the link points to a file that does not exist
  yet. The first write through the link creates it in HOME. No placeholder and
  no copy needed.
- **File entry saved by writing a temp file and renaming it over the original**:
  the rename replaces the link with a plain file in `/opt/pi-agent`. There is no
  error, but that save is not kept. The exit report (below) shows it. Such an
  entry can only be kept as part of a folder.

Security: the same as any other file in HOME, which the agent can already
write. The cached content can be changed by the agent; nothing Pi loads code
or settings from can be listed (step 1).

No new host folder, no extra mounts, no `paths.env` entry: the data is in
`project_mounts/<project-id>/home//harness-store/`.

Considered and dropped:

- A separate host folder `container-cache/<project-id>/<harness>/<entry>`
  bind-mounted per entry. A file entry cannot be bind-mounted before it
  exists (needs a copy at the first exit), and a temp-file-and-rename save
  fails on a single-file bind mount.
- Full container paths in the list. Every path in the image would need
  guarding (`/usr`, `/etc`, `/opt/pi-agent/npm`, ...), and mounts over system
  folders can break the image.

**2. Report at exit.** After the agent's command ends, still inside the
container (so `--rm` stays), the entrypoint lists what was written in
`/opt/pi-agent` and is about to be lost:

- files and folders written there that are neither mounted nor linked,
- listed file entries whose link was replaced by a plain file (renamed over).

A build-time stamp file (`/opt/pi-agent/.built`) and `find -newer` give the
list; Pi's own lock and temp files (`tmp/`, `*.lock`) are left out. The start
script prints it after the container exits:

```
[sandbox] Not kept (written in /opt/pi-agent):
          pi-web-access/   (2 files, 14 KB)
          models-store.json
        To keep them for the next starts of this project, add them to its persist.conf:
          ~/agent-sandbox/project_mounts/<id>/pi/persist.conf
        (or to ~/agent-sandbox/pi/persist.conf for every project), or add them in the TUI.
        This list is saved in ~/agent-sandbox/project_mounts/<id>/pi/.persist_report.tsv.
```

The same list is written to `/harness-store/.persist_report.tsv` (host:
`project_mounts/<id>/<harness>/.persist_report.tsv`), one line per entry:
`<name>\t<type>\t<files>\t<kb>`, type `dir`, `file` or `relinked`; files and
kb are empty unless dir. Written atomically as the host user; removed when
there is nothing to report.

Implemented: the report printed by the entrypoint to stderr. It also runs
after Ctrl+C and `podman stop` (tested); only SIGKILL skips it. See
architecture.md for the signal handling.

## Changes

| File | Change |
|---|---|
| `image_build/harness_layer/pi/Containerfile` | `ENV PI_CODING_AGENT_DIR=/opt/pi-agent`; the current extensions as `RUN pi install ...`; merge of the host settings last; ownership and `chmod` as above |
| `image_build/project_layer/Containerfile.example` | example `RUN pi install npm:...` line. Fix the comment: AGENT_IMAGE is passed by `build_sandbox_image.py`, not `agent_sandbox_start.py` |
| `image_build/build_sandbox_image.py` | `--build-context host-settings=<harness>/agent` for the harness build |
| `agent_sandbox_start.py` | `CONTAINER_AGENT_DIR = /opt/pi-agent`; single-entry mounts instead of temp-files plus read-only entries; drop the placeholder and temp-files code; stop if the host settings.json has `packages` (would be ignored) |
| `pi/agent/settings.json` | remove `packages`, `lastChangelogVersion`, `extensionChangelogVersions` (they come from the image now) |
| `pi/agent/npm/`, `git/`, `bin/`, `tmp/`, `pi-web-access/` | delete (`npm/` is 259 MB) |
| `project_mounts/<id>/pi/temp-files/` | no longer used; delete after migration (move `models-store.json` to `project_mounts/<id>/home//harness-store/` if it is listed in `pi/persist.conf`) |
| `pi/persist.conf` | new: entries of `/opt/pi-agent` to keep per project in HOME (empty by default) |
| `agent_sandbox_start.py` (persist) | read and check `pi/persist.conf`; create folder entries in `project_mounts/<id>/home//harness-store/`; pass the list to the container |
| entrypoint in `agent_sandbox_start.py` | at start: symlinks `/opt/pi-agent/<entry>` -> `/harness-store/<entry>`; at exit: report what was written in `/opt/pi-agent` and not kept |
| `README.md`, `architecture.md` | how to add an extension; `/opt/pi-agent`; the new mounts table; settings changes need a rebuild; the tree |
| `pi/agent/APPEND_SYSTEM.md` | update the paths table (`~/.pi/agent` -> `/opt/pi-agent`, what is kept) |

## User workflow after the change

Add or remove an extension:

1. Edit `image_build/harness_layer/pi/Containerfile` (every project) or
   `image_build/project_layer/<project-id>/Containerfile` (one project).
2. `image_build/build_sandbox_image.py --harness pi [--project <dir>]`
3. Start the container again.

Change the model, theme or other preferences:

1. Edit `pi/agent/settings.json` on the host.
2. Rebuild as above (only the settings step and the project layers rerun).

## Migration of the current extensions

From `pi/agent/settings.json`:

```dockerfile
RUN pi install npm:@juicesharp/rpiv-ask-user-question
RUN pi install npm:pi-web-access
RUN pi install npm:pi-lens
RUN pi install npm:@narumitw/pi-plan-mode
```

rpiv-ask-user-question has the filter `"extensions": ["+index.ts"]` in the
current settings. It is dropped: the package declares only one extension,
`./index.ts`, and `+index.ts` selects exactly that one, so the filter changes
nothing (most likely written by `pi config` when the extension was toggled).

If a package ever needs a filter (`!pattern`, `+path`, `-path`, `[]`), it is
part of that package's entry in settings.json, so it has to be set in the
image: a step after the `pi install` that edits the entry in
`/opt/pi-agent/settings.json`.

## Tested so far (throwaway containers of localhost/pi)

- `pi install npm:...` and `pi install https://github.com/...` at build time
  with `PI_CODING_AGENT_DIR` pointing outside HOME.
- `pi install` keeps existing preferences in settings.json, appends to
  `packages`, and does not duplicate an entry.
- Pi loads a package listed in settings.json from the npm folder in its agent
  folder (`/plan` appears).

## Tested after implementation (2026-11-20)

1. `pi install` in a project layer appends to the harness list: yes (npm
   package and a local path; a local path is stored relative, `../localext`).
   No root-owned leftovers in `/opt/pi-agent` after a project layer's install.
2. `pi remove <source>` in a project layer removes it from that image only:
   yes (also removes its npm folder).
3. npm install scripts are not run (npm's `allowScripts`: "1 package has
   install scripts not yet covered", `@ast-grep/cli` postinstall). pi-lens
   works anyway: `ast-grep --version` runs, its skills and commands load.
4. Pi starts offline and interactively with root-owned settings.json, `npm/`
   and `git/`. All four extensions load with origin "package"; nothing is
   installed at start. Pi writes `auth.json`, `models-store.json`,
   `pi-web-access/`, `sessions` as the user.
5. `--admin` (pi/agent entries read-write, settings.json not writable) and
   `--exec` (exit status passed through) work.
6. Persist: links created, writes land in `project_mounts/<id>/home//harness-store/`
   and are there at the next start (models-store.json and pi-web-access's
   `last-seen-version.json` are written through the links, not renamed over).
   A forbidden entry stops the start. A file dropped in `extensions/` is gone
   at the next start.
7. Exit report: after a normal exit, a non-zero exit, Ctrl+C and
   `podman stop` (the stop takes about 1 s; before the signal fix, 10 s and no
   report).
8. Network test suite: all pass except the real `GET` to the Windows host's
   model server, which is not reachable from WSL either (server not running,
   unrelated). The multi-agent probe was updated to `/opt/pi-agent/sessions`.

## Open questions

1. **Extension changelog notices.** Deferred. The user will test the behavior
   first. (Known so far: Pi records the last seen version in settings.json,
   which is read-only in the image.)
2. **Persist with symlinks** (untested): how Pi and pi-web-access behave
   with a linked file or folder in `/opt/pi-agent`, and which entries are saved
   by temp file + rename. Per-project lists could come later if needed.

## Decisions

- Agent folder: `/opt/pi-agent` (not `~/.pi/agent`, see above).
- No filter on rpiv-ask-user-question (see Migration).
- State written in `/opt/pi-agent` is not kept by default. Entries to keep are
  listed in `pi/persist.conf` (files and folders) and kept per project in
  HOME (`/harness-store/`, through symlinks from `/opt/pi-agent`); at exit
  the user is told
  what was written and not kept (see "State written in `/opt/pi-agent`").
- `--admin` stays for now (possible later use). It no longer installs
  extensions or edits the image's settings.json; installing and settings
  changes are done on the host plus a rebuild. Its mounts are changed to the
  `/opt/pi-agent` layout during implementation.
