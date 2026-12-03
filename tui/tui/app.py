"""The agent-sandbox TUI app shell + sandbox actions."""
from __future__ import annotations

import asyncio
import shlex
import subprocess

from textual.app import App, ComposeResult
from textual.containers import Horizontal
from textual.screen import ModalScreen
from textual.widgets import Static, TabbedContent, TabPane, DataTable, Input

from . import clipboard
from .controllers import sandbox as sbc
from .screens.build_images import BuildImagesScreen
from .screens.create_sandbox import CreateSandboxScreen
from .screens.main_layout import MainLayout, RightPane, _row_cells, _row_height
from .screens.network_log import NetworkLog
from .screens.network_rule_global import GlobalRulesScreen
from .screens.overlays import SearchOverlay, CommandOverlay, HelpOverlay
from .screens.sandbox_info import SandboxInfoScreen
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
    /* Data tables fill their panel and scroll internally (height: auto would
       grow to all rows and clip the bottom with no scroll). */
    #rules-table, #mounts-table, #gr-table, #bi-table { height: 1fr; }
    KeyBar { dock: bottom; height: 1; }
    """

    TITLE = "Agent Sandbox"
    BINDINGS = [
        ("enter", "start", "start"),
        ("x", "stop", "stop"),
        ("e", "exec_sandbox", "exec"),
        ("D", "remove", "remove"),
        ("i", "info", "info"),
        ("n", "new_sandbox", "new"),
        ("r", "refresh", "refresh"),
        ("?", "help", "help"),
        ("escape", "back", "back"),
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
            with TabPane("Network Rules (Global)", id="tab-global"):
                yield GlobalRulesScreen()
            with TabPane("Build & Images", id="tab-build"):
                yield BuildImagesScreen()
        yield KeyBar()

    def on_mount(self) -> None:
        # Default focus on the sandbox table so action keys work.
        self._focus_table()
        # Immediate SYNC first paint so the gateway status is visible right
        # away (~50ms), then the async worker + interval take over.
        # NOTE on `podman events`: rootless `podman events --format json
        # --filter type=container` was tried under WSL; it returns immediately
        # with no stream and is fragile to tail/debounce from the UI loop, so we
        # keep a short poll (status @ 2s, gateway @ 1s) as the reliable path.
        self._refresh_gateway()
        self._refresh_gateway_async()
        self._refresh_status()
        self.set_interval(1.0, self._refresh_gateway_async)
        self.set_interval(2.0, self._refresh_status)
        self._update_keybar_for_focus()

    # ---- contextual bottom keybar ----
    def watch_focused(self, focused) -> None:
        try:
            self._update_keybar_for_focus()
        except Exception:
            pass

    def on_tabbed_content_tab_activated(self, event: TabbedContent.TabActivated) -> None:
        # Top tab or right-pane sub-tab changed → refresh the contextual keybar.
        try:
            self._update_keybar_for_focus()
        except Exception:
            pass

    def _update_keybar_for_focus(self) -> None:
        try:
            kb = self.query_one(KeyBar)
        except Exception:
            return
        try:
            active_top = self.query_one("#top-tabs", TabbedContent).active
        except Exception:
            active_top = "tab-sandboxes"
        if active_top == "tab-build":
            kb.set_left("b:build  r:rebuild  R:rebuild-all  l:log")
            return
        if active_top == "tab-global":
            kb.set_left("a:add  e:edit  d:delete  t:toggle")
            return
        # Sandboxes top tab — depends on focus + right-pane sub-tab.
        try:
            ml = self.query_one(MainLayout)
            rp = ml.query_one(RightPane)
            right_active = rp.active
            in_right = self._focused_within(rp)
        except Exception:
            return
        if in_right and right_active == "tab-rules":
            kb.set_left("a:add  e:edit  d:delete  space:toggle  A:toggle all")
        elif in_right and right_active in ("tab-mounts", "tab-netlog"):
            kb.set_left("/:filter  esc:back")
        else:
            kb.set_left("enter:start  x:stop  e:exec  D:remove  i:info  n:new  r:refresh")

    # ---- focus helpers ----
    def action_back(self) -> None:
        """`esc` (global): move focus to the parent tab bar. Modal screens
        (forms/overlays/confirm) handle their own escape (close), so this only
        fires when no modal is open."""
        if isinstance(self.screen, ModalScreen):
            return
        # Inside the right pane but not on its tab bar -> right-pane tab bar.
        try:
            rp = self.query_one(MainLayout).query_one(RightPane)
            rp_tabs = rp.query_one("Tabs")
        except Exception:
            rp_tabs = None
        if rp_tabs is not None and self._focused_within(rp) and self.focused is not rp_tabs:
            rp_tabs.focus()
            return
        # Otherwise -> top tab bar (unless already there).
        try:
            tabs = self.query_one("#top-tabs", TabbedContent).query_one("Tabs")
        except Exception:
            return
        if self.focused is tabs:
            return
        tabs.focus()

    def _focused_within(self, widget) -> bool:
        f = self.focused
        if not f:
            return False
        if f is widget:
            return True
        try:
            for anc in f.ancestors:
                if anc is widget:
                    return True
        except Exception:
            pass
        return False

    def _focus_table(self) -> None:
        try:
            ml = self.query_one(MainLayout)
            ml.sandbox_list.query_one("#sandbox-table").focus()
        except Exception:
            pass

    def _focus_top_tabs(self) -> None:
        try:
            tc = self.query_one("#top-tabs", TabbedContent)
            try:
                tc.query_one("Tabs").focus()
            except Exception:
                tc.focus()
        except Exception:
            pass

    def _focus_active_tab_content(self) -> None:
        """Focus the main content of the currently active top tab, landing on the
        first data row (the 2nd visual row, skipping the header)."""
        try:
            active = self.query_one("#top-tabs", TabbedContent).active
        except Exception:
            return
        if active == "tab-sandboxes":
            self._focus_table_row0()
        elif active == "tab-global":
            self._focus_table_row0("#gr-table")
        elif active == "tab-build":
            self._focus_table_row0("#bi-table")

    def _focus_table_row0(self, selector: str = "#sandbox-table") -> None:
        """Focus a DataTable and place the cursor on its first data row."""
        try:
            table = self.query_one(selector, DataTable)
            if table.row_count:
                try:
                    table.move_cursor(row=0)
                except Exception:
                    table.cursor_row = 0
            table.focus()
        except Exception:
            pass

    def _focus_right_pane(self) -> None:
        """Focus the right-pane's sub-tab bar (Network Log/Rules/Mounts) so the
        user can pick a sub-tab with LEFT/RIGHT, then DOWN to enter."""
        try:
            rp = self.query_one(MainLayout).query_one(RightPane)
            rp.query_one("Tabs").focus()
        except Exception:
            pass

    def _focus_right_pane_active_table(self) -> None:
        """From the right-pane tab bar, DOWN enters the active sub-tab's table on
        its first data row."""
        try:
            rp = self.query_one(MainLayout).query_one(RightPane)
            active = rp.active
            if not active:
                return
            pane = rp.query_one(f"#{active}")
            table = pane.query_one(DataTable)
            if table.row_count:
                try:
                    table.move_cursor(row=0)
                except Exception:
                    table.cursor_row = 0
            table.focus()
        except Exception:
            # Sub-tab has no table (e.g. Network Log placeholder) — nothing to enter.
            pass

    # ---- global key handling: / : and top-tabs down ----
    def on_key(self, event) -> None:
        # Modal screens handle their own keys.
        if isinstance(self.screen, ModalScreen):
            return
        # Don't intercept / or : while typing in an Input (form/overlay).
        if isinstance(self.focused, Input):
            return
        # Textual key names are "slash"/"colon"; compare the character for
        # clarity and version-stability.
        ch = event.character
        if ch == "/":
            event.prevent_default(); event.stop()
            self.push_screen(SearchOverlay(on_submit=self._handle_search))
            return
        if ch == ":":
            event.prevent_default(); event.stop()
            self.push_screen(CommandOverlay(on_submit=self._run_admin_command))
            return
        # From the top tab bar, `down` focuses the active tab's content. Only
        # when the tab bar itself is focused — NOT when focus is anywhere inside
        # the Sandboxes tab (e.g. the right-pane tables), otherwise pressing
        # down in Network Log/Rules/Mounts would jump to the sandbox table.
        if event.key == "down":
            try:
                tc = self.query_one("#top-tabs", TabbedContent)
                tabs = tc.query_one("Tabs")
            except Exception:
                tabs = None
            if tabs is not None and self.focused is tabs:
                event.prevent_default(); event.stop()
                self._focus_active_tab_content()
                return
        # Right-pane sub-tab bar: DOWN enters the active sub-tab's table; UP
        # returns to the top tab bar. (LEFT/RIGHT switching + LEFT-exit at the
        # leftmost sub-tab is handled on the ContentTabs instance itself.)
        if event.key in ("up", "down"):
            try:
                rp_tabs = (self.query_one(MainLayout)
                           .query_one(RightPane).query_one("Tabs"))
            except Exception:
                rp_tabs = None
            if rp_tabs is not None and self.focused is rp_tabs:
                event.prevent_default(); event.stop()
                if event.key == "down":
                    self._focus_right_pane_active_table()
                else:
                    self._focus_top_tabs()
                return

    # ---- search ----
    def _handle_search(self, needle: str) -> None:
        """Filter the in-focus frame."""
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
        # Default: filter the sandbox list by project name (case-insensitive).
        needle_l = needle.lower()
        table = ml.sandbox_list.query_one("#sandbox-table")
        rows = sbc.list_rows()
        table.clear()
        ml.sandbox_list._rows = (
            [r for r in rows if needle_l in r.profile.project_name.lower()]
            if needle_l else rows
        )
        for r in ml.sandbox_list._rows:
            table.add_row(*_row_cells(r), height=_row_height(r))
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
        # If already running, copy the exec command instead (clipboard path).
        if row.status == sbc.RUNNING:
            self.action_exec_sandbox()
            return
        argv = sbc.start_argv(row.profile)
        cmd = f"cd {shlex.quote(str(row.profile.project_path))} && " + shlex.join(argv)
        ok, tool = clipboard.copy_text(cmd)
        if ok:
            self.notify(f"copied ({tool}): {cmd}", severity="information")
        else:
            self.notify(f"{tool}\ncommand: {cmd}", severity="error", timeout=10)

    def action_stop(self) -> None:
        row = self._selected()
        if not row:
            self.notify("no sandbox selected", severity="warning")
            return
        ok, msg = sbc.stop(row.profile)
        self.notify(msg or ("stopped" if ok else "failed"),
                    severity="information" if ok else "error")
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

    def action_remove(self) -> None:
        row = self._selected()
        if not row:
            self.notify("no sandbox selected", severity="warning")
            return
        name = row.profile.project_name

        def on_confirm():
            ok, msg = sbc.remove(row.profile)
            self.notify(msg or ("removed" if ok else "failed"),
                        severity="information" if ok else "error")
            try:
                self.query_one(MainLayout).sandbox_list.refresh_rows()
            except Exception:
                pass
            self._focus_table()

        # Reuse ConfirmScreen from build_images for the confirm modal.
        from .screens.build_images import ConfirmScreen
        self.push_screen(ConfirmScreen(
            f"remove sandbox '{name}'?", [],
            on_confirm,
            header="This stops + removes the container and unregisters the profile.",
            footer="",
        ))

    def action_refresh(self) -> None:
        self._refresh_status()
        self._refresh_gateway_async()
        self._focus_table()
        self.notify("refreshed")

    def action_help(self) -> None:
        self.push_screen(HelpOverlay())

    # ---- async status / gateway refresh ----
    def _refresh_status(self) -> None:
        # Skip while a modal screen is open.
        if isinstance(self.screen, ModalScreen):
            return
        self.run_worker(self._refresh_status_worker(), exclusive=True)

    async def _refresh_status_worker(self) -> None:
        loop = asyncio.get_event_loop()
        rows = await loop.run_in_executor(None, sbc.list_rows_fast)
        self._apply_rows(rows)

    def _apply_rows(self, rows) -> None:
        try:
            ml = self.query_one(MainLayout)
        except Exception:
            return
        try:
            table = ml.sandbox_list.query_one("#sandbox-table", DataTable)
        except Exception:
            return
        cur = table.cursor_row
        ml.sandbox_list._rows = rows
        table.clear()
        if not rows:
            table.add_row("", "[dim]no sandboxes — press n[/dim]", "")
            return
        for r in rows:
            table.add_row(*_row_cells(r), height=_row_height(r))
        try:
            if cur is not None and 0 <= cur < len(rows):
                table.move_cursor(row=cur)
        except Exception:
            pass

    def _refresh_gateway_async(self) -> None:
        if isinstance(self.screen, ModalScreen):
            return
        self.run_worker(self._refresh_gateway_worker(), exclusive=True)

    async def _refresh_gateway_worker(self) -> None:
        loop = asyncio.get_event_loop()
        status = await loop.run_in_executor(None, self._gateway_status)
        self._apply_gateway(status)

    def _gateway_status(self) -> str | None:
        try:
            r = subprocess.run(
                ["podman", "inspect", "egress-gateway", "--format", "{{.State.Status}}"],
                capture_output=True, text=True, timeout=6,
            )
        except Exception:
            return None
        if r.returncode != 0 or not r.stdout.strip():
            return "stopped"
        return r.stdout.strip()

    def _apply_gateway(self, status: str | None) -> None:
        try:
            gw = self.query_one("#gw", Static)
        except Exception:
            return
        if status is None:
            gw.update("gateway: ?")
            gw.add_class("unknown")
            return
        gw.update(f"gateway: {status}")
        gw.remove_class("unknown")
        if status == "running":
            gw.remove_class("stopped")
        else:
            gw.add_class("stopped")

    def _refresh_gateway(self) -> None:
        """Synchronous gateway refresh (kept for direct/immediate use)."""
        self._apply_gateway(self._gateway_status())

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
        self._refresh_gateway_async()
        self._focus_table()
