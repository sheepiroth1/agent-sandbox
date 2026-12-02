# ui_build_images.md — Build & Images tab

Its own **top-level** tab (`[Build & Images]`). Image inventory + build/rebuild
+ a build-log popup. This is the surface the sbx screenshot omits — needed
because a sandbox can't start if its image is missing/stale (and starting
auto-builds, but you may want to build explicitly).

`[!COMMENT]` applied:
- Build is its own top tab (not an overlay; no `b build` key on the Sandboxes screen).
- image list rendered as a **borderless aligned table**.
- **two sections**: compulsory images (base, harness, egress-gateway) at the
  top; project-level images at the bottom.
- keys: **`b:build`**, **`r:rebuild`**, **`R:rebuild all stale`**.
- in-focus image is **bolded** — no `selected: …` line, no `note`, no
  `a:build R:rebuild D:delete l:tail log` action strip.
- **cascade confirmation**: any modification action (build/rebuild/delete) on
  an image that has child layers affected by it pops a confirmation dialog
  listing the affected images.
- **BUILD LOG is a popup / message box** at the bottom, shown via `l:view log`;
  `esc` closes it. During a build, `esc:cancel build` is kept.

---

## 1. Resting layout

```
+----------------------------------------------------------------------------+
| Agent Sandbox                                       gateway: running        |
+----------------------------------------------------------------------------+
| [Sandboxes]   [Network Rules (global)]   * [Build & Images]                 |
+----------------------------------------------------------------------------+
|  IMAGE                                   STATE      SIZE     BUILT          |
|  --- compulsory ---                                                       |
|  localhost/sandbox-base:latest            current    98 MB    2 days ago     |
|  localhost/pi:latest                    current    1.16 GB  2 days ago     |
|  localhost/egress-gateway:latest        current    290 MB   3 days ago     |
|  --- project ---                                                          |
|  localhost/pi/...photo_merge-c15        stale       3.01 GB 10 days ago    |
|  localhost/pi/...keepass-a1b            current    1.2 GB   3 days ago     |
|                                                                            |
|   b:build   r:rebuild   R:rebuild all stale   l:view log   esc:back        |
+----------------------------------------------------------------------------+
| ^c quit   / search   b:build   r:rebuild   R:rebuild all stale   l:view log   esc:back  v0.1 |
| > _                                                                          |
+----------------------------------------------------------------------------+
```

- `STATE` = `current` / `stale` (from `project_image.expected_image()`). No
  "missing" state — starting a sandbox auto-builds if needed.
- The in-focus row is **bolded** (rendered in the real UI); no `selected:` line.
- `/ search` filters the image list (both sections).

---

## 2. Action: `b:build` / `r:rebuild` on a project image

Build/rebuild the in-focus project image. The BUILD LOG opens as a **popup at
the bottom** and streams live; `esc` closes the popup (and, during a build,
`esc:cancel build` cancels).

```
|  localhost/pi/...photo_merge-c15        building   3.01 GB 10 days ago    |
|                                                                            |
|  +-- BUILD LOG -------------------------------------+                      |
|  | => build_sandbox_image.py --harness pi --project |                      |
|  |    --home-user-...--                             |                      |
|  | => podman build --pull=never --build-arg         |                      |
|  |    AGENT_IMAGE=localhost/pi:latest               |                      |
|  | STEP 1/6: FROM localhost/pi:latest               |                      |
|  | STEP 2/6: RUN apt-get update && apt-get install  |                      |
|  | * fetching...                                    |                      |
|  |                                esc:cancel build  |                      |
|  +--------------------------------------------------+                      |
+----------------------------------------------------------------------------+
| ^c quit   / search   esc:cancel build                              v0.1    |
| > _                                                                          |
+----------------------------------------------------------------------------+
```

On success the row flips to `current`. `esc` during a build sends SIGINT; the
popup freezes `✗ cancelled` and the partial image is cleaned.

`l:view log` re-opens the popup after it has been closed (e.g. to inspect a
finished build's output); `esc` closes it again.

---

## 3. Action: cascade confirmation (child layers affected)

A modification on an image that child layers depend on pops a **confirmation
dialog** naming every affected image. Example: rebuilding `sandbox-base`
invalidates every harness and project image built on it.

```
|  localhost/sandbox-base:latest            building   98 MB    2 days ago    |
|                                                                            |
|  +-- confirm rebuild -- sandbox-base ----------------+                       |
|  | Rebuilding sandbox-base invalidates these images: |                       |
|  |   - localhost/pi:latest                         |                       |
|  |   - localhost/pi/...photo_merge-c15             |                       |
|  |   - localhost/pi/...keepass-a1b                 |                       |
|  | They will be marked stale until rebuilt.        |                       |
|  |                            y:yes   n:no   esc:cancel                  |
|  +-------------------------------------------------+                       |
+----------------------------------------------------------------------------+
| ^c quit   / search   y:confirm   esc:cancel                        v0.1    |
| > _                                                                          |
+----------------------------------------------------------------------------+
```

- The dialog lists **only affected child images** (derived from the image
  layering: harness images `FROM sandbox-base`; project images `FROM <harness>`).
  Images built from a different base (e.g. `egress-gateway`, which is not built
  on `sandbox-base`) are **omitted** entirely.
- `y` proceeds; after the build, dependent rows flip to `stale` (per the
  README: "After you change sandbox-base, run it again for each harness").
- `n` / `esc` aborts, no change.

The same confirmation pattern applies to `delete` on an image with dependents,
and to `rebuild` on a harness image (affects its project images).

---

## 4. Action: `R` rebuild all stale

Rebuilds every image currently `stale`, in dependency order (sandbox-base →
harness → projects). One confirmation dialog lists the stale set in build
order. On `y`, each `build_sandbox_image.py` runs **in sequence**, streaming
into one BUILD LOG popup (`job 1/N`, `job 2/N`, …). `esc` terminates the
current build and **skips the remainder**. On completion the inventory
refreshes. Images with no build command (e.g. `egress-gateway`, built via
`egress/build.sh`) are skipped with a notice.

---

## 5. Layout-change summary

| Action | What changes |
|---|---|
| `/ search` | Image list filters inline (both sections) |
| `b`/`r` on project image | BUILD LOG popup opens at bottom, streams; row → `building` |
| `b`/`r`/`delete` on image with children | Cascade confirmation dialog lists affected images |
| `R` rebuild all stale | Confirmation once (full set); builds run in order |
| `l:view log` | Re-opens BUILD LOG popup |
| `esc` | Closes popup (or `esc:cancel build` during a build) |
| Build completes | Row flips to `current`; dependent rows may flip to `stale` |
