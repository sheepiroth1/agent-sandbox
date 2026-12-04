"""Paths/env loaded from paths.env via the reused loader."""
from __future__ import annotations

from pathlib import Path

from . import reuse

REPO_ROOT = reuse.REPO_ROOT


def load_env() -> dict[str, str]:
    """Load paths.env into a dict (reuses agent_sandbox_start.load_paths_env)."""
    return reuse.load_paths_env()


# Lazily-resolved common paths. Callers should use the functions, since the env
# is cheap to load but not available at import time in all contexts.
def env() -> dict[str, str]:
    return load_env()


def agent_sandbox_root() -> Path:
    return Path(env()["AGENT_SANDBOX_ROOT"])


def project_mounts_dir() -> Path:
    return Path(env()["PROJECT_MOUNTS_DIR"])


def harness_layer_dir() -> Path:
    return Path(env()["HARNESS_LAYER_DIR"])


def singbox_dir() -> Path:
    return Path(env()["SINGBOX_DIR"])


def network_rules_dir() -> Path:
    return Path(env()["NETWORK_RULES_DIR"])


def gateway_dir() -> Path:
    return Path(env()["GATEWAY_DIR"])


def image_build_dir() -> Path:
    return Path(env()["IMAGE_BUILD_DIR"])


def shown(p) -> str:
    """A path as messages show it: absolute, with the home folder as ``~``,
    so it can be copy-pasted and used from any working directory
    (``~/agent-sandbox/network_rules/...``, never ``network_rules/...``)."""
    s = str(Path(p).expanduser().absolute())
    home = str(Path.home())
    return "~" + s[len(home):] if s == home or s.startswith(home + "/") else s
