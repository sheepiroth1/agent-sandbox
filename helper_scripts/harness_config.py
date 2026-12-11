"""The harness's config folder in the sandbox: /opt/<harness>, an overlay, per project.

    /opt/<harness> = overlay of
      lower (read-only): what the harness image puts in /opt/<harness> (pi: its
                         extensions and settings.json), with the global harness
                         config <repo>/<harness>/config/ on top, see lower_dir()
      upper (read-write, kept): project_mounts/<id>/<harness>/config/

Every harness uses /opt/<harness>: its Containerfile points the harness there
with a normal ENV line (e.g. ENV CODEX_HOME=/opt/codex). Everything written
there lands in the project's upper folder: the harness's state (sessions,
logins) and every config change (`codex mcp add`, `pi install`, settings). The
global config and other projects never change. A global file stops showing in
a project once the project has its own copy of it.

Host layout:
  project_mounts/<id>/<harness>/config/       the overlay's upper folder (rw, kept)
  project_mounts/<id>/<harness>/.work/<run>/  scratch folder the overlay needs
                                              while one container runs (podman's
                                              workdir); deleted when it exits
  <repo>/<harness>/.cache/                    lower folders built from an image
"""
from __future__ import annotations

import json
import os
import secrets
import shutil
import stat
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

CONFIG = "config"
WORK = ".work"
CACHE = ".cache"


def config_dir(harness: str) -> str:
    """The harness's config folder in the container."""
    return f"/opt/{harness}"


@dataclass
class Layout:
    base: Path          # project_mounts/<id>/<harness>/

    @property
    def upper(self) -> Path:
        return self.base / CONFIG

    @property
    def work_root(self) -> Path:
        return self.base / WORK


# ---- the lower folder ------------------------------------------------------

def image_id(image: str) -> str:
    return subprocess.run(["podman", "image", "inspect", "--format", "{{.Id}}", image],
                          capture_output=True, text=True, check=True).stdout.strip()


def _extract(image: str, path: str, dest: Path) -> None:
    """Copy `path` out of the image into dest (an existing, empty folder).
    Nothing is copied if the image has no such folder."""
    cid = subprocess.run(["podman", "create", "--entrypoint", "/bin/true", image],
                         capture_output=True, text=True, check=True).stdout.strip()
    try:
        subprocess.run(["podman", "cp", f"{cid}:{path}/.", str(dest)], capture_output=True)
    finally:
        subprocess.run(["podman", "rm", "-f", cid], capture_output=True)


def _digest(path: Path, h) -> None:
    """Content of a file or folder tree into hash `h` (names, modes, bytes)."""
    st = path.lstat()
    h.update(f"{path.name}\0{stat.S_IFMT(st.st_mode)}\0{stat.S_IMODE(st.st_mode)}\0".encode())
    if stat.S_ISLNK(st.st_mode):
        h.update(os.readlink(path).encode())
    elif stat.S_ISDIR(st.st_mode):
        for child in sorted(path.iterdir()):
            _digest(child, h)
    elif stat.S_ISREG(st.st_mode):
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)


def merge_json(base, top):
    """`top` over `base`: objects merged key by key, lists joined (base first,
    no duplicates), anything else from `top`."""
    if isinstance(base, dict) and isinstance(top, dict):
        out = dict(base)
        for k, v in top.items():
            out[k] = merge_json(base[k], v) if k in base else v
        return out
    if isinstance(base, list) and isinstance(top, list):
        return base + [v for v in top if v not in base]
    return top


def _json(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _publish(tmp: Path, final: Path) -> None:
    """Rename the finished folder tmp to final. Two sandboxes that start at the
    same time can both build it: final is named after its content, so if the
    other one got there first, its folder is the same and ours is dropped."""
    try:
        os.rename(tmp, final)
    except OSError:
        if not final.is_dir():
            raise
        shutil.rmtree(tmp, ignore_errors=True)


def lower_dir(harness: str, *, image: str, global_dir: Path, cache_root: Path) -> Path:
    """The overlay's lower folder.

    If the image has nothing in /opt/<harness>: the global config folder itself.
    Otherwise a folder built from the image's /opt/<harness> (hard links of one
    copy per image) with the global entries copied on top. An entry in both is
    the global one, except a JSON file in both, which is merged (merge_json; e.g.
    pi's settings.json: the image's "packages" with the user's settings). Built
    once per image and global content in cache_root (<repo>/<harness>/.cache/),
    and never written to."""
    import hashlib
    cache_root.mkdir(parents=True, exist_ok=True)
    iid = image_id(image)[:12]
    img = cache_root / f"image-{iid}"
    if not img.is_dir():
        tmp = Path(tempfile.mkdtemp(dir=cache_root, prefix=".tmp-image-"))
        _extract(image, config_dir(harness), tmp)
        _publish(tmp, img)
    if not any(img.iterdir()):
        return global_dir
    entries = sorted(global_dir.iterdir()) if global_dir.is_dir() else []
    h = hashlib.sha256(iid.encode())
    for p in entries:
        _digest(p, h)
    lower = cache_root / f"lower-{iid}-{h.hexdigest()[:12]}"
    if lower.is_dir():
        return lower
    tmp = Path(tempfile.mkdtemp(dir=cache_root, prefix=".tmp-lower-"))
    subprocess.run(["cp", "-al", f"{img}/.", str(tmp)], check=True)
    for p in entries:
        target = tmp / p.name
        merged = None
        if p.suffix == ".json" and p.is_file() and target.is_file():
            a, b = _json(target), _json(p)
            if a is not None and b is not None:
                merged = merge_json(a, b)
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target)
        elif target.exists() or target.is_symlink():
            target.unlink()          # a hard link: the image copy stays as it is
        if merged is not None:
            target.write_text(json.dumps(merged, indent=2) + "\n")
        elif p.is_dir() and not p.is_symlink():
            shutil.copytree(p, target, symlinks=True)
        else:
            shutil.copy2(p, target, follow_symlinks=False)
    _publish(tmp, lower)
    return lower


