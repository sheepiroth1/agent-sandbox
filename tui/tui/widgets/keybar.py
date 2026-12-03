"""Bottom hint bar: contextual left + common right.

A single line docked at the bottom. The LEFT segment swaps per active
tab/focus (via ``set_left``); the RIGHT segment is a fixed common string
of always-available actions. There is NO input line here — ``/``, ``:``,
``?`` pop up overlays (see ``screens/overlays.py``).
"""
from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Static

# Fixed common hints always shown on the far right (no ?:help — the `?` key
# still opens the help overlay, it just isn't advertised in the bar).
_COMMON = "ctrl-c:exit  /:search  ::cmd  esc:back"


class KeyBar(Horizontal):
    """One line of key hints: contextual left, common right."""

    DEFAULT_CSS = """
    KeyBar { height: 1; dock: bottom; }
    KeyBar #kb-left  { width: 1fr; }
    KeyBar #kb-right { width: auto; color: grey; }
    """

    def compose(self) -> ComposeResult:
        yield Static("", id="kb-left")
        yield Static(_COMMON, id="kb-right")

    def set_left(self, text: str) -> None:
        """Set the contextual (left) segment."""
        try:
            self.query_one("#kb-left", Static).update(text or "")
        except Exception:
            pass
