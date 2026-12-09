"""Bottom hint bar: left-aligned action lines.

Line 1 = contextual actions for the focused tab/panel (swapped via
``set_left``). Line 2 = the always-available global commands. There is NO
input line here — ``/``, ``:``, ``?`` pop up overlays (``screens/overlays.py``).
A line too long for the terminal continues on the next line, breaking only
between entries (``form.ActionBar``), so ``key: action`` is never split.
"""
from __future__ import annotations

import re

from textual.app import ComposeResult
from textual.containers import Vertical

from .form import ActionBar

# Global commands, shown below the per-tab actions (no ?:help — the `?` key
# still opens the help overlay, it just isn't advertised in the bar).
_COMMON = "ctrl-c:exit  /:search  f5:refresh  g:gateway  S:settings  esc:back"


def pairs(text: str) -> list[tuple[str, str]]:
    """`c:create  e:edit` (entries 2+ spaces apart) -> [("c", "create"), ("e", "edit")]."""
    out = []
    for entry in re.split(r" {2,}", (text or "").strip()):
        if entry:
            k, _, v = entry.partition(":")
            out.append((k, v))
    return out


def bar(text: str, width: int | None = None) -> str:
    """`c:create  e:edit` -> the standard action-bar markup
    (form.actions_markup): `c: create • e: edit`, keys bold."""
    from .form import actions_markup
    return actions_markup(pairs(text), width)


class KeyBar(Vertical):
    """Per-tab actions (line 1) above the global commands (line 2)."""

    DEFAULT_CSS = """
    KeyBar { height: auto; dock: bottom; }
    KeyBar #kb-left   { height: auto; min-height: 1; }
    KeyBar #kb-common { height: auto; }
    """

    def compose(self) -> ComposeResult:
        yield ActionBar(id="kb-left")
        yield ActionBar(*pairs(_COMMON), id="kb-common")

    def repaint(self) -> None:
        """Re-colour both lines (after a theme switch)."""
        for line in self.query(ActionBar):
            line._reflow()

    def set_left(self, text: str) -> None:
        """Set the contextual (per-tab) line."""
        self._left = text
        try:
            self.query_one("#kb-left", ActionBar).set_pairs(*pairs(text))
        except Exception:
            pass
