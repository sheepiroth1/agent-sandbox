"""Main layout: sandbox list (left) + right sub-tabs (Network Log default).

Loads sandbox profiles from the cache, renders status glyphs, and exposes the
selected row for the app's key actions (start/stop/exec/info/new).
"""
from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import DataTable, Static, TabbedContent, TabPane

from ..controllers import sandbox as sbc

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
    SandboxList #actions { color: $text-muted; }
    SandboxList #legend { color: $text-muted; }
    SandboxList #new-sb { color: $accent; }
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
    """

    def compose(self) -> ComposeResult:
        yield SandboxList()
        with RightPane():
            with TabPane("Network Log", id="tab-netlog"):
                yield Static("[dim]network log — selected sandbox traffic appears here[/dim]", id="netlog-placeholder")
            with TabPane("Network Rules", id="tab-rules"):
                yield Static("[dim]network rules — merged baseline ∪ project[/dim]", id="rules-placeholder")
            with TabPane("Mounts", id="tab-mounts"):
                yield Static("[dim]mounts — container bind mounts + symlinks[/dim]", id="mounts-placeholder")

    @property
    def sandbox_list(self) -> SandboxList:
        return self.query_one(SandboxList)

    def selected(self) -> sbc.SandboxRow | None:
        return self.sandbox_list.selected()
