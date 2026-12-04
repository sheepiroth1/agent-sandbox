"""Base class for every popup (forms, overlays, confirm, info, sort).

`esc` closes the popup and returns to exactly the tab + widget that had focus
before it opened. The escape binding is a *priority* binding on the popup, so
the key is consumed here — otherwise the same keypress would also reach the
App's `esc:back` binding (which moves focus to the parent tab bar) right after
the popup closed.

Subclasses override :meth:`on_escape` for custom behaviour (e.g. cancel a
running build first). An open dropdown list (Select) is closed first.
"""
from __future__ import annotations

from textual.binding import Binding
from textual.screen import ModalScreen
from textual.widgets._select import SelectOverlay


class Popup(ModalScreen):
    BINDINGS = [Binding("escape", "close_popup", "close", show=False, priority=True)]

    def action_close_popup(self) -> None:
        f = self.focused
        if isinstance(f, SelectOverlay):
            f.action_dismiss()  # esc on an open dropdown just closes the list
            return
        self.on_escape()

    def on_escape(self) -> None:
        self.dismiss()

    # ↑/↓ move between fields in forms (Input/Checkbox/Select don't use them).
    # Popups whose content uses ↑/↓ (lists, logs) set FIELD_NAV = False.
    FIELD_NAV = True

    def on_key(self, event) -> None:
        if not self.FIELD_NAV or event.key not in ("up", "down"):
            return
        from textual.widgets import Checkbox, Input, Select
        f = self.focused
        if not isinstance(f, (Input, Checkbox, Select)) or isinstance(f, SelectOverlay):
            return
        event.stop()
        if event.key == "up":
            self.focus_previous()
        else:
            self.focus_next()
