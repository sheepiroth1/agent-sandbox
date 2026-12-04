"""Text input with ghost text and an optional dropdown — one behaviour for
every such field (project folder, rule category, IP prefix, ...).

    Category                  web█site                  <- ghost text (faded)
                              ╭───────────────────╮
                              │ website           │     <- dropdown (overlay:
                              │ webhooks          │        draws over the rows
                              ╰───────────────────╯        below, nothing moves)

Ghost text = the faded completion after the cursor (from the suggester), or,
in an empty field whose placeholder is a real value (``fill=``), that value.

Tab (two steps):
  1. ghost text showing, or the dropdown open -> accept it (ghost text, else
     the dropdown's first option), close the dropdown, stay in the field;
  2. nothing to accept -> move to the next field.
Shift+Tab always moves to the previous field (never accepts).

suppress_ghost: backspace / delete set it (ghost hidden, dropdown closed, so
tab right after erasing moves on instead of refilling); tab / shift+tab leave
it; any other key (typing, ←/→, home/end, ...) clears it.

Focus from another field selects the whole value (typing replaces it); while
the whole value is selected the dropdown stays closed. Once the selection is
gone (home, ←/→, typing) the dropdown shows the matches — only those that
start with what's typed. ↓ in the field shows the list (every option when the
field is empty), a second ↓ enters it; ↑/↓ move in it, ↑ on the first option
goes back; space or tab picks (back in the field, cursor at the end); esc
closes it. enter never
picks — the popup closes the list and submits (widgets/popup.py).
"""
from __future__ import annotations

from typing import Callable

from rich.markup import escape
from textual import events
from textual._widget_navigation import find_next_enabled_no_wrap
from textual.binding import Binding
from textual.widgets import Input, OptionList
from textual.widgets.input import Selection
from textual.widgets.option_list import Option

MAX_OPTIONS = 8

# candidates(value) -> [(label shown, value filled in)]
Candidates = Callable[[str], list[tuple[str, str]]]


class AssistDropdown(OptionList):
    """The field's matches; an overlay directly under it."""

    BINDINGS = [Binding("space", "select", "pick", show=False),
                Binding("tab", "select", "pick", show=False, priority=True)]
    DEFAULT_CSS = """
    AssistDropdown {
        display: none; overlay: screen; constrain: none inside;
        width: 1fr; height: auto; max-height: 10;
        border: round $accent; background: $panel; padding: 0;
    }
    AssistDropdown.-open { display: block; }
    """

    def __init__(self, owner: "AssistInput", **kw) -> None:
        super().__init__(**kw)
        self.owner = owner
        self._fills: dict[str, str] = {}

    @property
    def is_open(self) -> bool:
        return self.has_class("-open")

    def show_options(self, items: list[tuple[str, str]], more: int = 0) -> None:
        self.clear_options()
        self._fills = {}
        for i, (label, fill) in enumerate(items):
            oid = f"o{i}"
            self._fills[oid] = fill
            self.add_option(Option(escape(label), id=oid))
        if more:
            self.add_option(Option(f"[dim]… {more} more — keep typing[/dim]", disabled=True))
        self.add_class("-open")

    # ↑/↓ stop at the ends (OptionList wraps by default); ↑ on the first
    # option goes back to the field (_on_key).
    def action_cursor_down(self) -> None:
        nxt = find_next_enabled_no_wrap(self.options, self.highlighted, 1)
        if nxt is not None:
            self.highlighted = nxt

    def action_cursor_up(self) -> None:
        nxt = find_next_enabled_no_wrap(self.options, self.highlighted, -1)
        if nxt is not None:
            self.highlighted = nxt

    def first_fill(self) -> str | None:
        return self._fills.get("o0")

    def close(self) -> None:
        self.remove_class("-open")

    def close_dropdown(self) -> bool:
        """esc / enter inside the list: close it (it stays closed until the
        next key), back to the field."""
        self.close()
        self.owner._accepted = True
        self.owner._shown_by_key = False
        self.owner.focus_back()
        return True

    async def _on_key(self, event: events.Key) -> None:
        if event.key == "up" and (self.highlighted or 0) == 0:
            event.stop(); event.prevent_default()
            self.owner.focus_back()
            return
        await super()._on_key(event)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        fill = self._fills.get(event.option.id or "")
        if fill is not None:
            self.close()
            self.owner.accept(fill)


