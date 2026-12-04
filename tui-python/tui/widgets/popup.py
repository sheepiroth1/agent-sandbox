"""Base class for every popup (forms, search, help, confirm, info, sort, gateway).

- `esc` closes the popup and returns to exactly the tab + widget that had focus
  before it opened. It's a *priority* binding, so the key is consumed here —
  otherwise the same keypress also reaches the App's `esc:back` (which moves
  focus to the tab bar). An open dropdown / suggestion list closes first.
- `↑`/`↓` move between form rows (`.row`), even when nothing is focused yet;
  widgets that use the arrows themselves (open lists, logs) keep them.
- `enter` only ever confirms: it calls :meth:`submit` (forms override it).
  Inside an open dropdown it does NOT pick the highlighted option — the list
  closes unchanged and the form submits. Picking is space (and tab in the
  folder list).
- Errors: :meth:`show_error` puts a red box directly under the bad field, on
  top of the rows below, and marks that row's label red — nothing moves.

Content goes in a non-focusable container with class ``popup-box`` (see
``widgets/form.py``) so tab cycles only through the fields.
"""
from __future__ import annotations

from textual.binding import Binding
from textual.screen import ModalScreen
from textual.widgets import Checkbox, Input, Select
from textual.widgets._select import SelectOverlay

from .form import FORM_CSS, FieldError


class Popup(ModalScreen):
    DEFAULT_CSS = "Popup { align: center middle; }\n" + FORM_CSS
    BINDINGS = [Binding("escape", "close_popup", "close", show=False, priority=True)]

    # ↑/↓ = row navigation. Popups whose content uses ↑/↓ (lists, logs) set
    # FIELD_NAV = False.
    FIELD_NAV = True

    def on_mount(self) -> None:
        # Inside the box, last, as an overlay: it takes no space in the layout
        # (so nothing moves) and is shifted onto the bad field when shown.
        boxes = self.query(".popup-box")
        (boxes.first() if boxes else self).mount(FieldError(id="field-error"))
        self._err_field = None

    # ---- errors (anchored under the field) ----
    def _row_of(self, w):
        for node in ([w, *w.ancestors] if w is not None else []):
            if node.has_class("row"):
                return node
        return None

    def _field_of(self, w):
        """The field container a focused widget belongs to (IPv4Field for its
        boxes, else the widget)."""
        row = self._row_of(w)
        node = w
        while node is not None and node.parent is not row and node.parent is not None:
            node = node.parent
        return node if row is not None else w

    def show_error(self, msg: str, field=None) -> None:
        """Show `msg` under `field` (default: the focused field) and focus it."""
        field = field or self.focused
        if field is None:
            return
        anchor = self._field_of(field)
        row = self._row_of(anchor)
        for r in self.query(".row.-error"):
            r.remove_class("-error")
        if row is not None:
            row.add_class("-error")
        self._err_field = anchor
        if self.focused is None or self._field_of(self.focused) is not anchor:
            focus_first = getattr(anchor, "focus_first", None)
            (focus_first or anchor.focus)()

        fe = self.query_one(FieldError)

        def place():
            # As an overlay it takes no space: its natural spot is the box's
            # content bottom-left (after the last row). Shift it from there
            # to directly under the field.
            reg = anchor.region
            box = fe.parent.content_region if fe.parent is not self else self.region
            nat_x, nat_y = box.x, box.y + box.height
            fe.show(msg, reg.x - nat_x, reg.y + reg.height - nat_y, reg.width)
        self.call_after_refresh(place)

    def clear_error(self) -> None:
        for r in self.query(".row.-error"):
            r.remove_class("-error")
        self._err_field = None
        try:
            self.query_one(FieldError).hide()
        except Exception:
            pass

    def on_descendant_focus(self, event) -> None:
        # The box belongs to its field: moving to another row hides it (it
        # would cover that row); the row's label stays red until it's fixed.
        if self._err_field is not None and self._field_of(self.focused) is not self._err_field:
            try:
                self.query_one(FieldError).hide()
            except Exception:
                pass

    def on_input_changed(self, event) -> None:
        if self._err_field is not None:
            self.clear_error()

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
            event.stop(); event.prevent_default()
            if isinstance(f, SelectOverlay):
                select = f.parent
                f.action_dismiss()       # close, keep the current value
                if select is not None:
                    select.focus()
            else:
                close = getattr(f, "close_dropdown", None)
                if callable(close):
                    close()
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
