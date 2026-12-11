"""Main layout: sandbox list (left) + right sub-tabs (Network Log default).

Loads sandbox profiles from the cache, renders an icon/NAME/HARNESS table,
and exposes the selected row for the app's key actions (start/stop/exec/info/
new). Arrow keys at a table edge hand focus to a neighbour via
NavigableDataTable callbacks.
"""
from __future__ import annotations

import textwrap

from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import DataTable, Static, TabbedContent, TabPane

from .. import theme
from ..controllers import sandbox as sbc
from ..widgets.navigable_table import NavigableDataTable
from ..widgets.filter_bar import FilterBar
from .mounts import MountsTable
from .network_log import NetworkLog
from .network_rule_per_project import NetworkRules
from .config_changes import ConfigTable

# Status icon + row colour. The icon carries the meaning (play = running,
# stop square = stopped, half circle = creating); the colour reinforces it.
_STATUS_ICON = {
    sbc.PENDING: "·",
    sbc.RUNNING: "●",     # green text
    sbc.CREATING: "◐",
    sbc.STOPPED: "○",     # red text
    sbc.NONE: "○",
}
# Status -> colour role (tui/theme.py).
_STATUS_COLOR = {
    sbc.PENDING: "pending",
    sbc.RUNNING: "running",
    sbc.CREATING: "creating",
    sbc.STOPPED: "stopped",
    sbc.NONE: "stopped",
}

# A running sandbox whose project the gateway blocked (no network; `g` says why).
_BLOCKED_ICON = "⊘"

_ICON_W = 1
_HARNESS_MIN = 7      # len("HARNESS")
_PROJECT_MIN = 8
_CELL_PAD = 2         # DataTable renders each column as width + 2 (padding)


def _wrap_lines(text: str, width: int) -> list[str]:
    """Wrap `text` to `width` columns (breaks at spaces/hyphens, hard-breaks
    over-long tokens)."""
    if not text:
        return [""]
    lines = textwrap.wrap(str(text), width=max(width, 1),
                          break_long_words=True, break_on_hyphens=True)
    return lines if lines else [""]


def _color(text: str, status: str) -> str:
    c = theme.c(_STATUS_COLOR.get(status, "stopped"))
    return "\n".join(f"[{c}]{ln}[/{c}]" for ln in text.split("\n"))


