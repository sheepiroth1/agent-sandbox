"""Tiny dependency-free test harness for the TUI (headless Textual Pilot).

Each suite module defines ``async def run(t: Checker)`` (and optionally
``NEEDS_PODMAN = True`` for suites that create throwaway containers). Run
everything with ``python tests/run.py`` (add ``--podman`` for the integration
suite).

Safety rule for every suite: never change the user's real state. Actions that
would (stop/remove containers, register profiles, write rules, run gateway
scripts) are monkeypatched or the popup is cancelled with esc.
"""
from __future__ import annotations

import os
import sys
import time
from contextlib import asynccontextmanager

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)), "tui-python"))  # the `tui` package


class Checker:
    def __init__(self, suite: str) -> None:
        self.suite = suite
        self.results: list[tuple[str, bool, str]] = []

    def check(self, name: str, ok, detail="") -> bool:
        ok = bool(ok)
        self.results.append((name, ok, str(detail)))
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"   [{detail}]" if detail and not ok else ""))
        return ok

    @property
    def failed(self) -> int:
        return sum(1 for _, ok, _ in self.results if not ok)


@asynccontextmanager
async def running_app(size=(150, 40), notifications=False, settle=1.2):
    """Start the real app headless and wait for the first status load."""
    from tui.app import AgentSandboxApp
    app = AgentSandboxApp()
    async with app.run_test(size=size, notifications=notifications) as pilot:
        await pilot.pause(settle)
        yield app, pilot


def keybar(app) -> str:
    from textual.widgets import Static
    return str(app.query_one("#kb-left", Static).render())


def name_of(w) -> str:
    return f"{type(w).__name__}#{getattr(w, 'id', None)}" if w is not None else "None"


def is_modal(app) -> bool:
    from textual.screen import ModalScreen
    return isinstance(app.screen, ModalScreen)


async def goto_tab(app, pilot, tab: str) -> None:
    from textual.widgets import TabbedContent
    app.query_one("#top-tabs", TabbedContent).active = tab
    await pilot.pause(0.3)


async def focus_rules(app, pilot):
    from tui.screens.main_layout import RightPane
    from tui.screens.network_rule_per_project import NetworkRules
    await goto_tab(app, pilot, "tab-sandboxes")
    app.query_one(RightPane).active = "tab-rules"
    await pilot.pause(0.3)
    t = app.query_one(NetworkRules)
    t.focus()
    await pilot.pause(0.2)
    return t


async def focus_table(app, pilot, tab: str, selector: str):
    from textual.widgets import DataTable
    await goto_tab(app, pilot, tab)
    t = app.query_one(selector, DataTable)
    t.focus()
    await pilot.pause(0.2)
    return t


def no_side_effects() -> list:
    """Stub the lowest-level calls that would change real state, so the real
    TUI flows (popups, confirms, notifications) still run. Returns the call log.
    Call before starting the app; undo with restore_side_effects()."""
    from tui import clipboard, state
    from tui.controllers import admin, allowlist as al, sandbox as sbc
    from tui.screens import create_sandbox as cs
    from tui.screens.build_images import BuildImagesScreen
    calls: list = []
    isolate_rules()
    _saved.update(stop=sbc.stop, remove=sbc.remove, copy=clipboard.copy_text,
                  run=admin.run, register=cs.state.register,
                  build=BuildImagesScreen._run_build, rebuild_all=BuildImagesScreen._rebuild_all,
                  **{f"al_{n}": getattr(al, n) for n in _AL_WRITES})
    sbc.stop = lambda prof: (calls.append(("stop", prof.project_name)), (True, "stopped (stub)"))[1]
    sbc.remove = lambda prof: (calls.append(("remove", prof.project_name)), (True, "removed (stub)"))[1]
    clipboard.copy_text = lambda text: (calls.append(("copy", text)), (True, "stub"))[1]
    admin.run = lambda cmd: (calls.append(("admin", cmd.description)), (True, "ok (stub)"))[1]
    # Never start a real image build or write the user's rule files.
    BuildImagesScreen._run_build = lambda self, ref, rebuild: calls.append(("build", ref, rebuild))
    BuildImagesScreen._rebuild_all = lambda self, refs, **kw: calls.append(("rebuild_all", refs))
    for n in _AL_WRITES:
        setattr(al, n, (lambda name: lambda *a, **k: calls.append((name, *a)))(n))

    def fake_register(path, harness, flags=None):
        calls.append(("register", path, harness, flags))
        return state.Profile(id="test-id", project_path=path, project_name="tmp-proj",
                             harness=harness, flags=flags or {}, created="now")
    cs.state.register = fake_register
    return calls


