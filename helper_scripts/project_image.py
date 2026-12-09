"""Project image: name, freshness check and build. Shared by
image_build/build_sandbox_image.py (builds it) and agent_sandbox_start.py (only
checks that the up-to-date image exists, never builds).

A project image is built from PROJECT_LAYER_DIR/<project-id>/Containerfile on
the harness image localhost/<harness>:latest. The Containerfile starts with
"ARG HARNESS_IMAGE" / "FROM ${HARNESS_IMAGE}"; build() passes the harness image as
that build argument, so one Containerfile works with every harness. The folder
is the build context, so the Containerfile can COPY files kept next to it. It
is never mounted into a container, so the agent cannot change what is built.

The tag is a fingerprint of the folder's files and the harness image's ID, so
an image with the expected tag is up to date. It goes stale when the folder
changes or the harness image is rebuilt.
"""

import hashlib
import re
import subprocess
from pathlib import Path


def project_identity(project_dir: Path):
    """(name, id) of a project folder: '/home/user/x' -> ('home-user-x', '--home-user-x--')."""
    project_name = re.sub(r"[/\\:]", "-", str(project_dir).lstrip("/"))
    return project_name, f"--{project_name}--"


def containerfile(env: dict, project_id: str) -> Path:
    return Path(env["PROJECT_LAYER_DIR"]) / project_id / "Containerfile"


def _image_id(name: str):
    result = subprocess.run(["podman", "image", "inspect", "--format", "{{.Id}}", name],
                            capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else None


def repository(harness: str, project_id: str) -> str:
    # localhost/<harness>/<project>-<3 hex>. Image names must be lowercase; the
    # 3 hex chars are a hash of the project id (not random), so the name is the
    # same at every build and /a/x and /b/x still get different names.
    name = project_id.strip("-")
    return (f"localhost/{harness}/" + re.sub(r"[^a-z0-9_.-]", "-", name.lower())[-60:]
            + "-" + hashlib.sha256(project_id.encode()).hexdigest()[:3])


def expected_image(env: dict, harness: str, project_id: str) -> str:
    """Name and tag the up-to-date project image has. Needs the harness image."""
    build_dir = containerfile(env, project_id).parent
    base_id = _image_id(f"localhost/{harness}:latest") or ""
    digest = hashlib.sha256(base_id.encode())
    for path in sorted(p for p in build_dir.rglob("*") if p.is_file()):
        digest.update(str(path.relative_to(build_dir)).encode() + b"\0" + path.read_bytes())
    return f"{repository(harness, project_id)}:{digest.hexdigest()[:12]}"


def build(env: dict, harness: str, project_id: str, rebuild: bool = False, log=print) -> str:
    """Build the project image if it is missing or stale (always with rebuild=True,
    then without the build cache). Removes the project's older builds. Raises
    RuntimeError if the Containerfile does not build on the harness image."""
    base = f"localhost/{harness}:latest"
    cfile = containerfile(env, project_id)
    if not cfile.is_file():
        raise RuntimeError(f"this project has no {cfile}")
    image = expected_image(env, harness, project_id)
    previous_id = _image_id(image)
    if rebuild or previous_id is None:
        log(f"{'Rebuilding (no cache)' if rebuild else 'Building'} {image} from {cfile}")
        subprocess.run(["podman", "build", "--pull=never", *(["--no-cache"] if rebuild else []),
                        "--build-arg", f"HARNESS_IMAGE={base}",
                        "-t", image, "-f", str(cfile), str(cfile.parent)], check=True)
        # Remove the project's older builds: other tags, and with rebuild the
        # image that had this tag before. One still used by a container stays.
        repo = repository(harness, project_id)
        old = subprocess.run(["podman", "image", "ls", "--format", "{{.Repository}}:{{.Tag}}",
                              repo], capture_output=True, text=True).stdout.split()
        stale = [name for name in old if name != image]
        if previous_id and previous_id != _image_id(image):
            stale.append(previous_id)
        for name in stale:
            subprocess.run(["podman", "rmi", name], capture_output=True)

    # The project image must sit on top of the harness image: a Containerfile
    # FROM sandbox-base (or anything else) builds fine but has no harness in it.
    def layers(name):
        return subprocess.run(["podman", "image", "inspect", "--format",
                               "{{range .RootFS.Layers}}{{.}} {{end}}", name],
                              capture_output=True, text=True, check=True).stdout.split()
    base_layers = layers(base)
    if layers(image)[:len(base_layers)] != base_layers:
        subprocess.run(["podman", "rmi", image], capture_output=True)
        raise RuntimeError(f"{cfile} is not built on {base} (the --harness image), so the "
                           f"container would have no {harness} in it. Start it with:\n"
                           "  ARG HARNESS_IMAGE\n  FROM ${HARNESS_IMAGE}")
    return image
