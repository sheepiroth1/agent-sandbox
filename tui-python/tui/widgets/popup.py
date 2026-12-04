"""Base class for every popup (forms, search, help, confirm, info, sort, gateway).

- `esc` closes the popup and returns to exactly the tab + widget that had focus
  before it opened. It's a *priority* binding, so the key is consumed here —
  otherwise the same keypress also reaches the App's `esc:back` (which moves
  focus to the tab bar). An open dropdown / suggestion list closes first.
- `↑`/`↓` move between form rows (`.row`), even when nothing is focused yet;
  widgets that use the arrows themselves (open lists, logs) keep them.
- `enter` calls :meth:`submit` (forms override it), except inside an open
  dropdown, where enter picks the option.

Content goes in a non-focusable container with class ``popup-box`` (see
``widgets/form.py``) so tab cycles only through the fields.
"""
from __future__ import annotations

from textual.binding import Binding
from textual.screen import ModalScreen
from textual.widgets import Checkbox, Input, Select
from textual.widgets._select import SelectOverlay

from .form import FORM_CSS


class Popup(ModalScreen):
    DEFAULT_CSS = "Popup { align: center middle; }\n" + FORM_CSS
    BINDINGS = [Binding("escape", "close_popup", "close", show=False, priority=True)]

    # ↑/↓ = row navigation. Popups whose content uses ↑/↓ (lists, logs) set
    # FIELD_NAV = False.
    FIELD_NAV = True

    def action_close_popup(self) -> None:
        f = self.focused
        if isinstance(f, SelectOverlay):
            f.action_dismiss()  # esc on an open dropdown just closes the list
            return
        close = getattr(f, "close_dropdown", None)
        if callable(close) and close():
            return
        self.on_escape()

    def on_escape(self) -> None:
        self.dismiss()

    def submit(self) -> None:
        """enter — forms override."""

    # ---- keys ----
    def on_key(self, event) -> None:
        f = self.focused
        if event.key == "enter" and type(self).submit is not Popup.submit:
            if isinstance(f, SelectOverlay) or getattr(f, "OWN_ENTER", False):
                return
            event.stop()
            self.submit()
            return
        if not self.FIELD_NAV or event.key not in ("up", "down"):
            return
        if f is not None and not isinstance(f, (Input, Checkbox, Select)):
            return  # e.g. an open list handles its own arrows
        if isinstance(f, SelectOverlay):
            return
        event.stop()
        self.move_row(-1 if event.key == "up" else 1)

    @staticmethod
    def _shown(w, row) -> bool:
        """Displayed (itself and every ancestor up to the row) — `focusable`
        alone doesn't account for `display: none` (e.g. the hidden entry
        field of the other rule type)."""
        node = w
        while node is not None and node is not row:
            if not node.display:
                return False
            node = node.parent
        return True

    def _targets(self, row) -> list:
        return [w for w in row.query("*") if w.focusable and self._shown(w, row)]

    def _rows(self):
        return [r for r in self.query(".row") if r.display and self._targets(r)]

    def move_row(self, delta: int) -> None:
        """Focus the first field of the previous/next row (the first row if
        nothing is focused yet)."""
        rows = self._rows()
        if not rows:
            return
        f = self.focused
        cur = None
        if f is not None:
            cur = next((i for i, r in enumerate(rows) if f is r or r in f.ancestors), None)
        nxt = 0 if cur is None else max(0, min(len(rows) - 1, cur + delta))
        targets = self._targets(rows[nxt])
        if targets:
            targets[0].focus()
