"""Main layout: sandbox list (left) + right sub-tabs (Network Log default).

M1: shell only — empty sandbox list, placeholder right panes. Later milestones
populate the data and behavior.
"""
from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import DataTable, Static, TabbedContent, TabPane


class SandboxList(VerticalScroll):
    """Left [Sandbox] panel: status table + action row + new-sandbox button."""

    DEFAULT_CSS = """
    SandboxList { width: 1fr; max-width: 42; border: round $primary; padding: 0 1; }
    SandboxList DataTable { height: 1fr; }
    SandboxList #actions { height: 1; }
    SandboxList #legend { color: $text-muted; }
    """

    def compose(self) -> ComposeResult:
        yield Static("[b]Sandbox[/b]", id="sb-title")
        table = DataTable(id="sandbox-table", cursor_type="row", zebra_stripes=False)
        table.add_column("STATUS", width=4)
        table.add_column("PROJECT", width=18)
        table.add_column("HARNESS", width=8)
        yield table
        yield Static("stop   exec   remove   info", id="actions")
        yield Static("+ New Sandbox  (n)", id="new-sb")
        yield Static("▶ run  ■ stop  ● create", id="legend")

    def add_sandbox(self, status: str, project: str, harness: str) -> None:
        table = self.query_one("#sandbox-table", DataTable)
        table.add_row(status, project, harness)


class RightPane(TabbedContent):
    """Right pane: Network Log / Network Rules / Mounts sub-tabs."""


class MainLayout(Horizontal):
    """The Sandboxes top-tab content: SandboxList | RightPane."""

    DEFAULT_CSS = """
    MainLayout { height: 1fr; }
    MainLayout > VerticalScroll { width: 1fr; max-width: 42; }
    MainLayout > TabbedContent { width: 2fr; }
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
