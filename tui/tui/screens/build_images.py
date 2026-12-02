"""Build & Images top tab.

M1: placeholder. M6 implements the image inventory + build/rebuild + log popup.
"""
from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.widgets import Static


class BuildImagesScreen(VerticalScroll):
    DEFAULT_CSS = "BuildImagesScreen { padding: 1 2; }"

    def compose(self) -> ComposeResult:
        yield Static("[dim]Build & Images — image inventory + build/rebuild (M6)[/dim]")
