"""Sandbox info screen — read-only detail page for the selected sandbox."""
from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Static


class SandboxInfoScreen(ModalScreen):
    DEFAULT_CSS = """
    SandboxInfoScreen { align: center middle; }
    SandboxInfoScreen VerticalScroll {
        width: 64; height: auto; max-height: 80%; border: round $primary; padding: 1 2;
    }
    """

    def __init__(self, info: dict) -> None:
        super().__init__()
        self._info = info

    def compose(self) -> ComposeResult:
        with VerticalScroll() as v:
            v.border_title = "info"
            prof = self._info.get("profile")
            yield Static(f"project     {prof.project_path if prof else '-'}")
            yield Static(f"harness     {prof.harness if prof else '-'}")
            yield Static(f"container   {self._info.get('container') or '-'}")
            yield Static(f"status      {self._info.get('status') or '-'}")
            yield Static(f"image       {self._info.get('image') or '-'}")
            yield Static(f"network     {self._info.get('net') or '-'}")
            yield Static(f"last started {prof.last_started if prof else '-'}")
            yield Static("")
            yield Static("[dim]esc: back[/dim]")

    def on_key(self, event) -> None:
        if event.key == "escape":
            self.app.pop_screen()
