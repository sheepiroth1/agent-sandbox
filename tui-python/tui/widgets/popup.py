"""Base class for every popup (forms, search, help, confirm, info, sort, gateway).

- `esc` closes the popup and returns to exactly the tab + widget that had focus
  before it opened. It's a *priority* binding, so the key is consumed here —
  otherwise the same keypress also reaches the App's `esc:back` (which moves
  focus to the tab bar). An open dropdown / suggestion list closes first.
- `tab` / `shift+tab` move between fields. In a field with ghost text or an
  open dropdown, tab first accepts it (widgets/assist_input.py); shift+tab
  always moves back. `↑`/`↓` only move inside an open dropdown or a list —
  never between fields.
- `enter` only ever confirms: it calls :meth:`submit` (forms override it).
  While a combo box's list is open it does nothing at all — no pick, no
  submit — and a hint over the field says ``tab/space: select • esc: close
  list`` (gone on the next key). Picking is space or tab.
- Field messages (:meth:`show_field_message`) — one standard for errors and
  hints: a bordered box directly ABOVE the field, left-aligned with it and
  as wide as it, drawn over what's there; nothing moves. :meth:`show_error`
  = red ``error`` box + the row's label red; the open-list hint = yellow
  ``note`` box, gone on the next key.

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

    # Popups without form fields (lists, logs, confirm) set FIELD_NAV = False.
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

        self.show_field_message(anchor, msg, "error")

    def show_field_message(self, anchor, msg: str, kind: str = "error", markup: bool = False) -> None:
        """THE standard for every message about a field (errors and hints):
        a bordered box directly ABOVE the field, its left edge on the
        field's, as wide as the field (text wraps), drawn over whatever is
        there (it's gone on the next edit / key). Errors red (title
        ``error``), notes yellow (``note``). Above, not below: below is
        where a combo box's list opens."""
        fe = self.query_one(FieldError)

        def place():
            # The box is `position: absolute` inside the popup box: its offset
            # is from the box's content origin, so the spot is exact (no flow
            # position to guess). Height from the text (wrapped at the inner
            # width + the border), so it sits right on the first frame.
            import textwrap
            reg = anchor.region
            origin = fe.parent.content_region if fe.parent is not self else self.region
            width = max(24, reg.width)
            plain = msg
            if markup:
                from textual.content import Content
                plain = Content.from_markup(msg).plain
            height = len(textwrap.wrap(plain, width - 4) or [""]) + 2
            fe.show(msg, reg.x - origin.x, reg.y - height - origin.y, width, kind, markup=markup)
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
        if self._list_hint:               # focus moved (e.g. ↓ into the list)
            self._list_hint = False
            self.clear_error()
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
    # The norm for every combo box: enter does nothing while its dropdown /
    # selection list is open (the user may think enter picks the option and
    # submit by mistake); a hint over the field says how to pick, and goes on
    # the next key or focus change.
    BLOCK_ENTER_IN_LIST = True

    def _open_list(self, f):
        """The field whose list is open (focus in the list or in its field)."""
        if isinstance(f, SelectOverlay):
            return f.parent
        if getattr(f, "is_open", False):            # AssistDropdown
            return getattr(f, "owner", f)
        dd = getattr(f, "dropdown", None)            # AssistInput
        if dd is not None and dd.is_open:
            return f
        return None

    _list_hint = False

    def on_key(self, event) -> None:
        f = self.focused
        if self._list_hint:               # the "a list is open" hint: gone on the next key
            self._list_hint = False
            self.clear_error()
        if event.key == "enter" and type(self).submit is not Popup.submit:
            event.stop(); event.prevent_default()
            field = self._open_list(f) if self.BLOCK_ENTER_IN_LIST else None
            if field is not None:
                anchor = self._field_of(field)
                self._list_hint = True

                from .form import actions_markup
                self.show_field_message(
                    anchor, actions_markup([("tab/space", "select"), ("esc", "close list")]),
                    "note", markup=True)
                return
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
        # ↑/↓ never move between fields (tab / shift+tab do): they only move
        # inside an open dropdown or a list.
        if self.FIELD_NAV and f is None and event.key in ("tab", "down"):
            event.stop()
            self.move_row(0)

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
