"""Podman integration (opt-in: `run.py --podman`).

Creates and removes throwaway `alpine` containers named `tui-test-*` (and, for
the live-status check, one named with a sandbox's container prefix so the row
lights up). Never touches existing containers.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time

from harness import Checker

NEEDS_PODMAN = True
IMAGE = "docker.io/library/alpine:latest"


def _pod(*args):
    return subprocess.run(["podman", *args], capture_output=True, text=True)


def _service_pids(sock: str) -> list[int]:
    out = subprocess.run(["pgrep", "-f", f"^podman system service .*{sock}"],
                         capture_output=True, text=True).stdout.split()
    return [int(p) for p in out]


def _fresh_podman():
    """Re-import tui.podman with clean module state."""
    old = sys.modules.pop("tui.podman", None)
    if old is not None:
        old.shutdown()  # the service earlier suites in this process started
    import tui.podman as podman
    return podman


async def run(t: Checker) -> None:
    os.environ.pop("AGENT_SANDBOX_PODMAN_SOCK", None)
    os.environ.pop("CONTAINER_HOST", None)
    if _pod("image", "exists", IMAGE).returncode != 0:
        t.check(f"{IMAGE} available locally", False, "pull it first")
        return
    podman = _fresh_podman()
    from tui.controllers import images as imgc, sandbox as sbc

    # ---------- private service lifecycle ----------
    priv = podman.private_socket()
    t.check("no private service before start", not _service_pids(priv), _service_pids(priv))
    b = podman.warm_up()
    t.check("warm_up starts the private service -> api", b == "api" and podman.socket_path() == priv,
            (b, podman.socket_path()))
    t.check("private dir is 0700", oct(os.stat(os.path.dirname(priv)).st_mode & 0o777) == "0o700")
    t.check("exactly one service", len(_service_pids(priv)) == 1, _service_pids(priv))
    r = subprocess.run([sys.executable, "-c", "import os; os.environ.pop('AGENT_SANDBOX_PODMAN_SOCK', None);"
                        "from tui import podman; print(podman.warm_up())"],
                       capture_output=True, text=True, cwd=os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "tui-python"))
    t.check("a 2nd TUI process reuses it", r.stdout.strip() == "api" and len(_service_pids(priv)) == 1,
            (r.stdout.strip(), _service_pids(priv)))

    # ---------- API and CLI give identical results ----------
    api = {"containers": podman.containers(), "images": podman.images(),
           "rows": [(r.profile.id, r.status, r.container) for r in sbc.list_rows()],
           "inventory": [tuple(vars(r).values()) for r in imgc.inventory()]}
    s = time.perf_counter(); podman.containers(); api_ms = (time.perf_counter() - s) * 1000
    os.environ["AGENT_SANDBOX_PODMAN_SOCK"] = "/nonexistent.sock"
    podman._state.update(ok=None, checked=0.0, path="")
    t.check("explicit bad socket -> CLI fallback", podman.backend() == "cli")
    cli = {"containers": podman.containers(), "images": podman.images(),
           "rows": [(r.profile.id, r.status, r.container) for r in sbc.list_rows()],
           "inventory": [tuple(vars(r).values()) for r in imgc.inventory()]}
    s = time.perf_counter(); podman.containers(); cli_ms = (time.perf_counter() - s) * 1000
    for k in api:
        t.check(f"api == cli: {k}", api[k] == cli[k])
    t.check("api is much faster than the cli", api_ms * 5 < cli_ms, f"api {api_ms:.1f} ms, cli {cli_ms:.0f} ms")
    os.environ.pop("AGENT_SANDBOX_PODMAN_SOCK")
    podman._state.update(ok=None, checked=0.0, path="")
    podman.warm_up()

    # ---------- stop / rm on a throwaway container (api, then cli) ----------
    for mode in ("api", "cli"):
        if mode == "cli":
            os.environ["AGENT_SANDBOX_PODMAN_SOCK"] = "/nonexistent.sock"
            podman._state.update(ok=None, checked=0.0, path="")
        name = f"tui-test-{mode}"
        _pod("rm", "-f", name)
        _pod("run", "-d", "--name", name, IMAGE, "sleep", "300")
        t.check(f"{mode}: container_state running", podman.container_state(name) == "running")
        ok, _ = podman.stop(name, timeout=1)
        t.check(f"{mode}: stop", ok and podman.container_state(name) == "exited")
        t.check(f"{mode}: stop when already stopped is ok", podman.stop(name, timeout=1)[0])
        t.check(f"{mode}: rm -f", podman.rm_force(name)[0] and podman.container_state(name) is None)
        t.check(f"{mode}: rm -f of a missing container is ok", podman.rm_force(name)[0])
    os.environ.pop("AGENT_SANDBOX_PODMAN_SOCK", None)
    podman._state.update(ok=None, checked=0.0, path="")
    podman.warm_up()

    # ---------- service killed mid-session -> CLI, then respawn ----------
    for pid in _service_pids(priv):
        os.kill(pid, 9)
    time.sleep(0.3)
    t.check("service killed: calls still work (CLI)", isinstance(podman.containers(), dict))
    t.check("...and it respawns", podman.warm_up() == "api" and len(_service_pids(priv)) == 1)
    podman.shutdown(); time.sleep(0.3)
    t.check("shutdown stops it + removes the socket", not _service_pids(priv) and not os.path.exists(priv))

    # ---------- live status in the app via podman events ----------
    podman = _fresh_podman()
    import tui.app as app_mod
    app_mod.podman = podman
    import tui.controllers.sandbox as sbc_mod
    sbc_mod.podman = podman
    from tui.app import AgentSandboxApp
    from textual.widgets import DataTable
    rows = sbc.list_rows()
    target = next((r for r in rows if r.status == sbc.NONE), None)
    app = AgentSandboxApp()
    async with app.run_test(size=(150, 40)) as pilot:
        await pilot.pause(2.0)
        t.check("app is on the api backend", podman.backend() == "api")
        refreshes = []
        real = app._refresh_status
        app._refresh_status = lambda: (refreshes.append(time.monotonic()), real())
        name = (f"{target.profile.project_name}-{target.profile.harness}-tuitest" if target
                else "tui-test-events")
        sb = app.query_one("#sandbox-table", DataTable)
        idx = next((i for i, r in enumerate(app.query_one("MainLayout").sandbox_list._rows)
                    if target and r.profile.id == target.profile.id), None)
        t_start = time.monotonic()
        _pod("run", "-d", "--name", name, IMAGE, "sleep", "300")
        await pilot.pause(1.2)
        t.check("container start -> status reload pushed (no polling)", refreshes and refreshes[0] - t_start < 1.5,
                [round(x - t_start, 2) for x in refreshes])
        if idx is not None:
            t.check("...the sandbox row turns running (●)", "●" in str(sb.get_row_at(idx)[0]),
                    str(sb.get_row_at(idx)[0]))
        n = len(refreshes)
        _pod("rm", "-f", name)
        await pilot.pause(1.2)
        t.check("container removed -> another reload", len(refreshes) > n)
        if idx is not None:
            t.check("...the row is back to not running (○)", "○" in str(sb.get_row_at(idx)[0]),
                    str(sb.get_row_at(idx)[0]))
        t.check("a burst of events -> few reloads (debounced)", len(refreshes) <= 4, len(refreshes))
    podman.shutdown()
    time.sleep(0.3)
    t.check("app exit leaves no podman service", not _service_pids(priv), _service_pids(priv))
    _pod("rm", "-f", name)
