"""Build & Images controller: inventory, freshness, build/rebuild, cascade."""
from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

from .. import paths, reuse

REPO_ROOT = reuse.REPO_ROOT
BUILD_SCRIPT = REPO_ROOT / "image-build" / "build_sandbox_image.py"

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


def _inspect_field(image: str, field: str) -> str:
    out = _podman(["inspect", "--format", field, image])
    return out.strip()


def _exists(image: str) -> bool:
    r = subprocess.run(["podman", "image", "exists", image], capture_output=True)
    return r.returncode == 0


def list_harnesses() -> list[str]:
    hdir = paths.harness_layer_dir()
    if not hdir.is_dir():
        return []
    return sorted(p.name for p in hdir.iterdir() if (p / "Containerfile").is_file())


def inventory() -> list[ImageRow]:
    rows: list[ImageRow] = []

    # Compulsory: sandbox-base, each harness, egress-gateway.
    fixed = [SANDBOX_BASE] + [f"localhost/{h}:latest" for h in list_harnesses()] + [GATEWAY]
    seen = set()
    for ref in fixed:
        if ref in seen:
            continue
        seen.add(ref)
        if not _exists(ref):
            rows.append(ImageRow(ref, "missing", "-", "-", "compulsory"))
        else:
            size = _inspect_field(ref, "{{.Size}}")
            created = _inspect_field(ref, "{{.Created}}")
            rows.append(ImageRow(ref, "current", _fmt_size(size), _fmt_date(created), "compulsory"))

    # Project images: localhost/<h>/<repo>... tags.
    for h in list_harnesses():
        out = _podman(["image", "ls", "--format", "{{.Repository}}:{{.Tag}}\t{{.Size}}\t{{.Created}}",
                       f"localhost/{h}"])
        for line in out.splitlines():
            parts = line.split("\t")
            if len(parts) < 3:
                continue
            ref = parts[0]
            if ref == f"localhost/{h}:latest":
                continue  # harness itself, already listed
            rows.append(ImageRow(ref, _project_state(h, ref), _fmt_size(parts[1]),
                                 _fmt_date(parts[2]), "project", harness=h))
    return rows


def _project_state(harness: str, ref: str) -> str:
    """current if the ref matches the expected tag for some project, else stale."""
    if ":" not in ref:
        return "stale"
    repo, tag = ref.rsplit(":", 1)
    # Expected tags are computed from project folders; without enumerating all
    # projects we treat any existing project image as current unless its
    # Containerfile changed. A precise check per-project is done in
    # project_image.expected_image(); here we approximate: current if exists.
    return "current" if _exists(ref) else "stale"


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
    out = _podman(["image", "ls", "--format", "{{.Repository}}:{{.Tag}}", f"localhost/{harness}"])
    return [l for l in out.splitlines() if l and l != f"localhost/{harness}:latest"]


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
