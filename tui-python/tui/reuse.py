"""Reuse existing repo modules without re-implementing them.

These scripts live in the repo as scripts (not packages). We load them by path
so the TUI imports the *real* parsers / validators / project-id / image
freshness / no-go logic and can never drift from the CLI.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parents[2]

# Repo-relative script paths.
_PROJECT_IMAGE = REPO_ROOT / "helper_scripts" / "project_image.py"
_START_SCRIPT = REPO_ROOT / "agent_sandbox_start.py"
_MERGE_ALLOWLIST = REPO_ROOT / "helper_scripts" / "merge_allowlist.py"


def _load(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    # Register before exec so Python 3.14 dataclasses (which look up
    # sys.modules[cls.__module__]) work for modules loaded by path.
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _ensure_path() -> None:
    # agent_sandbox_start.py inserts helper_scripts/ itself on import; do it
    # here too so project_image imports cleanly even if load order changes.
    helper = str(REPO_ROOT / "helper_scripts")
    import sys
    if helper not in sys.path:
        sys.path.insert(0, helper)


_ensure_path()

project_image: ModuleType = _load(_PROJECT_IMAGE, "asb_project_image")
start_script: ModuleType = _load(_START_SCRIPT, "asb_start_script")
# merge_allowlist is the shared merge module (also imported by the gateway's
# controller.py) — load it by path so the TUI uses the real parsers/validators,
# not a copy. It depends on `validators` + `idna` (in the TUI venv).
merge_allowlist: ModuleType = _load(_MERGE_ALLOWLIST, "asb_merge_allowlist")

# Convenience re-exports.
project_identity = project_image.project_identity
containerfile = project_image.containerfile
expected_image = project_image.expected_image
repository = project_image.repository
image_id_of = project_image._image_id

inside_sandbox_dir = start_script.inside_sandbox_dir
load_paths_env = start_script.load_paths_env


# The harness config folder /opt/<harness>, an overlay per project, and undo
# of a project's changes (helper_scripts/harness_config.py).
harness_config: ModuleType = start_script.harness_config

normalize_domain = merge_allowlist.normalize_domain
parse_port_spec = merge_allowlist.parse_port_spec
parse_ip_port_entry = merge_allowlist.parse_ip_port_entry
format_port_spec = merge_allowlist.format_port_spec
read_entries = merge_allowlist.read_entries
load_domain_set = merge_allowlist.load_domain_set
detect_domain_conflicts = merge_allowlist.detect_conflicts
detect_ip_conflicts = merge_allowlist.detect_conflicts

