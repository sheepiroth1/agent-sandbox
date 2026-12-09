"""Config changes of a sandbox: what its project changed in the harness config.

The harness's config folder in the sandbox, /opt/<harness>, is an overlay: the
global harness config <harness>/config/ underneath, the project's own layer on
top (project_mounts/<id>/<harness>/config/, kept). Every entry the project
wrote there (its own copy of a global file, a new file, a deleted one, and the
harness's state such as sessions) is listed here, one row per top-level entry,
and can be undone (helper_scripts/harness_config.py).
"""
from __future__ import annotations

from .. import paths, reuse

hc = reuse.harness_config


def layout(project_id: str, harness: str):
    return hc.Layout(paths.project_mounts_dir() / project_id / harness)


def entries(project_id: str, harness: str) -> list:
    return hc.changes(layout(project_id, harness))


def undo(project_id: str, harness: str, name: str) -> None:
    """Remove the project's own copy of this entry: the global version (if
    any) applies again at the next start."""
    hc.reset(layout(project_id, harness), [name])
