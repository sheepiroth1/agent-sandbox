#!/usr/bin/env python3
"""Build the dev sandbox images: sandbox-base, a harness, a project.

Layers, always in this order:
  localhost/sandbox-base       image-build/sandbox-base/Containerfile
  localhost/<harness>            image-build/harness-layer/<harness>/Containerfile (FROM sandbox-base)
  project image (optional)     image-build/project-layer/<project-id>/Containerfile
                               (FROM ${AGENT_IMAGE}, the --harness image)

The gateway and boringtun have their own build.sh in egress/ and boringtun-cli/.
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
SANDBOX_DIR = SCRIPT_DIR.parent
sys.path.insert(0, str(SANDBOX_DIR / "helper-scripts"))
sys.dont_write_bytecode = True  # no __pycache__ in helper-scripts/
import project_image  # noqa: E402  (shared with agent_sandbox_start.py)


def log(msg: str):
    print(f"[build] {msg}", flush=True)


def load_paths_env() -> dict:
    result = subprocess.run(
        ["bash", "-c", 'set -a; source "$1"; env -0', "_", str(SANDBOX_DIR / "paths.env")],
        capture_output=True, check=True,
    )
    env = {}
    for entry in result.stdout.split(b"\0"):
        if b"=" in entry:
            key, value = entry.split(b"=", 1)
            env[key.decode()] = value.decode()
    return env


def folders_with_containerfile(path: Path) -> list:
    """The choices of --harness and --project: folders that hold a Containerfile."""
    if not path.is_dir():
        return []
    return sorted(p.name for p in path.iterdir() if (p / "Containerfile").is_file())


def project_id_of(project: str, projects: list) -> str:
    """A project id as given, or the id of a project folder path (as the start script derives it)."""
    if project in projects or not Path(project).is_dir():
        return project
    return project_image.project_identity(Path(project).resolve())[1]


def image_exists(image: str) -> bool:
    return subprocess.run(["podman", "image", "exists", image]).returncode == 0


def image_id(image: str):
    result = subprocess.run(["podman", "image", "inspect", "--format", "{{.Id}}", image],
                            capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else None


def remove_replaced(old_ids: list):
    """Remove images that a rebuild replaced under the same tag (top layer first,
    so a base is free once the image on it is gone). podman refuses to remove
    one that a container or another image still uses; that one stays."""
    for old in old_ids:
        if old:
            subprocess.run(["podman", "rmi", old], capture_output=True)


def build_sandbox_base(env: dict, rebuild: bool):
    if not (Path(env["IMAGE_BUILD_DIR"]) / "packages" / "boringtun-cli").is_file():
        sys.exit("ERROR: packages/boringtun-cli not found. Build it first: "
                 f"{env['IMAGE_BUILD_DIR']}/boringtun-cli/build.sh")
    log(f"{'Rebuilding (no cache) ' if rebuild else ''}{env['SANDBOX_BASE_IMAGE']}")
    # --pull=newer on rebuild: also fetch a newer debian:bookworm-slim if there is one.
    subprocess.run(["podman", "build", *(["--no-cache", "--pull=newer"] if rebuild else []),
                    "-t", env["SANDBOX_BASE_IMAGE"],
                    "-f", str(Path(env["SANDBOX_BASE_BUILD_DIR"]) / "Containerfile"),
                    env["IMAGE_BUILD_DIR"]], check=True)


def build_harness(env: dict, harness: str, rebuild: bool):
    folder = Path(env["HARNESS_LAYER_DIR"]) / harness
    image = f"localhost/{harness}:latest"
    log(f"{'Rebuilding (no cache) ' if rebuild else ''}{image}")
    # --pull=never keeps FROM localhost/sandbox-base local. Other images the
    # Containerfile copies from (e.g. node for pi) are fetched as needed.
    extra = []
    if harness == "pi":
        # Pi's host preferences go into the image's settings.json. The
        # Containerfile reads them with COPY --from=host-settings. The harness
        # runtime config dir is <AGENT_SANDBOX_ROOT>/<harness>/ (selected by
        # --harness, not in paths.env); its agent/ holds settings.json.
        pi_agent_dir = Path(env["AGENT_SANDBOX_ROOT"]) / harness / "agent"
        settings = pi_agent_dir / "settings.json"
        if not settings.is_file():
            sys.exit(f"ERROR: {settings} not found. Create it (an empty {{}} is enough).")
        if "packages" in json.loads(settings.read_text()):
            log(f"NOTE: {settings} has \"packages\", which is ignored. Specify packages to "
                "install in the Containerfile (RUN pi install ...) instead.")
        extra = ["--build-context", f"host-settings={pi_agent_dir}"]
    subprocess.run(["podman", "build", "--pull=never", *(["--no-cache"] if rebuild else []),
                    *extra, "-t", image, "-f", str(folder / "Containerfile"), str(folder)],
                   check=True)


def build_project(env: dict, harness: str, project_id: str, rebuild: bool):
    # project_image.py gives the name and tag; agent_sandbox_start.py looks for
    # the same one, so it finds this image.
    try:
        image = project_image.build(env, harness, project_id, rebuild=rebuild, log=log)
    except RuntimeError as exc:
        sys.exit(f"ERROR: {exc}")
    log(f"Project image: {image}")


def main() -> int:
    env = load_paths_env()
    harnesses = folders_with_containerfile(Path(env["HARNESS_LAYER_DIR"]))
    projects = folders_with_containerfile(Path(env["PROJECT_LAYER_DIR"]))

    # The eligible projects, one per line (RawDescriptionHelpFormatter keeps the
    # epilog's line breaks; the option help texts are still wrapped as usual).
    parser = argparse.ArgumentParser(
        description="Build the dev sandbox images",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=("accepted args for --project:\n"
                + ("\n".join(f"  {p}" for p in projects) or "  (none)")))
    # Layers: sandbox-base -> harness (--harness) -> project (--project). The layers
    # below the highest one named are built too, from the bottom up. There is
    # only one sandbox-base, so --harness implies it; there are several harnesses,
    # so --project needs --harness to say which one.
    parser.add_argument("--sandbox-base", action="store_true",
                        help=f"build {env['SANDBOX_BASE_IMAGE']} only")
    parser.add_argument("--harness", choices=harnesses,
                        help="build image for the specified harness")
    parser.add_argument("--project", metavar="PROJECT",
                        help="with --harness: build sandbox-base and the harness, then the "
                             "project's image from project-layer/PROJECT on it. PROJECT is "
                             "a project id (listed below) or a project folder path")
    parser.add_argument("--rebuild", action="store_true",
                        help="build every image involved without the build cache, so "
                             "apt-get and the like fetch current versions")
    # "--project --home-..." : the id starts with "--", so allow it as a value.
    argv = sys.argv[1:]
    for i, arg in enumerate(argv[:-1]):
        if arg == "--project":
            argv[i:i + 2] = [f"--project={argv[i + 1]}"]
            break
    args = parser.parse_args(argv)

    if not (args.sandbox_base or args.harness or args.project):
        parser.print_help()
        return 1

    project_id = None
    if args.project:
        project_id = project_id_of(args.project, projects)
        if project_id not in projects:
            parser.error(f"no {env['PROJECT_LAYER_DIR']}/{project_id}/Containerfile. "
                         "Projects with a Containerfile:\n"
                         + ("\n".join(f"  {p}" for p in projects) or "  (none)"))
        if args.harness is None:
            # One example command per harness, with the project as the user gave it.
            examples = "\n".join(f"  {Path(sys.argv[0]).name} --harness {a} --project "
                                 f"{args.project}{' --rebuild' if args.rebuild else ''}"
                                 for a in harnesses)
            parser.error("--project needs --harness: a project image is built on a "
                         "harness. Pick one:\n" + (examples or "  (no harness in "
                         f"{env['HARNESS_LAYER_DIR']})"))

    # Bottom up. Unchanged layers come from podman's build cache, so this is
    # quick when only the top layer changed. --rebuild skips the cache for
    # every image built here.
    old = [image_id(f"localhost/{args.harness}:latest") if args.harness else None,
           image_id(env["SANDBOX_BASE_IMAGE"])]
    build_sandbox_base(env, args.rebuild)
    if args.harness:
        build_harness(env, args.harness, args.rebuild)
    if project_id:
        build_project(env, args.harness, project_id, args.rebuild)
    new = {image_id(env["SANDBOX_BASE_IMAGE"]),
           image_id(f"localhost/{args.harness}:latest") if args.harness else None}
    remove_replaced([i for i in old if i not in new])
    log("Done.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as exc:
        sys.exit(f"ERROR: command failed ({exc.returncode}): {' '.join(map(str, exc.cmd))}")
