"""Mounts controller: derive the container mount table.

The harness config mount comes from agent_sandbox_start.harness_mounts (the
start script's own function), so this table and the real start never differ.
Adds HOME, the project and the gateway mounts.
"""
from __future__ import annotations

from dataclasses import dataclass

from .. import paths, reuse, state


@dataclass
class Mount:
    container: str
    host: str
    mode: str       # ro / rw / -
    type: str       # bind / ovl (overlay) / dev
    persist: bool   # * = kept on the host


def mounts_for(profile: state.Profile) -> list[Mount]:
    harness = profile.harness
    pm = paths.project_mounts_dir() / profile.id
    workspace = f"{reuse.start_script.WORKSPACE_ROOT}/{profile.project_name}"
    out: list[Mount] = [
        Mount("~", str(pm / "home"), "rw", "bind", True),
        Mount(workspace, profile.project_path, "rw", "bind", True),
    ]
    # The config folder: the global harness config with the project's own
    # layer on top (overlay; writes go to the project's layer).
    for host, target, _mode in reuse.start_script.harness_mounts(
            harness, global_dir=paths.agent_sandbox_root() / harness / "config",
            layout=reuse.harness_config.Layout(pm / harness)):
        out.append(Mount(target, str(host), "rw", "ovl", True))

    # Gateway mounts (only when not --bypass-egress).
    if not profile.flags.get("bypass_egress"):
        gw = paths.gateway_dir()
        out.append(Mount("/etc/wireguard/wg0.conf",
                         str(gw / "sandboxes" / "<sandbox-id>" / "wg0.conf"), "ro", "bind", False))
        out.append(Mount("/dev/net/tun", "device", "-", "dev", False))

    return out
