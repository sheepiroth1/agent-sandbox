"""The agent-sandbox TUI app shell + sandbox actions."""
from __future__ import annotations

import asyncio
import shlex

from textual.app import App, ComposeResult
from textual.containers import Horizontal
from textual.screen import ModalScreen
from textual.widgets import Static, TabbedContent, TabPane, DataTable, Input

from . import clipboard, podman
from .controllers import sandbox as sbc
from .screens.build_images import BuildImagesScreen
from .screens.create_sandbox import CreateSandboxScreen
from .screens.main_layout import MainLayout, RightPane
from .screens.network_log import NetworkLog
from .screens.network_rule_global import GlobalRulesScreen
from .screens.overlays import GatewayPopup, HelpOverlay, SearchOverlay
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
    KeyBar { dock: bottom; height: 2; }
    /* Notifications: lower-centre, just above the 2-line keybar, so they're
       easy to see (Textual's default is bottom-right). */
    ToastRack { align: center bottom; margin-bottom: 3; }
    ToastHolder { align-horizontal: center; }
    """

    TITLE = "Agent Sandbox"
    # Only truly global keys live here. Per-tab actions are bound on the tab's
    # own widgets (SandboxList / MainLayout / rules / global / build), so they
    # never fire from another tab.
    BINDINGS = [
        ("?", "help", "help"),
        ("g", "gateway", "gateway"),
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
        self.call_after_refresh(self._install_top_tabs_no_wrap)
        # No polling. Status + gateway load on launch; afterwards podman's
        # event stream pushes changes (incl. sandboxes started from the user's
        # own console). Also refreshed after TUI actions, on Sandboxes-tab
        # entry and on `r` (the fallback when only the CLI is available).
        # Both load in background threads: the first frame paints immediately
        # from the profile cache (status "·" until the query returns).
        # Start (or find) the podman API socket in the background; until it
        # answers, podman calls use the CLI. See tui/podman.py.
        self.run_bg(podman.warm_up, group="podman")
        self._start_event_watch()
        self._refresh_gateway_async()
        self._refresh_status()
        self._update_keybar_for_focus()

    def _install_top_tabs_no_wrap(self) -> None:
        """Top tab bar: ←/→ stop at the first/last tab (no wrap-around)."""
        try:
            from textual.widgets._tabbed_content import ContentTabs
            from .widgets.tabs_nowrap import install_no_wrap
            tc = self.query_one("#top-tabs", TabbedContent)
            install_no_wrap(tc.get_child_by_type(ContentTabs))
        except Exception:
            pass

    # ---- contextual bottom keybar ----
    # NOTE: App.focused is a plain property (not reactive), so a
    # `watch_focused` on the App never fires — listen for focus events instead.
    def on_descendant_focus(self, event) -> None:
        self.call_after_refresh(self._update_keybar_for_focus)

    def on_tabbed_content_tab_activated(self, event: TabbedContent.TabActivated) -> None:
        # Top tab or right-pane sub-tab changed → refresh the contextual keybar.
        self.call_after_refresh(self._update_keybar_for_focus)
        # Entering the Sandboxes tab reloads container status (no poll).
        if event.tabbed_content.id == "top-tabs" and \
                getattr(event.pane, "id", None) == "tab-sandboxes":
            self._refresh_status()

    def _update_keybar_for_focus(self) -> None:
        # While a popup is open its own widgets hold focus; leave the bar as
        # it was — focus returns to the same widget when the popup closes
        # (and that restore fires no new focus event).
        if isinstance(self.screen, ModalScreen):
            return
        try:
            kb = self.query_one(KeyBar)
        except Exception:
            return
        try:
            active_top = self.query_one("#top-tabs", TabbedContent).active
        except Exception:
            active_top = "tab-sandboxes"
        try:
            top_tabs = self.query_one("#top-tabs", TabbedContent).query_one("Tabs")
        except Exception:
            top_tabs = None
        if top_tabs is not None and self.focused is top_tabs:
            kb.set_left("")
            return
        if active_top == "tab-build":
            kb.set_left("b:build  r:rebuild  R:rebuild-all  p:prune  l:log  t:tree/flat")
            return
        if active_top == "tab-global":
            kb.set_left("a:add  e:edit  d:delete  s:sort")
            return
        # Sandboxes top tab — depends on focus + right-pane sub-tab.
        try:
            ml = self.query_one(MainLayout)
            rp = ml.query_one(RightPane)
            right_active = rp.active
            in_right = self._focused_within(rp)
        except Exception:
            return
        try:
            rp_tabs = rp.query_one("Tabs")
        except Exception:
            rp_tabs = None
        if rp_tabs is not None and self.focused is rp_tabs:
            kb.set_left("")
        elif in_right and right_active == "tab-rules":
            kb.set_left("a:add  e:edit  d:delete  space:expand  A:expand all  s:sort")
        elif in_right and right_active == "tab-mounts":
            kb.set_left("/:filter")
        elif in_right:
            kb.set_left("")
        else:
            kb.set_left("a:add  d:delete  enter:start  x:stop  s:shell  i:info  c:clean  r:refresh")

    # ---- focus helpers ----
    def action_back(self) -> None:
        """`esc` (global): move focus to the parent tab bar. Modal screens
        (forms/overlays/confirm) handle their own escape (close), so this only
        fires when no modal is open."""
        if isinstance(self.screen, ModalScreen):
            return
        # A filtered view: the first esc clears the filter (focus stays).
        f = self.focused
        for w in ([f, *f.ancestors] if f is not None else []):
            if getattr(w, "_needle", "") and callable(getattr(w, "filter", None)):
                w.filter("")
                self.notify("filter cleared")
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
        """Focus a DataTable, keeping its previous selection (the cursor is
        only reset to row 0 if it's out of range)."""
        try:
            self._focus_keep_cursor(self.query_one(selector, DataTable))
        except Exception:
            pass

    @staticmethod
    def _focus_keep_cursor(table: DataTable) -> None:
        cur = table.cursor_row
        if table.row_count and (cur is None or not 0 <= cur < table.row_count):
            table.move_cursor(row=0)
        table.focus()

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
            self._focus_keep_cursor(pane.query_one(DataTable))
        except Exception:
            # Sub-tab has no table (e.g. Network Log placeholder) — nothing to enter.
            pass

    # ---- global key handling: / and top-tabs down ----
    def on_key(self, event) -> None:
        # Modal screens handle their own keys.
        if isinstance(self.screen, ModalScreen):
            return
        # Don't intercept / while typing in an Input (form/overlay).
        if isinstance(self.focused, Input):
            return
        # Compare the character (version-stable vs the "slash" key name).
        ch = event.character
        if ch == "/":
            event.prevent_default(); event.stop()
            # Remember where focus was: the popup steals it.
            try:
                self._search_in_right = self._focused_within(
                    self.query_one(MainLayout).query_one(RightPane))
            except Exception:
                self._search_in_right = False
            self.push_screen(SearchOverlay(on_submit=self._handle_search))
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
        """Filter the frame the user is in (the active top tab; on Sandboxes,
        the right-pane sub-tab if focus was there, else the sandbox list)."""
        active_top = self.query_one("#top-tabs", TabbedContent).active
        if active_top == "tab-global":
            self.query_one(GlobalRulesScreen).filter(needle)
            return
        if active_top == "tab-build":
            self.query_one(BuildImagesScreen).filter(needle)
            return
        try:
            ml = self.query_one(MainLayout)
        except Exception:
            return
        right = ml.query_one(RightPane)
        if self._search_in_right:
            from .screens.mounts import MountsTable
            from .screens.network_rule_per_project import NetworkRules
            target = {"tab-netlog": NetworkLog, "tab-mounts": MountsTable,
                      "tab-rules": NetworkRules}.get(right.active)
            if target is not None:
                w = ml.query_one(target)
                w.filter(needle)
                if w.can_focus:
                    w.focus()
            return
        # Default: filter the already-loaded sandbox rows (no podman query).
        ml.sandbox_list.filter(needle)
        self._focus_table()

    # ---- background jobs ----
    def run_bg(self, fn, done=None, *, start_msg: str | None = None,
               group: str = "action", exclusive: bool = False) -> None:
        """Run blocking ``fn`` (podman, clip.exe, scripts) in a thread so the UI
        never waits on it; ``done(result)`` then runs on the UI loop."""
        if start_msg:
            self.notify(start_msg)

        async def job():
            try:
                res = await asyncio.to_thread(fn)
            except Exception as e:  # surface, don't crash the app
                self.notify(f"error: {e}", severity="error")
                return
            if done is not None:
                done(res)

        self.run_worker(job(), group=group, exclusive=exclusive)

    def _copy_cmd(self, cmd: str) -> None:
        """Copy ``cmd`` to the clipboard (clip.exe is ~100ms+) off the UI loop."""
        def done(res):
            ok, tool = res
            if ok:
                self.notify(f"copied ({tool}): {cmd}", severity="information")
            else:
                self.notify(f"{tool}\ncommand: {cmd}", severity="error", timeout=10)
        self.run_bg(lambda: clipboard.copy_text(cmd), done)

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
        self._copy_cmd(f"cd {shlex.quote(str(row.profile.project_path))} && " + shlex.join(argv))

    _search_in_right = False

    def _reload_sandboxes(self) -> None:
        """After a sandbox CRUD action: reload status + the right panes."""
        self._refresh_status()

    def action_stop(self) -> None:
        row = self._selected()
        if not row:
            self.notify("no sandbox selected", severity="warning")
            return

        def done(res):
            ok, msg = res
            self.notify(msg or ("stopped" if ok else "failed"),
                        severity="information" if ok else "error")
            self._reload_sandboxes()

        self.run_bg(lambda: sbc.stop(row.profile), done,
                    start_msg=f"stopping {row.profile.project_name}…")

    def action_exec_sandbox(self) -> None:
        row = self._selected()
        if not row:
            self.notify("no sandbox selected", severity="warning")
            return

        # Look up the live container, then copy `podman exec` to the clipboard;
        # the user pastes it into their own console. No tty handover.
        def find_and_copy():
            argv = sbc.exec_argv(row.profile)
            if not argv:
                return None, None
            cmd = shlex.join(argv)
            return cmd, clipboard.copy_text(cmd)

        def done(res):
            cmd, copied = res
            if cmd is None:
                self.notify("no running container to exec into", severity="warning")
                return
            ok, tool = copied
            if ok:
                self.notify(f"copied ({tool}): {cmd}", severity="information")
            else:
                self.notify(f"{tool}\ncommand: {cmd}", severity="error", timeout=10)

        self.run_bg(find_and_copy, done)

    def action_info(self) -> None:
        row = self._selected()
        if not row:
            self.notify("no sandbox selected", severity="warning")
            return
        self.run_bg(lambda: sbc.info(row.profile),
                    lambda info: self.push_screen(SandboxInfoScreen(info)))

    def action_new_sandbox(self) -> None:
        self.push_screen(CreateSandboxScreen())

    def action_remove(self) -> None:
        row = self._selected()
        if not row:
            self.notify("no sandbox selected", severity="warning")
            return
        name = row.profile.project_name

        def done(res):
            ok, msg = res
            self.notify(msg or ("removed" if ok else "failed"),
                        severity="information" if ok else "error")
            self._reload_sandboxes()
            self._focus_table()

        def on_confirm():
            self.run_bg(lambda: sbc.remove(row.profile), done,
                        start_msg=f"removing {name}…")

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
        try:
            from .screens.mounts import MountsTable
            from .screens.network_rule_per_project import NetworkRules
            self.query_one(NetworkRules).refresh_rules()
            self.query_one(MountsTable).refresh_mounts()
        except Exception:
            pass
        self.notify("refreshed")

    def action_help(self) -> None:
        self.push_screen(HelpOverlay())

    # ---- live status: podman events push updates (no polling) ----
    _event_timer = None
    _gw_dirty = False

    def _start_event_watch(self) -> None:
        import threading
        self._events_stop = threading.Event()
        threading.Thread(target=podman.watch_events,
                         args=(self._on_podman_event_thread, self._events_stop),
                         name="podman-events", daemon=True).start()

    def _on_podman_event_thread(self, name: str, action: str) -> None:
        try:
            self.call_from_thread(self._on_podman_event, name, action)
        except Exception:
            pass  # app shutting down

    def _on_podman_event(self, name: str, action: str) -> None:
        """Coalesce bursts (create/init/start arrive together) into one reload
        ~0.25 s after the last event."""
        if not name or name == "egress-gateway":
            self._gw_dirty = True
        if self._event_timer is not None:
            self._event_timer.stop()
        self._event_timer = self.set_timer(0.25, self._flush_podman_events)

    def _flush_podman_events(self) -> None:
        self._event_timer = None
        self._refresh_status()
        if self._gw_dirty:
            self._gw_dirty = False
            self._refresh_gateway_async()

    def on_unmount(self) -> None:
        stop = getattr(self, "_events_stop", None)
        if stop is not None:
            stop.set()

    # ---- async status / gateway refresh ----
    # Separate worker groups: an exclusive worker cancels every other worker in
    # its group, so status + gateway sharing the default group meant starting
    # one (e.g. `r`) silently cancelled the other.
    def _refresh_status(self) -> None:
        self.run_bg(sbc.list_rows, self._apply_rows, group="status", exclusive=True)

    def _apply_rows(self, rows) -> None:
        try:
            ml = self.query_one(MainLayout)
            ml.sandbox_list.render_rows(rows)
            ml.sync_right_panes()
        except Exception:
            pass

    def _refresh_gateway_async(self) -> None:
        self.run_bg(self._gateway_status, self._apply_gateway,
                    group="gateway", exclusive=True)

    @staticmethod
    def _gateway_status() -> str | None:
        try:
            return podman.container_state("egress-gateway") or "stopped"
        except Exception:
            return None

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

    # ---- maintenance actions (were the `:` command line) ----
    def action_gateway(self) -> None:
        """`g`: gateway popup (start / stop / restart)."""
        if isinstance(self.screen, ModalScreen):
            return
        from .controllers import admin as adm
        status = str(self.query_one("#gw", Static).render()).removeprefix("gateway: ")
        cmds = {"start": adm.gateway_start, "stop": adm.gateway_stop,
                "restart": adm.gateway_restart}
        self.push_screen(GatewayPopup(status, lambda a: self._admin(cmds[a]())))

    def action_gc_instances(self) -> None:
        from .controllers import admin as adm
        self._admin(adm.gc_instances())

    def action_image_prune(self) -> None:
        from .controllers import admin as adm
        self._admin(adm.image_prune(), after=self._refresh_build)

    def _refresh_build(self) -> None:
        try:
            self.query_one(BuildImagesScreen).refresh_table()
        except Exception:
            pass

    def _admin(self, cmd, after=None) -> None:
        """Run a maintenance command in the background (confirm first if it's
        disruptive), then refresh what it may have changed."""
        def run():
            def done(res):
                ok, out = res
                self.notify(out[:200] or ("done" if ok else "failed"),
                            severity="information" if ok else "error")
                self._refresh_gateway_async()
                self._refresh_status()
                if after:
                    after()
            self.run_bg(lambda: adm_run(cmd), done, start_msg=f"running {cmd.description}…")

        from .controllers.admin import run as adm_run
        if cmd.confirm:
            from .screens.build_images import ConfirmScreen
            self.push_screen(ConfirmScreen(f"{cmd.description}?", [], run, header="", footer=""))
        else:
            run()
