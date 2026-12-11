"""Maintenance actions (gateway control, crashed-sandbox cleanup, image prune).

These used to be typed into a `:command` line; they are now plain keys:
  g (anywhere)            gateway popup: start / stop / restart
  c (gateway popup)       clean up crashed sandboxes (gc_sandboxes.py)
  p (Build & Images)      prune dangling images

Builds live in the Build & Images tab.
"""
from __future__ import annotations

import os
import re
import shlex
import subprocess
from dataclasses import dataclass, field

from .. import reuse

REPO_ROOT = reuse.REPO_ROOT
START_GATEWAY = REPO_ROOT / "egress" / "gateway" / "start_gateway.py"
STOP_GATEWAY = REPO_ROOT / "egress" / "gateway" / "stop_gateway.sh"
GC_SANDBOXES = REPO_ROOT / "egress" / "gc_sandboxes.py"
# Repo settings sourced by start_gateway.py (not the TUI's own settings.json).
SETTINGS_CONF = REPO_ROOT / "settings.conf"

# DNS filter variants the gateway accepts (start_gateway.py checks the same).
DNS_FILTERS = ("builtin", "dnsmasq")     # the first is the default
_DNS_FILTER_LINE = re.compile(r"""^\s*(?:export\s+)?DNS_FILTER=["']?([^"'\s#]*)["']?""")


@dataclass
class AdminCmd:
    argv: list[str]
    description: str = ""
    confirm: bool = False
    env: dict[str, str] = field(default_factory=dict)  # added to the environment


def gateway_start() -> AdminCmd:
    return AdminCmd(["python3", str(START_GATEWAY)], "gateway start")


def gateway_stop() -> AdminCmd:
    return AdminCmd(["sh", str(STOP_GATEWAY)], "gateway stop", confirm=True)


def gateway_restart(dns_filter: str | None = None) -> AdminCmd:
    """Stop + start the gateway. With ``dns_filter``, the new gateway uses it
    even if DNS_FILTER is set in the TUI's own environment (that would
    otherwise win over settings.conf). The caller has already confirmed."""
    argv = ["sh", "-c", f"{shlex.quote(str(STOP_GATEWAY))} && python3 {shlex.quote(str(START_GATEWAY))}"]
    if dns_filter is None:
        return AdminCmd(argv, "gateway restart", confirm=True)
    return AdminCmd(argv, f"gateway restart (DNS filter: {dns_filter})",
                    env={"DNS_FILTER": dns_filter})


# ---- DNS_FILTER in settings.conf ----
def dns_filter_setting() -> str:
    """DNS_FILTER from settings.conf (the last uncommented line wins, as when
    the shell sources it); the default (builtin) when it is not set."""
    value = ""
    try:
        for ln in SETTINGS_CONF.read_text().splitlines():
            m = _DNS_FILTER_LINE.match(ln)
            if m:
                value = m.group(1)
    except OSError:
        pass
    return value if value in DNS_FILTERS else DNS_FILTERS[0]


def set_dns_filter(value: str) -> None:
    """Write DNS_FILTER="<value>" to settings.conf: replace the existing line
    (the comments around it stay) or append one. Atomic."""
    if value not in DNS_FILTERS:
        raise ValueError(f"DNS filter must be one of {', '.join(DNS_FILTERS)}")
    try:
        lines = SETTINGS_CONF.read_text().splitlines()
    except FileNotFoundError:
        lines = []
    new = f'DNS_FILTER="{value}"'
    hits = [i for i, ln in enumerate(lines) if _DNS_FILTER_LINE.match(ln)]
    if hits:
        for i in hits:
            lines[i] = new
    else:
        lines += ["", "# DNS filter for the sandboxes: dnsmasq or builtin.", new]
    tmp = SETTINGS_CONF.with_name(f".{SETTINGS_CONF.name}.tmp")
    tmp.write_text("\n".join(lines) + "\n")
    os.replace(tmp, SETTINGS_CONF)


def gc_sandboxes() -> AdminCmd:
    return AdminCmd(["python3", str(GC_SANDBOXES)], "clean up crashed sandboxes", confirm=True)


def image_prune() -> AdminCmd:
    return AdminCmd(["podman", "image", "prune", "-f"], "prune dangling images", confirm=True)


def run(cmd: AdminCmd) -> tuple[bool, str]:
    """Run a command (blocking — call from a worker), return (ok, output)."""
    try:
        env = {**os.environ, **cmd.env} if cmd.env else None
        r = subprocess.run(cmd.argv, capture_output=True, text=True, timeout=180, env=env)
        out = (r.stdout + r.stderr).strip()
        return r.returncode == 0, out
    except Exception as e:
        return False, str(e)
