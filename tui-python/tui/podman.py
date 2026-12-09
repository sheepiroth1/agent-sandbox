"""Podman access: REST API over a unix socket, CLI as the fallback.

Every podman CLI call costs ~170-280 ms on rootless WSL (process start +
user-namespace entry + config/DB load), even ``podman version``. A long-running
``podman system service`` has done that setup once and answers the same
queries over HTTP-on-a-unix-socket in ~1 ms. Both paths return the same JSON.

Socket selection (first that answers /_ping wins):
  1. ``$AGENT_SANDBOX_PODMAN_SOCK`` or ``$CONTAINER_HOST`` (unix://) — explicit;
     never spawns anything.
  2. The user's standard socket ``$XDG_RUNTIME_DIR/podman/podman.sock`` (only if
     podman.socket is already running — we never enable it).
  3. A **private** service the TUI starts itself:
     ``podman system service --time=20 unix://$XDG_RUNTIME_DIR/agent-sandbox/podman-<pid>.sock``
     — no systemd, no persistent change; the dir is 0700 on the per-user tmpfs.
     One service per TUI process (so one TUI exiting never pulls the socket
     from under another). The TUI stops it on exit; if the TUI dies, it exits
     after 20 s idle and its socket file is swept by the next TUI start. If it
     has exited while the TUI is open, the next call falls back to the CLI and
     a new service is started.

All functions are blocking — call them from a worker thread, never the UI loop.
"""
from __future__ import annotations

import atexit
import fcntl
import http.client
import json
import os
import re
import socket
import subprocess
import threading
import time
import urllib.parse
from datetime import datetime, timezone

_API = "/v4.0.0/libpod"
_IDLE_S = 20           # private service exits after this long without requests
_RECHECK_S = 30.0      # re-probe interval while no socket is usable
_STARTING_RECHECK_S = 0.2  # ...while our private service is starting up
_READY_TIMEOUT_S = 8.0

_lock = threading.Lock()
_state = {"ok": None, "checked": 0.0, "path": ""}
_proc: subprocess.Popen | None = None  # the private service we own


# ---- socket paths ----

def _explicit_socket() -> str:
    p = os.environ.get("AGENT_SANDBOX_PODMAN_SOCK")
    if p:
        return p
    ch = os.environ.get("CONTAINER_HOST", "")
    return ch[len("unix://"):] if ch.startswith("unix://") else ""


def _runtime_dir() -> str:
    run = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return run if os.path.isdir(run) else f"/tmp/agent-sandbox-{os.getuid()}"


def private_socket() -> str:
    return os.path.join(_runtime_dir(), "agent-sandbox", f"podman-{os.getpid()}.sock")


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _sweep_stale(d: str) -> None:
    """Remove socket files left by TUI processes that no longer exist."""
    try:
        names = os.listdir(d)
    except OSError:
        return
    for n in names:
        m = re.fullmatch(r"podman-(\d+)\.sock", n)
        stale = bool(m) and int(m.group(1)) != os.getpid() and not _pid_alive(int(m.group(1)))
        legacy = n == "podman.sock" and not _ping(os.path.join(d, n))  # pre-per-pid name
        if stale or legacy:
            try:
                os.unlink(os.path.join(d, n))
            except OSError:
                pass


def _candidates() -> list[str]:
    exp = _explicit_socket()
    if exp:
        return [exp]
    return [os.path.join(_runtime_dir(), "podman", "podman.sock"), private_socket()]


def socket_path() -> str:
    """The socket in use (or the first candidate if none is up yet)."""
    return _state["path"] or _candidates()[0]


# ---- transport ----

class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float) -> None:
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self) -> None:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        s.connect(self._path)
        self.sock = s


def _request(method: str, path: str, timeout: float = 10.0,
             sock: str | None = None) -> tuple[int, bytes]:
    conn = _UnixHTTPConnection(sock or _state["path"], timeout)
    try:
        conn.request(method, _API + path, headers={"Host": "d"})
        r = conn.getresponse()
        return r.status, r.read()
    finally:
        conn.close()


def _ping(path: str) -> bool:
    if not os.path.exists(path):
        return False
    try:
        return _request("GET", "/_ping", timeout=2.0, sock=path)[0] == 200
    except OSError:
        return False


# ---- private service lifecycle ----

_spawner: threading.Thread | None = None


def _starting() -> bool:
    return _spawner is not None and _spawner.is_alive()