class AssistInput(Input):
    """See the module docstring. ``fill``: what tab puts into the empty field
    (its placeholder is that value). ``candidates``: dropdown matches; the
    dropdown itself is ``self.dropdown`` — yield it right after the field's
    row (see :func:`form.assist_row`)."""

    # Class defaults: Input.__init__ already fires watchers (selection) before
    # our __init__ body has set these.
    dropdown: AssistDropdown | None = None
    _fill: str | None = None
    _candidates: Candidates | None = None
    suppress_ghost = False
    _accepted = False
    _shown_by_key = False     # opened with ↓: stays open while the selection / suppress say closed
    _refocus = False

    def __init__(self, value: str = "", *, fill: str | None = None,
                 candidates: Candidates | None = None, **kw) -> None:
        super().__init__(value, **kw)
        self._fill = fill
        self._candidates = candidates
        self._placeholder = self.placeholder
        self.suppress_ghost = False
        self._accepted = False    # just accepted: dropdown stays closed until the next key
        self._refocus = False     # focus coming back from our own dropdown: keep the cursor
        self.dropdown = AssistDropdown(self) if candidates is not None else None

    # ---- ghost text ----
    def ghost(self) -> str | None:
        """The value tab would accept, or None."""
        if self.suppress_ghost:
            return None
        if not self.value:
            return self._fill or None
        sel = self.selection
        if not sel.is_empty and abs(sel.end - sel.start) == len(self.value):
            return None   # whole value selected (just focused): tab moves on
        s = self._suggestion
        if s and len(s) > len(self.value) and s.startswith(self.value) and self.cursor_at_end:
            return s
        return None

    def _set_suppress(self, on: bool) -> None:
        if on == self.suppress_ghost:
            return
        self.suppress_ghost = on
        if on:
            self._suggestion = ""
            if self._fill:
                self.placeholder = ""
            if self.dropdown is not None:
                self.dropdown.close()
        else:
            self.placeholder = self._placeholder
            if self.suggester and self.value:
                self.run_worker(self.suggester._get_suggestion(self, self.value))

    # NOTE Textual runs a handler of every class in the MRO (most derived
    # first) until one calls prevent_default — so these never call super():
    # Input's own handler runs right after.
    def on_suggestion_ready(self, event) -> None:
        if self.suppress_ghost:
            event.prevent_default()      # Input's handler would show it

    def accept(self, value: str) -> None:
        """Fill `value`, cursor at the end, dropdown closed, focus here."""
        self._accepted = True
        self._shown_by_key = False
        self._accepted_value = value
        if self.dropdown is not None:
            self.dropdown.close()
        self.value = value
        self.cursor_position = len(value)
        if not self.has_focus:
            self.focus_back()

    def focus_back(self) -> None:
        self._refocus = True
        self.focus()

    # ---- dropdown ----
    def _live(self) -> bool:
        """Still on a screen (deferred callbacks can run after the popup closed)."""
        try:
            return self.is_mounted and self.screen is not None
        except Exception:        # NoScreen
            return False

    def sync_dropdown(self) -> None:
        dd = self.dropdown
        if dd is None or not self._live():
            return               # e.g. the popup closed before this ran
        if not self.has_focus and self.screen.focused is not dd:
            dd.close()
            return
        sel = self.selection
        whole = self.value and not sel.is_empty and abs(sel.end - sel.start) == len(self.value)
        # Without ↓, an empty field shows nothing (↓ shows the full list).
        if not self._shown_by_key and (self.suppress_ghost or self._accepted or whole
                                       or not self.value):
            dd.close()
            return
        items = [(label, fill) for label, fill in self._candidates(self.value) if fill != self.value]
        if not items:
            self._shown_by_key = False
            dd.close()
            return
        dd.show_options(items[:MAX_OPTIONS], max(0, len(items) - MAX_OPTIONS))

    def close_dropdown(self) -> bool:
        """esc / enter in the field: close the list (it stays closed until the
        next key)."""
        if self.dropdown is not None and self.dropdown.is_open:
            self._accepted = True
            self._shown_by_key = False
            self.dropdown.close()
            return True
        return False

    # ---- events ----
    def on_focus(self, event: events.Focus) -> None:
        # Runs before Input's handler (which selects all if select_on_focus).
        refocus, self._refocus = self._refocus, False
        if refocus:
            # Back from the dropdown: no select-all, cursor where it was.
            keep = self.select_on_focus
            self.select_on_focus = False

            def restore():
                self.select_on_focus = keep
            self.call_after_refresh(restore)
        else:
            self._accepted = False
        self.call_after_refresh(self.sync_dropdown)

    def on_blur(self, event: events.Blur) -> None:
        def check():
            if self.dropdown is not None and self._live() \
                    and self.screen.focused is not self.dropdown:
                self.dropdown.close()
        self.call_after_refresh(check)

    def watch_selection(self, old, new) -> None:
        # ←/→/home/end are bindings: they run after _on_key, so the dropdown
        # follows the selection itself (whole value selected -> closed).
        if self.dropdown is not None and self.is_mounted:
            self.call_after_refresh(self.sync_dropdown)

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input is self:
            if event.value != getattr(self, "_accepted_value", None):
                self._accepted = False   # changed by something else than accept()
            self.call_after_refresh(self.sync_dropdown)

    async def _on_key(self, event: events.Key) -> None:
        key = event.key
        if key == "tab":
            g = self.ghost()
            if g is None and self.dropdown is not None and self.dropdown.is_open:
                g = self.dropdown.first_fill()
            if g is not None:
                event.stop(); event.prevent_default()
                self.accept(g)
                return
            return                       # nothing to accept: focus moves on
        if key in ("shift+tab", "enter", "escape"):
            # enter / esc belong to the popup (blocked-while-open / close the
            # list): they mustn't change the list state on the way there.
            return
        if key == "down" and self.dropdown is not None:
            event.stop(); event.prevent_default()
            if self.dropdown.is_open:    # second ↓: into the list
                self.dropdown.highlighted = 0
                self.dropdown.focus()
            else:                        # first ↓: show the list (all if empty)
                self._shown_by_key = True
                self.sync_dropdown()
            return
        if key in ("up", "down"):
            return                       # ↑ in the field / no dropdown: nothing
        self._shown_by_key = False
        self._accepted = False
        self._set_suppress(key in ("backspace", "delete"))
        # Input's _on_key (typing) runs after this; ←/→/home/end are bindings.
        self.call_after_refresh(self.sync_dropdown)


def prefix_candidates(names: Callable[[], list[str]]) -> Candidates:
    """Dropdown matches = only the names starting with what's typed (case-
    insensitive); everything when the field is empty."""
    def cands(value: str) -> list[tuple[str, str]]:
        v = value.lower()
        return [(n, n) for n in names() if n.lower().startswith(v)]
    return cands
