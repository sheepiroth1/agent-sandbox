"""The message line: errors (red) and warnings (yellow), full width, just
above the bottom keybar on every tab.

Toasts are only for brief, fire-and-forget confirmations ("rule created").
Errors, warnings and "not allowed here" redirects go to this line instead,
with any keys that act on them:

     Baseline rules are edited in Network Rules (Global).   o:open it there

It stays until the user acts on it, presses esc, moves the cursor in the
table it's about, or leaves that table. A *sticky* message (a broken rules
file) only goes when it's fixed, deleted or esc'd; while its table isn't on
screen (another tab) it's hidden, and it's back when the table is. The App
routes the action keys (see App.on_key / action_back) and turns
``notify(severity="error"|"warning")`` into this line.
"""
from __future__ import annotations

from typing import Callable

from rich.markup import escape
from textual.widgets import Static


class InlineBanner(Static):
    DEFAULT_CSS = """
    InlineBanner {
        display: none; height: auto; padding: 0 1;
        background: $warning 15%; color: $text;
        border-left: thick $warning;
    }
    InlineBanner.-active { display: block; }
    InlineBanner.-active.-away { display: none; }
    InlineBanner.-error { background: $error 20%; border-left: thick $error; }
    """

    def __init__(self, **kw) -> None:
        super().__init__("", **kw)
        self._actions: dict[str, Callable[[], None]] = {}
        self.owner = None  # the widget the banner is about (its table)
        self.sticky = False
        self.tag = None    # what it's about, e.g. "#rules-banner" (a broken rules file)

    @property
    def active(self) -> bool:
        return self.has_class("-active")

    def show(self, message: str, actions: list[tuple[str, str, Callable[[], None]]] = (),
             owner=None, error: bool = False) -> None:
        """``message`` may contain markup; actions are (key, label, callback).
        ``error`` = a failed operation (red) rather than a redirect."""
        self.set_class(error, "-error")
        self._actions = {k: cb for k, _, cb in actions}
        self.owner = owner
        from .form import actions_markup
        hints = actions_markup([(k, label) for k, label, _ in actions])
        self.update(message + (f"    {hints}" if hints else ""))
        self.add_class("-active")
        try:
            self.app._active_banner = self
        except Exception:
            pass

    def hide(self) -> None:
        self.remove_class("-active")
        self._actions = {}
        self.owner = None
        self.sticky = False
        self.tag = None
        self.remove_class("-away")
        try:
            if self.app._active_banner is self:
                self.app._active_banner = None
        except Exception:
            pass

    def handle_key(self, key: str) -> bool:
        cb = self._actions.get(key)
        if cb is None:
            return False
        self.hide()
        cb()
        return True
