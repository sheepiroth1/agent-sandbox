"""Build & Images controller: inventory, freshness, build/rebuild, cascade."""
from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

from .. import paths, reuse

REPO_ROOT = reuse.REPO_ROOT
BUILD_SCRIPT = REPO_ROOT / "image_build" / "build_sandbox_image.py"

SANDBOX_BASE = "localhost/sandbox-base:latest"
GATEWAY = "localhost/egress-gateway:latest"

COMPULSORY_FIXED = [SANDBOX_BASE, GATEWAY]  # + harness images added dynamically


@dataclass
class ImageRow:
    name: str          # full image ref
    state: str         # current / stale / missing
    size: str
    built: str
    section: str       # "compulsory" | "project"
    harness: str = ""  # for project/harness images


def _podman(args: list[str], timeout: int = 10) -> str:
    try:
        r = subprocess.run(["podman", *args], capture_output=True, text=True, timeout=timeout)
        return r.stdout if r.returncode == 0 else ""
    except Exception:
        return ""


def _exists(image: str) -> bool:
    r = subprocess.run(["podman", "image", "exists", image], capture_output=True)
    return r.returncode == 0


def list_harnesses() -> list[str]:
    hdir = paths.harness_layer_dir()
    if not hdir.is_dir():
        return []
    return sorted(p.name for p in hdir.iterdir() if (p / "Containerfile").is_file())


def _all_images() -> dict[str, tuple[int, str]]:
    """{ref: (size_bytes, created_at)} for every local image — ONE podman call
    (the old per-image exists+inspect loop took ~2s and blocked the UI)."""
    import json
    out = _podman(["images", "--format", "json"], timeout=15)
    try:
        data = json.loads(out) if out.strip() else []
    except ValueError:
        return {}
    imgs: dict[str, tuple[int, str]] = {}
    for x in data:
        for name in x.get("Names") or []:
            imgs[name] = (x.get("Size") or 0, x.get("CreatedAt") or "")
    return imgs


def inventory() -> list[ImageRow]:
    rows: list[ImageRow] = []
    imgs = _all_images()
    harnesses = list_harnesses()

    # Compulsory: sandbox-base, each harness, egress-gateway.
    fixed = [SANDBOX_BASE] + [f"localhost/{h}:latest" for h in harnesses] + [GATEWAY]
    seen = set()
    for ref in fixed:
        if ref in seen:
            continue
        seen.add(ref)
        if ref not in imgs:
            rows.append(ImageRow(ref, "missing", "-", "-", "compulsory"))
        else:
            size, created = imgs[ref]
            rows.append(ImageRow(ref, "current", _fmt_size(str(size)), _fmt_date(created),
                                 "compulsory"))

    # Project images: localhost/<h>/<repo>:<tag>. Existing => current (a
    # precise per-project freshness check lives in project_image).
    for h in harnesses:
        prefix = f"localhost/{h}/"
        for ref in sorted(r for r in imgs if r.startswith(prefix)):
            size, created = imgs[ref]
            rows.append(ImageRow(ref, "current", _fmt_size(str(size)), _fmt_date(created),
                                 "project", harness=h))
    return rows



def _fmt_size(s: str) -> str:
    try:
        n = int(s)
        if n >= 1_000_000_000:
            return f"{n/1_000_000_000:.2f} GB"
        if n >= 1_000_000:
            return f"{n/1_000_000:.0f} MB"
        return f"{n//1000} KB"
    except Exception:
        return s or "-"


def _fmt_date(s: str) -> str:
    # Podman Created is an RFC3339 timestamp; shorten to date.
    return s[:10] if s else "-"


def cascade_affected(image_ref: str) -> list[str]:
    """Child images invalidated by rebuilding/deleting this one."""
    hlist = list_harnesses()
    if image_ref == SANDBOX_BASE:
        out = [f"localhost/{h}:latest" for h in hlist]
        for h in hlist:
            out += _project_refs(h)
        return out
    for h in hlist:
        if image_ref == f"localhost/{h}:latest":
            return _project_refs(h)
    return []


def _project_refs(harness: str) -> list[str]:
    prefix = f"localhost/{harness}/"
    return sorted(r for r in _all_images() if r.startswith(prefix))


def build_argv(image_ref: str, rebuild: bool) -> list[str] | None:
    argv = ["python3", str(BUILD_SCRIPT)]
    if image_ref == SANDBOX_BASE:
        argv.append("--sandbox-base")
    elif image_ref == GATEWAY:
        return None  # gateway built via egress/build.sh, not build_sandbox_image.py
    else:
        hlist = list_harnesses()
        for h in hlist:
            if image_ref == f"localhost/{h}:latest":
                argv += ["--harness", h]
                break
        else:
            # project image: --harness <h> --project <id>
            for h in hlist:
                if image_ref.startswith(f"localhost/{h}/"):
                    argv += ["--harness", h]
                    # derive project id from the repository name
                    repo = image_ref.rsplit(":", 1)[0]
                    argv += ["--project", repo]
                    break
            else:
                return None
    if rebuild:
        argv.append("--rebuild")
    return argv
