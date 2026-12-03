"""Main layout: sandbox list (left) + right sub-tabs (Network Log default).

Loads sandbox profiles from the cache, renders a STATUS/PROJECT/HARNESS table,
and exposes the selected row for the app's key actions (start/stop/exec/info/
new). Arrow keys at a table edge hand focus to a neighbour via
NavigableDataTable callbacks.
"""
from __future__ import annotations

import textwrap

from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import DataTable, Static, TabbedContent, TabPane

from ..controllers import sandbox as sbc
from ..widgets.navigable_table import NavigableDataTable
from .mounts import MountsTable
from .network_log import NetworkLog
from .network_rule_per_project import NetworkRules

# Status word markup for the STATUS column.
_STATUS_MARKUP = {
    sbc.RUNNING: "[green]running[/green]",
    sbc.CREATING: "[yellow]creating[/yellow]",
    sbc.STOPPED: "[red]stopped[/red]",
    sbc.NONE: "[red]stopped[/red]",
}


def _status_cell(row: sbc.SandboxRow) -> str:
    """Coloured status word for the STATUS column."""
    return _STATUS_MARKUP.get(row.status, "[red]stopped[/red]")


def _wrap_lines(text: str, width: int) -> list[str]:
    """Wrap `text` to `width` columns, returning the list of lines. Breaks at
    spaces/hyphens, hard-breaks over-long tokens."""
    if not text:
        return [""]
    lines = textwrap.wrap(str(text), width=width,
                          break_long_words=True, break_on_hyphens=True)
    return lines if lines else [""]


def _wrap(text: str, width: int) -> str:
    """Wrap `text` to `width` columns, joining lines with `\n` so the DataTable
    row grows to fit instead of truncating."""
    return "\n".join(_wrap_lines(text, width))


# Capped column widths — content wraps (newline) instead of being cut off.
_STATUS_W = 10
_PROJECT_W = 24
_HARNESS_W = 12


def _row_height(row: sbc.SandboxRow) -> int:
    """Row height = the most wrapped lines among PROJECT/HARNESS (≥1). The
    DataTable does not auto-grow row height for `\n`, so this must be passed to
    `add_row(height=...)` or only the first line shows."""
    return max(
        len(_wrap_lines(row.profile.project_name, _PROJECT_W)),
        len(_wrap_lines(row.profile.harness, _HARNESS_W)),
        1,
    )


def _row_cells(row: sbc.SandboxRow) -> tuple[str, str, str]:
    """(STATUS, PROJECT, HARNESS) cells for one sandbox row; PROJECT/HARNESS are
    wrapped to their column width so nothing is truncated."""
    return (_status_cell(row),
            _wrap(row.profile.project_name, _PROJECT_W),
            _wrap(row.profile.harness, _HARNESS_W))


class SandboxList(VerticalScroll):
    """Left panel: sandbox status table.

    enter on a row selects it → the app's action_start runs (the DataTable
    consumes `enter` before the App binding, so selection is the route in).
    """

    DEFAULT_CSS = """
    SandboxList { width: 50; border: round $primary; padding: 0 1; }
    SandboxList #sandbox-table { height: 1fr; }
    """

    def compose(self) -> ComposeResult:
        table = NavigableDataTable(
            id="sandbox-table",
            cursor_type="row",
            on_up=lambda: self.app._focus_top_tabs(),
            on_right=lambda: self.app._focus_right_pane(),
        )
        table.add_column("STATUS", width=_STATUS_W)
        table.add_column("PROJECT", width=_PROJECT_W)
        table.add_column("HARNESS", width=_HARNESS_W)
        yield table

    def on_mount(self) -> None:
        self.refresh_rows()

    def refresh_rows(self) -> None:
        table = self.query_one("#sandbox-table", DataTable)
        table.clear()
        self._rows = sbc.list_rows()
        if not self._rows:
            table.add_row("", "[dim]no sandboxes — press n[/dim]", "")
            self._rows = []
            return
        for r in self._rows:
            table.add_row(*_row_cells(r), height=_row_height(r))

    def selected(self) -> sbc.SandboxRow | None:
        table = self.query_one("#sandbox-table", DataTable)
        if not getattr(self, "_rows", None):
            return None
        idx = table.cursor_row
        if idx is None or idx < 0 or idx >= len(self._rows):
            return None
        return self._rows[idx]

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        # `enter` on a sandbox row → start (the App `enter` binding is consumed
        # by the DataTable's row-select; this is the route that actually fires).
        try:
            self.app.action_start()
        except Exception:
            pass


class RightPane(TabbedContent):
    """Right pane: Network Log / Network Rules / Mounts sub-tabs.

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
        try:
            from textual.widgets._tabbed_content import ContentTabs
            tabs = self.query_one(ContentTabs)
        except Exception:
            return
        orig_prev = type(tabs).action_previous_tab

        def previous_tab(_tabs=tabs):
            # `self` is the RightPane (TabbedContent); its `active` is the TabPane
            # id (e.g. "tab-netlog"), unlike `_tabs.active` (an internal id).
            if self.active == self._FIRST_TAB:
                # Leftmost: LEFT exits to the sandbox table.
                try:
                    self.app._focus_table()
                except Exception:
                    pass
            else:
                orig_prev(_tabs)

        tabs.action_previous_tab = previous_tab


class MainLayout(Horizontal):
    """The Sandboxes top-tab content: SandboxList | RightPane."""

    DEFAULT_CSS = """
    MainLayout { height: 1fr; }
    MainLayout > VerticalScroll { width: 50; }
    MainLayout > TabbedContent { width: 1fr; }
    #nl-header { height: 1; color: grey; }
    #nl-table { height: 1fr; }
    """

    def compose(self) -> ComposeResult:
        yield SandboxList()
        with RightPane():
            with TabPane("Network Log", id="tab-netlog"):
                yield Static("Network Log", id="nl-header")
                yield NetworkLog()
            with TabPane("Network Rules", id="tab-rules"):
                yield Static("Network Rules — merged baseline ∪ project", id="rules-header")
                yield NetworkRules()
            with TabPane("Mounts", id="tab-mounts"):
                yield Static("Mounts — container bind mounts + symlinks", id="mounts-header")
                yield MountsTable()

    @property
    def sandbox_list(self) -> SandboxList:
        return self.query_one(SandboxList)

    def selected(self) -> sbc.SandboxRow | None:
        return self.sandbox_list.selected()

    def on_tabbed_content_tab_activated(self, event: TabbedContent.TabActivated) -> None:
        # Clear the Network Log unread badge when it becomes the active tab.
        if event.tab and getattr(event.tab, "id", None) == "tab-netlog":
            try:
                self.query_one(NetworkLog).mark_viewed()
            except Exception:
                pass
        if event.tab and getattr(event.tab, "id", None) == "tab-rules":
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
            self.query_one(NetworkRules).set_project(pid)
        except Exception:
            pass
        try:
            self.query_one(MountsTable).set_profile(pid)
        except Exception:
            pass