def gc_cache(cache_root: Path, keep: Path) -> None:
    """Remove cached lower folders and image copies that no container uses.
    A container's mounts name its lower folder (podman inspect)."""
    if not cache_root.is_dir():
        return
    ids = subprocess.run(["podman", "ps", "-aq"], capture_output=True, text=True).stdout.split()
    used = subprocess.run(["podman", "inspect", *ids], capture_output=True,
                          text=True).stdout if ids else ""
    dirs = list(cache_root.iterdir())
    in_use = {d for d in dirs if d == keep or str(d) in used}
    # An image copy stays while a lower folder built from it is in use, and for
    # the image of `keep`.
    images = {f"image-{d.name.split('-')[1]}" for d in in_use if d.name.startswith("lower-")}
    if keep.parent == cache_root and keep.name.startswith("image-"):
        images.add(keep.name)
    for d in dirs:
        if d in in_use or d.name in images:
            continue
        if d.name.startswith(("lower-", "image-")):
            shutil.rmtree(d, ignore_errors=True)


# ---- the per-run work folder ----------------------------------------------

def new_work_dir(layout: Layout) -> Path:
    """The overlay's scratch folder for one run (one per run: runs of the same
    project at the same time share the upper folder, never a work folder)."""
    work = layout.work_root / secrets.token_hex(4)
    work.mkdir(parents=True)
    return work


def remove_work_dir(work: Path) -> None:
    """The overlay leaves folders owned by container UIDs in it: remove it in
    podman's user namespace."""
    subprocess.run(["podman", "unshare", "rm", "-rf", "--", str(work)], capture_output=True)


def overlay_volume(lower: Path, target: str, upper: Path, work: Path) -> str:
    for p in (lower, upper, work):
        if any(c in str(p) for c in ",:"):
            raise RuntimeError(f"{p}: a path with ',' or ':' cannot be an overlay mount")
    return f"{lower}:{target}:O,upperdir={upper},workdir={work}"


# ---- what a project changed -------------------------------------------------

OPAQUE_XATTRS = ("user.overlay.opaque", "trusted.overlay.opaque", "user.fuseoverlayfs.opaque")


def _opaque(path: Path) -> bool:
    """An overlay folder that replaces the global one (its global content hidden)."""
    for name in OPAQUE_XATTRS:
        try:
            if os.getxattr(path, name, follow_symlinks=False) in (b"y", b"1"):
                return True
        except OSError:
            pass
    return False


@dataclass
class Change:
    name: str        # top-level entry of /opt/<harness>
    files: int       # files under it in the project's layer
    kind: str        # "changed" (the project's own copy or a new entry),
                     # "deleted" (hides the global one), "replaced" (a folder
                     # that hides the global one's content)


def changes(layout: Layout) -> list[Change]:
    """The project's own entries of /opt/<harness>: its upper folder, one per
    top-level entry (state like sessions included)."""
    out = []
    if not layout.upper.is_dir():
        return out
    for p in sorted(layout.upper.iterdir()):
        try:
            st = p.lstat()
        except OSError:
            continue
        if stat.S_ISCHR(st.st_mode) and st.st_rdev == 0:
            out.append(Change(p.name, 0, "deleted"))
        elif stat.S_ISDIR(st.st_mode):
            files = sum(len(f) for _, _, f in os.walk(p))
            out.append(Change(p.name, files, "replaced" if _opaque(p) else "changed"))
        else:
            out.append(Change(p.name, 1, "changed"))
    return out


def reset(layout: Layout, names: list) -> None:
    """Undo the project's change of these top-level entries: remove them from
    its upper folder, so the global version (if any) shows again. Deletion
    markers and copied-up folders can be owned by container UIDs: removed in
    podman's user namespace."""
    for name in names:
        if not name or "/" in name or name in (".", ".."):
            raise RuntimeError(f"cannot reset {name!r}: name a top-level entry")
        subprocess.run(["podman", "unshare", "rm", "-rf", "--", str(layout.upper / name)],
                       check=True)