class SandboxList(VerticalScroll):
    """Left panel: sandbox status table (icon | NAME | HARNESS).

    Column widths are computed from the panel width so the table never scrolls
    horizontally; long values wrap onto extra lines instead of being cut off.

    enter on a row selects it → the app's action_start runs (the DataTable
    consumes `enter` before the App binding, so selection is the route in).
    """

    DEFAULT_CSS = """
    SandboxList { width: 50; border: round $primary; padding: 0 1;
                  overflow-x: hidden; }
    SandboxList #sandbox-table { height: 1fr; overflow-x: hidden; }
    """

    # Row actions only apply while focus is in the sandbox list. CRUD keys are
    # the same in every tab (c create, e edit, d delete). Start/stop is one
    # toggle on space, so the bar never changes with the container status.
    BINDINGS = [
        ("c", "app.new_sandbox", "create"),
        ("e", "app.edit_sandbox", "edit"),
        ("d", "app.remove", "delete"),
        ("space", "app.toggle_sandbox", "start/stop"),
        ("s", "app.exec_sandbox", "shell"),
        ("i", "app.info", "info"),
    ]

    def compose(self) -> ComposeResult:
        table = NavigableDataTable(
            id="sandbox-table",
            cursor_type="row",
            on_up=lambda: self.app._focus_top_tabs(),
            on_right=lambda: self.app._focus_right_pane(),
        )
        table.add_column(" ", width=_ICON_W, key="icon")
        table.add_column("NAME", width=_PROJECT_MIN, key="project")
        table.add_column("HARNESS", width=_HARNESS_MIN, key="harness")
        yield FilterBar(noun="sandboxes", id="sb-filter")
        yield table

    def on_mount(self) -> None:
        self._rows = []
        self._all_rows = []
        self._needle = ""
        # Paint immediately from the profile cache (no podman); the app's
        # status worker fills in the real status a moment later.
        self.refresh_rows()

    def on_resize(self, event) -> None:
        self.render_rows(getattr(self, "_all_rows", []))

    def filter(self, needle: str) -> None:
        """`/` search: filter the loaded rows by project name (in memory)."""
        self._needle = needle.lower()
        self.render_rows(self._all_rows, keep_cursor=False)

    # ---- column sizing ----
    def _widths(self, rows) -> tuple[int, int]:
        """(project_w, harness_w) so icon+project+harness fit the panel."""
        avail = self.content_size.width or 46
        harness_w = max([_HARNESS_MIN] + [len(r.profile.harness) for r in rows])
        # Don't let harness starve project on a narrow panel.
        harness_w = min(harness_w, max(_HARNESS_MIN, avail // 3))
        project_w = avail - _ICON_W - harness_w - 3 * _CELL_PAD
        return max(project_w, _PROJECT_MIN), harness_w

    def render_rows(self, rows, keep_cursor: bool = True) -> None:
        """Render `rows` (icon, wrapped project, wrapped harness), sizing
        columns to the panel so nothing is cut off or scrolls sideways."""
        table = self.query_one("#sandbox-table", DataTable)
        cur = table.cursor_row
        # Keep the cursor on the same sandbox (by id — a new one may insert
        # above it), or move it to `select_id` (just created).
        prev = getattr(self, "_rows", None) or []
        want = getattr(self, "select_id", None) or (
            prev[cur].profile.id if cur is not None and 0 <= cur < len(prev) else None)
        self.select_id = None
        self._all_rows = list(rows)
        needle = getattr(self, "_needle", "")
        self._rows = [r for r in self._all_rows
                      if not needle or needle in r.profile.project_name.lower()]
        project_w, harness_w = self._widths(self._rows)
        try:
            table.columns["project"].width = project_w
            table.columns["harness"].width = harness_w
        except Exception:
            pass
        table.clear()
        try:
            self.query_one("#sb-filter", FilterBar).show(
                needle, len(self._rows), len(self._all_rows))
        except Exception:
            pass
        if not self._rows:
            msg = "no matches" if needle else "no sandboxes — press c to create one"
            table.add_row("", f"[dim]{msg}[/dim]", "")
            return
        for r in self._rows:
            proj = _wrap_lines(r.profile.project_name, project_w)
            harn = _wrap_lines(r.profile.harness, harness_w)
            c = theme.c(_STATUS_COLOR.get(r.status, "stopped"))
            if r.blocked:
                e = theme.c("error")
                icon = f"[{e}]{_BLOCKED_ICON}[/{e}]"
            else:
                icon = f"[{c}]{_STATUS_ICON.get(r.status, '○')}[/{c}]"
            table.add_row(icon,
                          _color("\n".join(proj), r.status),
                          _color("\n".join(harn), r.status),
                          height=max(len(proj), len(harn), 1))
        target = next((i for i, r in enumerate(self._rows) if r.profile.id == want), None)
        if target is None and keep_cursor and cur is not None:
            # The selected sandbox is gone (deleted): same position, or the
            # last row if that position no longer exists — never the top.
            target = min(cur, len(self._rows) - 1)
        if target is not None:
            try:
                table.move_cursor(row=target)
            except Exception:
                pass

    def refresh_view(self) -> str:
        """F5 (App.action_refresh): reload the sandbox status."""
        self.app._refresh_status()
        return "sandboxes"

    def refresh_rows(self) -> None:
        """Instant repaint from the profile cache, then a background status
        reload (never blocks on podman)."""
        self.render_rows(sbc.rows_pending())
        try:
            self.app._refresh_status()
        except Exception:
            pass

    def selected(self) -> sbc.SandboxRow | None:
        table = self.query_one("#sandbox-table", DataTable)
        if not getattr(self, "_rows", None):
            return None
        idx = table.cursor_row
        if idx is None or idx < 0 or idx >= len(self._rows):
            return None
        return self._rows[idx]


class RightPane(TabbedContent):
    """Right pane: Network Log / Network Rules / Mounts / Config sub-tabs.

    The tab bar's LEFT is overridden so that at the leftmost sub-tab (Network
    Log) it exits to the sandbox list instead of switching tabs; elsewhere LEFT
    switches to the previous sub-tab (default). UP/DOWN are handled at the App
    level (Tabs doesn't bind them).
    """

    _FIRST_TAB = "tab-netlog"

    def on_mount(self) -> None:
        # The ContentTabs child isn't mounted yet during our on_mount, so defer
        # the override until the widget tree is ready.
        self.call_after_refresh(self._install_left_exit)

    def _install_left_exit(self) -> None:
        """No wrap-around at either end; ← on the first sub-tab (Network Log)
        exits to the sandbox list instead."""
        try:
            from textual.widgets._tabbed_content import ContentTabs
            tabs = self.get_child_by_type(ContentTabs)
        except Exception:
            return
        from ..widgets.tabs_nowrap import install_no_wrap
        install_no_wrap(tabs, on_first_left=lambda: self.app._focus_table())


class MainLayout(Horizontal):
    """The Sandboxes top-tab content: SandboxList | RightPane."""

    DEFAULT_CSS = """
    MainLayout { height: 1fr; }
    MainLayout > VerticalScroll { width: 50; }
    MainLayout > TabbedContent { width: 1fr; }
    #nl-table { height: 1fr; }
    #nl-tally { height: 1; padding: 0 1; }
    """

    # Refresh is F5, global (App.action_refresh): it reloads the active tab.

    def compose(self) -> ComposeResult:
        yield SandboxList()
        with RightPane():
            with TabPane("Network Log", id="tab-netlog"):
                yield FilterBar(noun="entries", id="netlog-filter")
                yield Static("", id="nl-tally")
                yield NetworkLog()
            with TabPane("Network Rules", id="tab-rules"):
                yield FilterBar(noun="rules", id="rules-filter")
                yield NetworkRules()
            with TabPane("Mounts", id="tab-mounts"):
                yield FilterBar(noun="mounts", id="mounts-filter")
                yield MountsTable()
            with TabPane("Config", id="tab-config"):
                yield ConfigTable()

    @property
    def sandbox_list(self) -> SandboxList:
        return self.query_one(SandboxList)

    def selected(self) -> sbc.SandboxRow | None:
        return self.sandbox_list.selected()

    def on_tabbed_content_tab_activated(self, event: TabbedContent.TabActivated) -> None:
        # Clear the Network Log unread badge when it becomes the active tab.
        # event.pane is the TabPane (id "tab-netlog"); event.tab is its tab
        # button, whose id is "--content-tab-tab-netlog".
        pane_id = getattr(event.pane, "id", None)
        if pane_id == "tab-netlog":
            try:
                self.query_one(NetworkLog).mark_viewed()
            except Exception:
                pass
        if pane_id == "tab-rules":
            self.sync_right_panes()
        # A sub-tab change should refresh the bottom contextual keybar.
        try:
            self.app._update_keybar_for_focus()
        except Exception:
            pass

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        # Only react to the sandbox table — the rules/mounts tables highlighting
        # would otherwise re-trigger set_project → render → move_cursor → another
        # RowHighlighted and freeze the UI.
        if event.data_table.id != "sandbox-table":
            return
        self.sync_right_panes()

    def sync_right_panes(self) -> None:
        row = self.selected()
        pid = row.profile.id if row else ""
        try:
            self.query_one(NetworkLog).set_project(pid)
        except Exception:
            pass
        try:
            self.query_one(NetworkRules).set_project(pid)
        except Exception:
            pass
        try:
            self.query_one(MountsTable).set_profile(pid)
        except Exception:
            pass
        try:
            self.query_one(ConfigTable).set_profile(pid)
        except Exception:
            pass
