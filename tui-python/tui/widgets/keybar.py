"""Bottom hint bar: two left-aligned lines.

Line 1 = contextual actions for the focused tab/panel (swapped via
``set_left``). Line 2 = the always-available global commands. There is NO
input line here — ``/``, ``:``, ``?`` pop up overlays (``screens/overlays.py``).
"""
from __future__ import annotations

import re

from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import Static

# Global commands, shown below the per-tab actions (no ?:help — the `?` key
# still opens the help overlay, it just isn't advertised in the bar).
_COMMON = "ctrl-c:exit  /:search  g:gateway  S:settings  esc:back"


def bar(text: str) -> str:
    """`c:create  e:edit` (entries 2+ spaces apart) -> the standard action-bar
    markup (form.actions_markup): `c: create • e: edit`, keys bold."""
    from .form import actions_markup
    pairs = []
    for entry in re.split(r" {2,}", (text or "").strip()):
        if entry:
            k, _, v = entry.partition(":")
            pairs.append((k, v))
    return actions_markup(pairs)


class KeyBar(Vertical):
    """Per-tab actions (line 1) above the global commands (line 2)."""

    DEFAULT_CSS = """
    KeyBar { height: 2; dock: bottom; }
    KeyBar #kb-left   { height: 1; }
    KeyBar #kb-common { height: 1; }
    """

    def compose(self) -> ComposeResult:
        yield Static("", id="kb-left")
        yield Static(bar(_COMMON), id="kb-common")

    def repaint(self) -> None:
        """Re-colour the global line (after a theme switch)."""
        self.query_one("#kb-common", Static).update(bar(_COMMON))

    def set_left(self, text: str) -> None:
        """Set the contextual (per-tab) line."""
        self._left = text
        try:
            self.query_one("#kb-left", Static).update(bar(text))
        except Exception:
            pass
