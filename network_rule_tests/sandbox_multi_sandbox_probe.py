#!/usr/bin/env python3
"""Probe for the multi-sandbox check in run_network_tests.py (run_multi_sandbox).

Runs inside one of several sandboxes that run at the same time, each started from
its own project folder with its own allowlist. Arguments:
  own_port other_port own_name other_name peer_addr...
own_port is in this sandbox's allowlist, other_port only in the other sandbox's.
own_name/other_name name the marker file the runner put in each project's HOME
(HOME_MARKER + name) before the sandboxes started.
peer_addr are the other sandbox's addresses (tunnel and sandbox network).
"""
import os
import socket
import sys
from pathlib import Path

from nrt_common import HOST4, _record, finish, tcp

HOME_MARKER = "nrt-home-marker-"
# Pseudo filesystems; walking them is slow and they hold no host files.
SKIP_WALK = {"/proc", "/sys", "/dev"}

own_port, other_port = int(sys.argv[1]), int(sys.argv[2])
own_name, other_name = sys.argv[3], sys.argv[4]
peers = sys.argv[5:]

tcp(f"tcp {own_port} (in this sandbox's allowlist)", HOST4, own_port, True)
tcp(f"tcp {other_port} (only in the other sandbox's allowlist)", HOST4, other_port, False)

for peer in peers:
    try:
        with socket.create_connection((peer, 22), 3):
            reached = True
    except Exception as exc:
        reached, detail = False, type(exc).__name__
    else:
        detail = "connected"
    _record(f"reach the other sandbox at {peer}", False, reached, detail)

# Sessions are /opt/pi/sessions (the pi config folder, PI_CODING_AGENT_DIR):
# an overlay with this project's own layer on top
# (<project_mounts>/<project-id>/<harness>/config/), so the folder exists once
# pi has written a session. Pi keeps a --<cwd>-- subfolder per working folder,
# so only this project's working folder can appear there; other projects'
# state folders never do.
home = Path(os.environ.get("HOME", ""))
config_dir = Path(os.environ.get("PI_CODING_AGENT_DIR", "/opt/pi"))
sessions_dir = config_dir / "sessions"
sessions = sorted(p.name for p in sessions_dir.iterdir()) if sessions_dir.is_dir() else []
own_cwd = "--" + str(Path.cwd()).lstrip("/").replace("/", "-") + "--"
_record(f"{sessions_dir} holds only this project's sessions (or none yet)", True,
        all(s == own_cwd for s in sessions),
        ", ".join(sessions) or "empty")
_record("no other project's state folder is mounted", False,
        any(p.name.startswith("--") and p.name.endswith("--") and p.name != own_cwd
            for d in (home, home / ".pi", config_dir) if d.is_dir() for p in d.iterdir()),
        "")

# HOME is per project: this sandbox sees its own marker, and the other sandbox's
# marker is nowhere in the container's filesystem.
# HOME is the host user's $HOME path, passed by the runner as HOST_HOME.
_record("HOME is the host's HOME path", True, str(home) == os.environ.get("HOST_HOME"), str(home))
_record("own HOME marker is readable", True,
        (home / (HOME_MARKER + own_name)).is_file(), str(home / (HOME_MARKER + own_name)))
home_entries = sorted(p.name for p in home.iterdir()) if home.is_dir() else []
_record("HOME holds no other project's folder", False,
        other_name in home_entries or any(n.startswith("--") and n.endswith("--") for n in home_entries),
        ", ".join(home_entries))

found = []
for top, dirs, files in os.walk("/", onerror=lambda e: None):
    if top == "/":
        dirs[:] = [d for d in dirs if "/" + d not in SKIP_WALK]
    if HOME_MARKER + other_name in files:
        found.append(os.path.join(top, HOME_MARKER + other_name))
_record("other sandbox's HOME files are not readable anywhere", False, bool(found),
        ", ".join(found) or "not found")
finish()
