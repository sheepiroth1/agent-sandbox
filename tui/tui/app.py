"""The agent-sandbox TUI app shell + sandbox actions."""
from __future__ import annotations

import shlex
import subprocess

from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Static, TabbedContent, TabPane

from . import state
from . import clipboard
from .controllers import sandbox as sbc
from .screens.build_images import BuildImagesScreen
from .screens.create_sandbox import CreateSandboxScreen
from .screens.main_layout import MainLayout, RightPane
from .screens.network_log import NetworkLog
from .screens.network_rule_global import GlobalRulesScreen
from .screens.sandbox_info import SandboxInfoScreen
from .widgets.inputline import InputLine
from .widgets.keybar import KeyBar


class AgentSandboxApp(App):
    """Terminal UI for managing agent sandboxes, allowlists, and images."""

    CSS = """
    Screen { layout: vertical; }
    #topbar { height: 1; }
    #topbar #title { width: 1fr; }
    #topbar #gw { width: auto; color: $success; }
    #topbar #gw.stopped { color: $error; }
    #topbar #gw.unknown { color: grey; }
    #top-tabs { height: 1fr; }
    #bottom { height: 2; dock: bottom; }
    #bottom KeyBar { height: 1; }
    #bottom InputLine { height: 1; }
    """

    TITLE = "Agent Sandbox"
    BINDINGS = [
        ("enter", "start", "start"),
        ("x", "stop", "stop"),
        ("e", "exec_sandbox", "exec"),
        ("i", "info", "info"),
        ("n", "new_sandbox", "new"),
        ("r", "refresh", "refresh"),
        ("?", "help", "help"),
        ("ctrl+c", "quit", "quit"),
    ]

    # ---- compose ----
    def compose(self) -> ComposeResult:
        with Horizontal(id="topbar"):
            yield Static("[b]Agent Sandbox[/b]", id="title")
            yield Static("gateway: …", id="gw")
        with TabbedContent(id="top-tabs"):
            with TabPane("Sandboxes", id="tab-sandboxes"):
                yield MainLayout()
            with TabPane("Network Rules (global)", id="tab-global"):
                yield GlobalRulesScreen()
            with TabPane("Build & Images", id="tab-build"):
                yield BuildImagesScreen()
        with Vertical(id="bottom"):
            yield KeyBar()
            yield InputLine()

    def on_mount(self) -> None:
        # Default focus on the sandbox table so action keys work.
        self._focus_table()
        self._refresh_gateway()
        self._set_keybar("enter:start  x:stop  e:exec  i:info  n:new  r:refresh  /:search  ::cmd  ?:help")

    # ---- focus helpers ----
    def _focus_table(self) -> None:
        try:
            ml = self.query_one(MainLayout)
            ml.sandbox_list.query_one("#sandbox-table").focus()
        except Exception:
            pass

    def _set_keybar(self, keys: str) -> None:
        self.query_one(KeyBar).set_keys(keys)

    # ---- global key handling: / and : (only when not typing) ----
    def on_key(self, event) -> None:
        if self.focused is not None and isinstance(self.focused, InputLine):
            return
        # Modal screens handle their own keys.
        if self.screen is not self and not isinstance(self.screen, type(self)):
            return
        if event.key == "/":
            event.prevent_default(); event.stop()
            self._enter_input_mode(InputLine.MODE_SEARCH)
        elif event.key == ":":
            event.prevent_default(); event.stop()
            self._enter_input_mode(InputLine.MODE_CMD)

    def _enter_input_mode(self, mode: str) -> None:
        il = self.query_one(InputLine)
        il.set_mode(mode)
        il.focus()

    # ---- input line messages ----
    def on_input_line_search(self, message: InputLine.Search) -> None:
        self._handle_search(message.value)

    def on_input_line_command(self, message: InputLine.Command) -> None:
        self._run_admin_command(message.value)

    def _handle_search(self, needle: str) -> None:
        """Filter the in-focus frame."""
        # If the Network Log right-tab is active, filter it; else the sandbox list.
        try:
            ml = self.query_one(MainLayout)
        except Exception:
            return
        right = ml.query_one(RightPane)
        active = right.active
        if active == "tab-netlog":
            ml.query_one(NetworkLog).filter(needle)
            return
        if active == "tab-mounts":
            from .screens.mounts import MountsTable
            ml.query_one(MountsTable).filter(needle)
            return
        # Default: filter the sandbox list.
        needle_l = needle.lower()
        table = ml.sandbox_list.query_one("#sandbox-table")
        from .controllers import sandbox as sbc
        rows = sbc.list_rows()
        table.clear()
        ml.sandbox_list._rows = [r for r in rows if needle_l in r.profile.project_name.lower()] if needle_l else rows
        for r in ml.sandbox_list._rows:
            table.add_row(_glyph(r), r.profile.project_name, r.profile.harness)
        self._focus_table()

    # ---- sandbox actions ----
    def _selected(self):
        try:
            return self.query_one(MainLayout).selected()
        except Exception:
            return None

    def action_start(self) -> None:
        row = self._selected()
        if not row:
            self.notify("no sandbox selected", severity="warning")
            return
        # If already running, exec instead.
        if row.status == sbc.RUNNING:
            self.action_exec_sandbox()
            return
        self.notify(f"starting {row.profile.project_name}…")
        sbc.start(row.profile)  # writes handover.sh
        self.exit()  # wrapper runs it and relaunches

    def action_stop(self) -> None:
        row = self._selected()
        if not row:
            self.notify("no sandbox selected", severity="warning")
            return
        ok, msg = sbc.stop(row.profile)
        self.notify(msg or ("stopped" if ok else "failed"), severity="information" if ok else "error")
        self.query_one(MainLayout).sandbox_list.refresh_rows()
        self._focus_table()

    def action_exec_sandbox(self) -> None:
        row = self._selected()
        if not row:
            self.notify("no sandbox selected", severity="warning")
            return
        argv = sbc.exec_argv(row.profile)
        if not argv:
            self.notify("no running container to exec into", severity="warning")
            return
        # Copy the exec command to the clipboard; the user pastes it into their
        # own console. No tty handover.
        cmd = shlex.join(argv)
        ok, tool = clipboard.copy_text(cmd)
        if ok:
            self.notify(f"copied ({tool}): {cmd}", severity="information")
        else:
            self.notify(f"{tool}\ncommand: {cmd}", severity="error", timeout=10)

    def action_info(self) -> None:
        row = self._selected()
        if not row:
            self.notify("no sandbox selected", severity="warning")
            return
        self.push_screen(SandboxInfoScreen(sbc.info(row.profile)))

    def action_new_sandbox(self) -> None:
        self.push_screen(CreateSandboxScreen())

    def action_refresh(self) -> None:
        try:
            self.query_one(MainLayout).sandbox_list.refresh_rows()
        except Exception:
            pass
        self._refresh_gateway()
        self._focus_table()
        self.notify("refreshed")

    def action_help(self) -> None:
        self.notify("enter:start x:stop e:exec i:info n:new r:refresh /:search ::cmd", timeout=6)

    # ---- admin (M8) ----
    def _run_admin_command(self, line: str) -> None:
        from .controllers import admin as adm
        from .screens.build_images import BuildLogScreen, ConfirmScreen
        cmd = adm.parse(line)
        if cmd is None:
            self.notify(f"unknown command: {line!r}", severity="warning")
            self._focus_table()
            return
        if cmd.stream:
            self.app.push_screen(BuildLogScreen(cmd.argv))
            return
        if cmd.confirm:
            self.app.push_screen(ConfirmScreen(
                cmd.description, [],
                lambda: self._exec_admin(cmd),
            ))
            return
        self._exec_admin(cmd)

    def _exec_admin(self, cmd) -> None:
        from .controllers import admin as adm
        ok, out = adm.run(cmd)
        self.notify(out[:200] or ("done" if ok else "failed"),
                    severity="information" if ok else "error")
        self._refresh_gateway()
        self._focus_table()

    # ---- gateway indicator ----
    def _refresh_gateway(self) -> None:
        gw = self.query_one("#gw", Static)
        try:
            r = subprocess.run(
                ["podman", "inspect", "egress-gateway", "--format", "{{.State.Status}}"],
                capture_output=True, text=True, timeout=6,
            )
        except Exception:
            gw.update("gateway: ?")
            gw.set_class(True, "unknown")
            return
        if r.returncode != 0 or not r.stdout.strip():
            gw.update("gateway: stopped")
            gw.remove_class("unknown")
            gw.add_class("stopped")
        else:
            st = r.stdout.strip()
            gw.update(f"gateway: {st}")
            gw.remove_class("unknown")
            if st == "running":
                gw.remove_class("stopped")
            else:
                gw.add_class("stopped")


def _glyph(row) -> str:
    from .controllers.sandbox import RUNNING, STOPPED, CREATING, NONE
    _G = {
        RUNNING: "[green]▶[/green]",
        STOPPED: "[red]■[/red]",
        CREATING: "[yellow]●[/yellow]",
        NONE: "[red]■[/red]",
    }
    return _G.get(row.status, "■")
