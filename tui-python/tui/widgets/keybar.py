"""Bottom hint bar: two left-aligned lines.

Line 1 = contextual actions for the focused tab/panel (swapped via
``set_left``). Line 2 = the always-available global commands. There is NO
input line here — ``/``, ``:``, ``?`` pop up overlays (``screens/overlays.py``).
"""
from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import Static

# Global commands, shown below the per-tab actions (no ?:help — the `?` key
# still opens the help overlay, it just isn't advertised in the bar).
_COMMON = "ctrl-c:exit  /:search  g:gateway  esc:back"


class KeyBar(Vertical):
    """Per-tab actions (line 1) above the global commands (line 2)."""

    DEFAULT_CSS = """
    KeyBar { height: 2; dock: bottom; }
    KeyBar #kb-left   { height: 1; }
    KeyBar #kb-common { height: 1; color: grey; }
    """

    def compose(self) -> ComposeResult:
        yield Static("", id="kb-left")
        yield Static(_COMMON, id="kb-common")

    def set_left(self, text: str) -> None:
        """Set the contextual (per-tab) line."""
        try:
            self.query_one("#kb-left", Static).update(text or "")
        except Exception:
            pass
