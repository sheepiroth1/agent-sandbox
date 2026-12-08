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
        self._message = message
        self._pairs = [(k, label) for k, label, _ in actions]
        self._layout()
        self.add_class("-active")
        try:
            self.app._active_banner = self
        except Exception:
            pass

    _message = ""
    _pairs: list = []
    _GAP = "    "

    def _layout(self) -> None:
        """The message, then its keys on the same line if they fit, else on
        the next line(s), breaking only between entries."""
        from rich.cells import cell_len
        from rich.text import Text
        from .form import actions_markup
        hints = actions_markup(self._pairs)
        if not hints:
            self.update(self._message)
            return
        width = self.content_region.width
        message_w = max((cell_len(ln) for ln in Text.from_markup(self._message).plain.split("\n")),
                        default=0)
        hints_w = cell_len(Text.from_markup(hints).plain)
        if not width or message_w + len(self._GAP) + hints_w <= width:
            self.update(self._message + self._GAP + hints)
        else:
            self.update(self._message + "\n" + actions_markup(self._pairs, width))

    def on_resize(self, event) -> None:
        if self.active:
            self._layout()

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