def isolate_rules():
    """Point the TUI at a temp copy of network_rules/ (every suite), so tests
    never read or write the user's real rules and don't depend on their state.
    Category files the TUI created (``tui_*.conf``, e.g. from manual testing)
    are left out of the copy. Returns the temp network_rules dir."""
    import shutil
    import tempfile
    from pathlib import Path
    from tui import paths
    if "rules_dir" in _rules:
        return _rules["rules_dir"]
    real = Path(paths.env()["NETWORK_RULES_DIR"])
    tmp = Path(tempfile.mkdtemp(prefix="tui-test-rules-")) / "network_rules"
    shutil.copytree(real, tmp, ignore=shutil.ignore_patterns("tui_*.conf"))
    _rules.update(rules_dir=tmp, orig=paths.network_rules_dir)
    paths.network_rules_dir = lambda: tmp
    # Per-project mounts (the harness config layers, approved.json): an empty
    # temp dir, so config tests never write the user's project_mounts/.
    pm = tmp.parent / "project_mounts"
    pm.mkdir()
    _rules["project_mounts"] = pm
    paths.project_mounts_dir = lambda: pm
    # TUI settings (theme): a temp file, never ~/.config/agent-sandbox/.
    from tui import settings
    settings.FILE = tmp.parent / "settings.json"
    _rules["settings"] = settings.FILE
    # Repo settings.conf (DNS_FILTER): a temp copy, never the real file.
    from tui.controllers import admin
    conf = tmp.parent / "settings.conf"
    if admin.SETTINGS_CONF.exists():
        shutil.copy(admin.SETTINGS_CONF, conf)
    admin.SETTINGS_CONF = conf
    _rules["settings_conf"] = conf
    # Network log: a temp netlog.db (absent until a suite creates it).
    from tui.controllers import logs
    logs.DB_FILE = tmp.parent / "netlog.db"
    _rules["netlog_db"] = logs.DB_FILE
    # Gateway report and log: temp files (absent until a suite creates them).
    from tui.controllers import gateway
    gateway.STATUS_FILE = tmp.parent / "gateway_status.json"
    gateway.LOG_FILE = tmp.parent / "controller.log"
    _rules["gateway_status"] = gateway.STATUS_FILE
    _rules["gateway_log"] = gateway.LOG_FILE
    return tmp


_rules: dict = {}


_saved: dict = {}
_AL_WRITES =("add_project", "edit_project", "delete_project",
              "add_baseline", "edit_baseline", "delete_baseline", "create_category")


def restore_side_effects() -> None:
    from tui import clipboard
    from tui.controllers import admin, allowlist as al, sandbox as sbc
    from tui.screens import create_sandbox as cs
    from tui.screens.build_images import BuildImagesScreen
    if not _saved:
        return
    sbc.stop, sbc.remove = _saved["stop"], _saved["remove"]
    clipboard.copy_text, admin.run = _saved["copy"], _saved["run"]
    cs.state.register = _saved["register"]
    BuildImagesScreen._run_build = _saved["build"]
    BuildImagesScreen._rebuild_all = _saved["rebuild_all"]
    for n in _AL_WRITES:
        setattr(al, n, _saved[f"al_{n}"])
    _saved.clear()


def timed():
    s = time.perf_counter()
    return lambda: (time.perf_counter() - s) * 1000
