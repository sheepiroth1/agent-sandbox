"""Network Rules (global) top tab — baseline editor.

M1: placeholder. M4 implements the full baseline editor.
"""
from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.widgets import Static


class GlobalRulesScreen(VerticalScroll):
    DEFAULT_CSS = "GlobalRulesScreen { padding: 1 2; }"

    def compose(self) -> ComposeResult:
        yield Static("[dim]Network Rules (global) — baseline allowlist editor (M4)[/dim]")
