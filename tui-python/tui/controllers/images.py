"""Build & Images controller: inventory, freshness, build/rebuild, cascade."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .. import paths, podman, reuse

REPO_ROOT = reuse.REPO_ROOT
BUILD_SCRIPT = REPO_ROOT / "image_build" / "build_sandbox_image.py"
GATEWAY_BUILD_SCRIPT = REPO_ROOT / "image_build" / "egress" / "build.sh"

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


def list_harnesses() -> list[str]:
    hdir = paths.harness_layer_dir()
    if not hdir.is_dir():
        return []
    return sorted(p.name for p in hdir.iterdir() if (p / "Containerfile").is_file())


def _all_images() -> dict[str, tuple[int, str]]:
    """{ref: (size_bytes, YYYY-MM-DD)} for every local image — one query
    (API when available, else one `podman images --format json`)."""
    return podman.images()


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


def tree_order(rows: list[ImageRow]) -> list[tuple[ImageRow, int]]:
    """Order rows as the image-layering tree, with each row's depth:

        sandbox-base:latest              0
          <harness>:latest               1   (FROM sandbox-base)
            <harness>/<project>:<tag>    2   (FROM ${HARNESS_IMAGE} = harness)
        egress-gateway:latest            0   (independent: FROM debian)

    Anything that doesn't fit the layering is listed afterwards at depth 0."""
    by_name = {r.name: r for r in rows}
    out: list[tuple[ImageRow, int]] = []
    seen: set[str] = set()

    def add(r: ImageRow, depth: int) -> None:
        out.append((r, depth))
        seen.add(r.name)

    harness_refs = [n for n in by_name
                    if n.startswith("localhost/") and n.endswith(":latest")
                    and n not in (SANDBOX_BASE, GATEWAY)]
    if SANDBOX_BASE in by_name:
        add(by_name[SANDBOX_BASE], 0)
    for href in sorted(harness_refs):
        add(by_name[href], 1 if SANDBOX_BASE in by_name else 0)
        h = href[len("localhost/"):-len(":latest")]
        for r in sorted((r for r in rows if r.harness == h and r.name != href),
                        key=lambda r: r.name):
            add(r, 2 if SANDBOX_BASE in by_name else 1)
    if GATEWAY in by_name:
        add(by_name[GATEWAY], 0)
    for r in rows:
        if r.name not in seen:
            add(r, 0)
    return out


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


def project_id_for(harness: str, repo: str) -> str | None:
    """Project id (folder name under PROJECT_LAYER_DIR) whose image repository
    for `harness` is `repo`, or None if no project folder produces it."""
    try:
        layer_dir = Path(paths.env()["PROJECT_LAYER_DIR"])
    except Exception:
        return None
    if not layer_dir.is_dir():
        return None
    for d in sorted(layer_dir.iterdir()):
        if (d / "Containerfile").is_file() and reuse.repository(harness, d.name) == repo:
            return d.name
    return None


def build_argv(image_ref: str, rebuild: bool) -> list[str] | None:
    argv = ["python3", str(BUILD_SCRIPT)]
    if image_ref == SANDBOX_BASE:
        argv.append("--sandbox-base")
    elif image_ref == GATEWAY:
        # Its own script (no rebuild flag: podman's layer cache keeps the
        # unchanged steps). A running gateway uses the new image after a restart.
        return ["bash", str(GATEWAY_BUILD_SCRIPT)]
    else:
        hlist = list_harnesses()
        for h in hlist:
            if image_ref == f"localhost/{h}:latest":
                argv += ["--harness", h]
                break
        else:
            # project image: --harness <h> --project <project id>. The image
            # repo (localhost/<h>/<name>-<hash>) is derived from the project id
            # by project_image.repository(); invert it by matching every
            # project folder under PROJECT_LAYER_DIR. (Passing the repo name
            # itself was rejected by the build script.)
            for h in hlist:
                if image_ref.startswith(f"localhost/{h}/"):
                    pid = project_id_for(h, image_ref.rsplit(":", 1)[0])
                    if pid is None:
                        return None
                    # `--project=<id>`: project ids start with "--", which
                    # argparse would otherwise read as another flag.
                    argv += ["--harness", h, f"--project={pid}"]
                    break
            else:
                return None
    if rebuild:
        argv.append("--rebuild")
    return argv