def _spawn_and_wait() -> None:
    """Start our own `podman system service` and wait until it answers.

    The socket is per process; the flock only serialises the stale sweep."""
    global _proc
    path = private_socket()
    d = os.path.dirname(path)
    os.makedirs(d, mode=0o700, exist_ok=True)
    os.chmod(d, 0o700)
    with open(os.path.join(d, "spawn.lock"), "w") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        _sweep_stale(d)
        if _ping(path):
            return  # ours, already up
        try:
            os.unlink(path)  # stale socket file from a service that exited
        except FileNotFoundError:
            pass
        try:
            proc = subprocess.Popen(
                ["podman", "system", "service", f"--time={_IDLE_S}", f"unix://{path}"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, start_new_session=True,
            )
        except OSError:
            return
        _proc = proc
        deadline = time.monotonic() + _READY_TIMEOUT_S
        while time.monotonic() < deadline and proc.poll() is None:
            if _ping(path):
                return
            time.sleep(0.05)


def _spawn_private() -> None:
    """Kick off _spawn_and_wait in the background (caller holds _lock)."""
    global _spawner
    if _starting():
        return
    _spawner = threading.Thread(target=_spawn_and_wait, name="podman-service",
                                daemon=True)
    _spawner.start()


def api_available() -> bool:
    """True if some socket answers /_ping. When none does (and no explicit
    socket is configured), start the private service in the background and
    return False — that call uses the CLI; later calls switch to the API."""
    with _lock:
        now = time.monotonic()
        if _state["ok"]:
            return True
        recheck = _STARTING_RECHECK_S if _starting() else _RECHECK_S
        if _state["ok"] is False and now - _state["checked"] < recheck:
            return False
        for path in _candidates():
            if _ping(path):
                _state.update(ok=True, checked=now, path=path)
                return True
        if not _explicit_socket():
            _spawn_private()
        _state.update(ok=False, checked=now)
        return False


def warm_up() -> str:
    """Blocking: make sure an API socket is up (starting the private service
    if needed) and wait until it answers. Returns the backend in use. Run it
    once at startup from a worker thread."""
    deadline = time.monotonic() + _READY_TIMEOUT_S
    while True:
        if api_available():
            return "api"
        if _explicit_socket() or time.monotonic() > deadline:
            return "cli"
        if not _starting():
            # The spawner finished: one last probe (it may have just come up,
            # or failed — then it's the CLI).
            with _lock:
                _state["checked"] = 0.0
            return "api" if api_available() and not _starting() else "cli"
        time.sleep(0.05)


def _api_failed() -> None:
    """Transport error: the service went away (e.g. idle exit). Fall back to
    the CLI and re-probe (and respawn) on the next call."""
    with _lock:
        _state.update(ok=False, checked=0.0)


_event_conns: set = set()   # open events streams (watch_events)


def _close_event_streams() -> None:
    """End the open events streams. `podman system service` does not exit on
    SIGTERM while a client connection is open (measured: still running 15 s
    later), and shutting the socket down also wakes the thread reading it."""
    with _lock:
        conns = list(_event_conns)
    for conn in conns:
        try:
            if conn.sock is not None:
                conn.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


def shutdown() -> None:
    """Stop the private service if this process started it."""
    global _proc
    _close_event_streams()
    proc, _proc = _proc, None
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=3)
    except (subprocess.TimeoutExpired, KeyboardInterrupt):
        # Still busy, or ctrl+c again while waiting: stop it now, quietly.
        proc.kill()
    try:
        os.unlink(private_socket())
    except OSError:
        pass


atexit.register(shutdown)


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


# ---- live events (push, not polling) ----

# Container lifecycle actions that can change a sandbox's / the gateway's status.
_LIFECYCLE = {"create", "init", "start", "restart", "stop", "died", "kill",
              "pause", "unpause", "remove", "cleanup"}


def watch_events(on_event, stop: threading.Event) -> None:
    """Blocking loop for a daemon thread: stream container events from the
    API and call ``on_event(name, action)`` for lifecycle events.

    After every (re)connect it calls ``on_event("", "connected")`` so the caller
    can resync anything missed while disconnected. While no API socket is up
    it waits and re-checks (which also (re)starts the private service). The
    open stream also keeps the private service from idling out while the TUI
    runs. Each event arrives ~0.25 s after the change; idle cost is zero."""
    flt = urllib.parse.quote(json.dumps({"type": ["container"]}))
    while not stop.is_set():
        if not api_available():
            stop.wait(2.0)
            continue
        conn = _UnixHTTPConnection(_state["path"], timeout=None)
        with _lock:
            _event_conns.add(conn)
        try:
            conn.request("GET", f"{_API}/events?stream=true&filters={flt}",
                         headers={"Host": "d"})
            r = conn.getresponse()
            if r.status != 200:
                stop.wait(2.0)
                continue
            on_event("", "connected")
            while not stop.is_set():
                line = r.readline()
                if not line:
                    break  # service went away (idle exit / restart)
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(e, dict):
                    continue
                action = e.get("Action") or e.get("Status") or ""
                if action not in _LIFECYCLE:
                    continue  # e.g. exec / health-check noise
                name = ((e.get("Actor") or {}).get("Attributes") or {}).get("name", "")
                on_event(name, action)
        except (OSError, http.client.HTTPException):
            if not stop.is_set():
                _api_failed()
        finally:
            with _lock:
                _event_conns.discard(conn)
            conn.close()
        stop.wait(0.5)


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
