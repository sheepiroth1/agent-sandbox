"""Main layout: sandbox list (left) + right sub-tabs (Network Log default).

Loads sandbox profiles from the cache, renders status glyphs, and exposes the
selected row for the app's key actions (start/stop/exec/info/new).
"""
from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import DataTable, Static, TabbedContent, TabPane

from ..controllers import sandbox as sbc
from .mounts import MountsTable
from .network_log import NetworkLog
from .network_rule_per_project import NetworkRules

# Status → colored glyph.
_GLYPH = {
    sbc.RUNNING: "[green]▶[/green]",
    sbc.STOPPED: "[red]■[/red]",
    sbc.CREATING: "[yellow]●[/yellow]",
    sbc.NONE: "[red]■[/red]",
}


class SandboxList(VerticalScroll):
    """Left [Sandbox] panel: status table + action row + new-sandbox hint."""

    DEFAULT_CSS = """
    SandboxList { width: 40; border: round $primary; padding: 0 1; }
    SandboxList #sandbox-table { height: 1fr; }
    SandboxList #actions { color: grey; }
    SandboxList #legend { color: grey; }
    SandboxList #new-sb { color: cyan; }
    """

    def compose(self) -> ComposeResult:
        yield Static("[b]Sandbox[/b]", id="sb-title")
        table = DataTable(id="sandbox-table", cursor_type="row")
        table.add_column("▶", width=3)
        table.add_column("PROJECT", width=20)
        table.add_column("HARN", width=6)
        yield table
        yield Static("stop   exec   remove   info", id="actions")
        yield Static("+ New Sandbox  (n)", id="new-sb")
        yield Static("▶ run  ■ stop  ● create", id="legend")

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
            table.add_row(_GLYPH.get(r.status, "■"), r.profile.project_name, r.profile.harness)

    def selected(self) -> sbc.SandboxRow | None:
        table = self.query_one("#sandbox-table", DataTable)
        if not getattr(self, "_rows", None):
            return None
        idx = table.cursor_row
        if idx is None or idx < 0 or idx >= len(self._rows):
            return None
        return self._rows[idx]


class RightPane(TabbedContent):
    """Right pane: Network Log / Network Rules / Mounts sub-tabs."""


class MainLayout(Horizontal):
    """The Sandboxes top-tab content: SandboxList | RightPane."""

    DEFAULT_CSS = """
    MainLayout { height: 1fr; }
    MainLayout > VerticalScroll { width: 40; }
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

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        # Sandbox selection changed -> scope the right panes.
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
