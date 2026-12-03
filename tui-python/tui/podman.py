"""Podman access: REST API over the unix socket when it's there, CLI otherwise.

Every podman CLI call costs ~170-280 ms on rootless WSL (process start + state
load), even ``podman version``. The libpod REST API on the user socket answers
the same queries in a few ms, so it's used whenever the socket is reachable;
the CLI is the fallback (identical results — both return the same JSON shapes).

Socket lookup order: ``$AGENT_SANDBOX_PODMAN_SOCK``, ``$CONTAINER_HOST``
(``unix://`` only), ``$XDG_RUNTIME_DIR/podman/podman.sock``. Enable it with
``systemctl --user enable --now podman.socket``.

All functions are blocking — call them from a worker thread, never the UI loop.
"""
from __future__ import annotations

import http.client
import json
import os
import socket
import subprocess
import threading
import time
import urllib.parse
from datetime import datetime, timezone

_API = "/v4.0.0/libpod"
_RECHECK_S = 30.0  # how often to re-probe the socket after it was unreachable

_lock = threading.Lock()
_state = {"ok": None, "checked": 0.0}


# ---- socket transport ----

def socket_path() -> str:
    p = os.environ.get("AGENT_SANDBOX_PODMAN_SOCK")
    if p:
        return p
    ch = os.environ.get("CONTAINER_HOST", "")
    if ch.startswith("unix://"):
        return ch[len("unix://"):]
    run = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return os.path.join(run, "podman", "podman.sock")


class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float) -> None:
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self) -> None:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        s.connect(self._path)
        self.sock = s


def _request(method: str, path: str, timeout: float = 10.0) -> tuple[int, bytes]:
    conn = _UnixHTTPConnection(socket_path(), timeout)
    try:
        conn.request(method, _API + path, headers={"Host": "d"})
        r = conn.getresponse()
        return r.status, r.read()
    finally:
        conn.close()


def api_available() -> bool:
    """True if the API socket answers /_ping (cached; re-probed every 30s
    while down, so starting podman.socket later is picked up)."""
    with _lock:
        now = time.monotonic()
        if _state["ok"] or (_state["ok"] is False and now - _state["checked"] < _RECHECK_S):
            return bool(_state["ok"])
        ok = False
        if os.path.exists(socket_path()):
            try:
                ok = _request("GET", "/_ping", timeout=2.0)[0] == 200
            except OSError:
                ok = False
        _state.update(ok=ok, checked=now)
        return ok


def _api_failed() -> None:
    """Mark the API down after a transport error (falls back to the CLI)."""
    with _lock:
        _state.update(ok=False, checked=time.monotonic())


def backend() -> str:
    return "api" if api_available() else "cli"


def _q(name: str) -> str:
    return urllib.parse.quote(name, safe="")


def _cli(args: list[str], timeout: float = 15.0) -> subprocess.CompletedProcess:
    return subprocess.run(["podman", *args], capture_output=True, text=True, timeout=timeout)


def _cli_json(args: list[str], timeout: float = 15.0):
    try:
        r = _cli(args, timeout)
    except Exception:
        return None
    if r.returncode != 0 or not r.stdout.strip():
        return None
    try:
        return json.loads(r.stdout)
    except ValueError:
        return None


def _api_json(path: str, timeout: float = 10.0):
    """(handled, data): handled=False means "API unusable, use the CLI"."""
    if not api_available():
        return False, None
    try:
        status, body = _request("GET", path, timeout)
    except OSError:
        _api_failed()
        return False, None
    if status == 404:
        return True, None
    if status != 200:
        return False, None
    try:
        return True, json.loads(body)
    except ValueError:
        return False, None


# ---- containers ----

def containers() -> dict[str, str]:
    """{container_name: state} for all containers (state e.g. running/exited)."""
    handled, data = _api_json("/containers/json?all=true")
    if not handled:
        data = _cli_json(["ps", "-a", "--format", "json"])
    out: dict[str, str] = {}
    for c in data or []:
        for n in c.get("Names") or []:
            out[n] = c.get("State") or ""
    return out


def inspect_container(name: str) -> dict | None:
    handled, data = _api_json(f"/containers/{_q(name)}/json")
    if handled:
        return data
    arr = _cli_json(["container", "inspect", name])
    return arr[0] if arr else None


def container_state(name: str) -> str | None:
    """State.Status of one container, or None if it doesn't exist / error."""
    d = inspect_container(name)
    if not d:
        return None
    return (d.get("State") or {}).get("Status") or None


def _api_action(method: str, path: str, ok_codes: tuple[int, ...], timeout: float):
    if not api_available():
        return None
    try:
        status, body = _request(method, path, timeout)
    except OSError:
        _api_failed()
        return None
    if status in ok_codes:
        return True, ""
    try:
        msg = json.loads(body).get("message", "")
    except Exception:
        msg = body.decode(errors="replace")[:200]
    return False, msg or f"HTTP {status}"


def stop(name: str, timeout: int = 10) -> tuple[bool, str]:
    r = _api_action("POST", f"/containers/{_q(name)}/stop?timeout={timeout}",
                    (204, 304), timeout + 30)
    if r is not None:
        return r
    try:
        p = _cli(["stop", "-t", str(timeout), name], timeout=timeout + 30)
    except Exception as e:
        return False, str(e)
    return p.returncode == 0, (p.stderr or p.stdout).strip()


def rm_force(name: str) -> tuple[bool, str]:
    # 404 = already gone: success, matching `podman rm -f` semantics.
    r = _api_action("DELETE", f"/containers/{_q(name)}?force=true", (200, 204, 404), 60)
    if r is not None:
        return r
    try:
        p = _cli(["rm", "-f", name], timeout=60)
    except Exception as e:
        return False, str(e)
    return p.returncode == 0, (p.stderr or p.stdout).strip()


# ---- images ----

def _date(created) -> str:
    """Created (unix seconds int, or RFC3339 string) -> YYYY-MM-DD."""
    if isinstance(created, (int, float)) and created > 0:
        return datetime.fromtimestamp(created, tz=timezone.utc).strftime("%Y-%m-%d")
    return str(created or "")[:10]


def images() -> dict[str, tuple[int, str]]:
    """{ref: (size_bytes, YYYY-MM-DD)} for every local image."""
    handled, data = _api_json("/images/json")
    if not handled:
        data = _cli_json(["images", "--format", "json"])
    out: dict[str, tuple[int, str]] = {}
    for x in data or []:
        for n in x.get("Names") or x.get("RepoTags") or []:
            out[n] = (x.get("Size") or 0, _date(x.get("Created") or x.get("CreatedAt")))
    return out
