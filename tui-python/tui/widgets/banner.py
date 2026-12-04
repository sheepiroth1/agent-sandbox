"""Persistent inline banner for disallowed / redirect actions.

Toasts are for brief, fire-and-forget confirmations ("rule created"). When the
user tries something that isn't allowed *here* (e.g. editing a baseline rule
from a project's rules), a banner appears directly above the table instead, says
why, and offers a key that takes them to the right place:

     Baseline rules are edited in Network Rules (Global).   o:open it there

It stays until the user acts on it, presses esc, moves the cursor, or leaves
the table. The App routes the action keys (see App.on_key / action_back).
"""
from __future__ import annotations

from typing import Callable

from rich.markup import escape
from textual.widgets import Static


class InlineBanner(Static):
    DEFAULT_CSS = """
    InlineBanner {
        display: none; height: auto; padding: 0 1;
        background: $primary 20%; color: $text;
        border-left: thick $warning;
    }
    InlineBanner.-active { display: block; }
    InlineBanner.-error { background: $error 20%; border-left: thick $error; }
    """

    def __init__(self, **kw) -> None:
        super().__init__("", **kw)
        self._actions: dict[str, Callable[[], None]] = {}
        self.owner = None  # the widget the banner is about (its table)
        self.sticky = False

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
        hints = "  ".join(f"[b]{escape(k)}[/b]:{escape(label)}" for k, label, _ in actions)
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
