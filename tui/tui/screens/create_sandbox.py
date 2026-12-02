"""Create Sandbox page.

M2: stub (pushed by `n`). M7 implements the full form.
"""
from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Static


class CreateSandboxScreen(ModalScreen):
    DEFAULT_CSS = "CreateSandboxScreen VerticalScroll { width: 60; height: auto; border: round $primary; padding: 1 2; }"

    def compose(self) -> ComposeResult:
        with VerticalScroll() as v:
            v.border_title = "create sandbox"
            yield Static("[dim]new sandbox form — implemented in M7[/dim]")
            yield Static("[dim]esc: back[/dim]")

    def on_key(self, event) -> None:
        if event.key == "escape":
            self.app.pop_screen()
