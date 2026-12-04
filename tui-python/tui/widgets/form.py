"""Shared building blocks so every popup looks and behaves the same.

Layout (all popups):

    ╭ title ──────────────────────────────────────────╮
    │ Label            field                          │   .row  (fixed label column)
    │ Label            field                          │
    │                  ╭──────────────────────────╮   │   FieldError: under the bad
    │ Label            │ not a directory: /x      │   │   field, ON TOP of the rows
    │                  ╰──────────────────────────╯   │   below — nothing moves
    │ enter:create  space:toggle                      │   ActionPanel (same style as
    ╰─────────────────────────────────────────────────╯    the main keybar)

Interaction (all popups, see widgets/popup.py): ↑/↓ move between rows, space
toggles a checkbox / opens a dropdown and selects in it, enter submits, esc
closes (an open dropdown first).
"""
from __future__ import annotations

import ipaddress

from rich.markup import escape
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.content import Content
from textual.widgets import Checkbox, Input, Label, Select, Static
from textual.widgets._select import SelectOverlay

LABEL_W = 26

FORM_CSS = f"""
.popup-box {{
    width: 80; height: auto; max-height: 90%;
    border: round $primary; padding: 1 2; background: $surface;
}}
.popup-box .row {{ height: 1; margin-bottom: 1; }}
.popup-box .label {{ width: {LABEL_W}; color: $text-muted; }}
.popup-box .row:focus-within > .label {{ color: $accent; text-style: bold; }}
.popup-box .row.-error > .label {{ color: $error; text-style: bold; }}
.popup-box .field {{ width: 1fr; }}
.popup-box Input.field {{ background: $boost; }}
.popup-box Input.field:focus {{ background: $panel; }}
.popup-box .value {{ width: 1fr; }}
"""


def row(label: str, *fields, id: str | None = None) -> Horizontal:
    """One aligned form row: fixed-width label + field(s)."""
    return Horizontal(Label(label, classes="label"), *fields, classes="row", id=id)


class FieldError(Static):
    """Form error anchored directly under the field that's wrong, drawn on top
    of the rows below (absolute + overlay), so nothing in the form moves when
    it appears or goes. One per popup (Popup mounts it); use
    ``Popup.show_error(msg, field)``. Plain text, no ✗/✓ glyphs.

        Entry                     [192.168.1.999         ]
                                  ╭──────────────────────────────╮
                                  │ not a valid IPv4 address      │  <- over the
                                  ╰──────────────────────────────╯     next rows
    """

    DEFAULT_CSS = """
    FieldError {
        overlay: screen; display: none;
        width: auto; min-width: 24; max-width: 72; height: auto;
        border: round $error; background: $surface; color: $error; padding: 0 1;
    }
    FieldError.-active { display: block; }
    """

    def show(self, msg: str, x: int, y: int, width: int) -> None:
        self.update(escape(msg))
        self.styles.min_width = max(24, width)
        self.styles.offset = (x, y)
        self.add_class("-active")

    def hide(self) -> None:
        self.remove_class("-active")


class ErrorPanel(Static):
    """Bordered error box; hidden while there is no error. Plain text — no
    ✗/✓ glyphs. Spaced away from the fields above and the actions below."""

    DEFAULT_CSS = """
    ErrorPanel {
        display: none; height: auto; margin: 0 0 1 0;
        border: round $error; border-title-color: $error;
        color: $error; padding: 0 1;
    }
    ErrorPanel.-active { display: block; }
    """

    def on_mount(self) -> None:
        self.border_title = "error"

    def show(self, msg: str) -> None:
        self.set_class(bool(msg), "-active")
        self.update(escape(msg) if msg else "")

    def clear(self) -> None:
        self.show("")


class ActionPanel(Static):
    """The popup's keys, in the same `key:label  key:label` style as the main
    keybar. Only popup-specific keys — not esc, ↑/↓ or tab (well known)."""

    DEFAULT_CSS = "ActionPanel { height: auto; margin-top: 1; }"

    def __init__(self, *pairs: tuple[str, str], **kw) -> None:
        super().__init__(self.fmt(pairs), **kw)

    @staticmethod
    def fmt(pairs) -> str:
        return "  ".join(f"{k}:{v}" for k, v in pairs)

    def set_pairs(self, *pairs: tuple[str, str]) -> None:
        self.update(self.fmt(pairs))


class PlainCheckbox(Checkbox):
    """Checkbox drawn as ``[x]`` / ``[ ]``; space toggles (enter = submit)."""

    inherit_bindings = False
    BINDINGS = [Binding("space", "toggle_button", "toggle", show=False)]
    DEFAULT_CSS = """
    PlainCheckbox { border: none; padding: 0; height: 1; background: transparent; width: 1fr; }
    PlainCheckbox:focus { border: none; background: $boost; }
    """

    @property
    def _button(self) -> Content:
        return Content("[x]" if self.value else "[ ]")


class SpaceSelect(Select):
    """Dropdown driven by space: space opens it; inside, ↑/↓ move and space
    (or enter) selects + closes; esc closes. ↑/↓ while closed move between
    form rows (handled by the popup), enter submits the form. No ←/→."""

    inherit_bindings = False
    BINDINGS = [Binding("space", "show_overlay", "open", show=False)]

    def __init__(self, options, **kw) -> None:
        kw.setdefault("allow_blank", False)
        kw.setdefault("compact", True)
        kw.setdefault("type_to_search", False)  # space must reach us, not search
        super().__init__(options, **kw)

    async def _on_key(self, event: events.Key) -> None:
        if self.expanded and event.key == "space":
            event.stop()
            event.prevent_default()
            self.query_one(SelectOverlay).action_select()
            return
        await super()._on_key(event)


class _IPPartInput(Input):
    """Address / prefix box of IPv4Field. Handles '/' and backspace-at-empty
    itself (`restrict` would otherwise swallow '/' before the field sees it)."""

    async def _on_key(self, event: events.Key) -> None:
        field = self.parent
        if isinstance(field, IPv4Field) and field.navigate(self, event):
            event.stop()
            event.prevent_default()
            return
        await super()._on_key(event)


class IPv4Field(Horizontal):
    """``[192.168.1.1] / [32]`` — a normal address box + an optional prefix.

    Typing '/' in the address moves to the prefix; backspace in an empty
    prefix goes back. The prefix shows a faded ``32`` placeholder as the
    suggested default — display only: an empty prefix is NOT written into the
    rule."""

    DEFAULT_CSS = """
    IPv4Field { height: 1; width: 1fr; }
    IPv4Field Input { background: $boost; }
    IPv4Field Input:focus { background: $panel; }
    IPv4Field #ip-addr { width: 1fr; }
    IPv4Field #ip-prefix { width: 5; }
    IPv4Field .slash { width: 3; color: $text-muted; content-align: center middle; }
    """

    def __init__(self, value: str = "", **kw) -> None:
        super().__init__(**kw)
        self._initial = value

    def compose(self) -> ComposeResult:
        addr, _, prefix = (self._initial or "").partition("/")
        yield _IPPartInput(addr, placeholder="192.168.1.1", restrict=r"[0-9.]*", max_length=15,
                           compact=True, id="ip-addr")
        yield Static("/", classes="slash")
        yield _IPPartInput(prefix, placeholder="32", restrict=r"\d{0,2}", max_length=2,
                           compact=True, id="ip-prefix")

    @staticmethod
    def fits(value: str) -> bool:
        """Can this value be shown here (plain IPv4[/prefix])?"""
        try:
            ipaddress.IPv4Network(value or "0.0.0.0", strict=False)
            return not value or value.split("/")[0].count(".") == 3
        except ValueError:
            return False

    def _addr(self) -> Input:
        return self.query_one("#ip-addr", Input)

    def _prefix(self) -> Input:
        return self.query_one("#ip-prefix", Input)

    @property
    def value(self) -> str:
        addr, prefix = self._addr().value.strip(), self._prefix().value.strip()
        if not addr:
            return ""
        return addr + (f"/{prefix}" if prefix else "")

    def validate(self) -> str | None:
        """Error message, or None if valid."""
        addr = self._addr().value.strip()
        if not addr:
            return "enter an IP address, e.g. 192.168.1.1"
        try:
            ipaddress.IPv4Address(addr)
        except ValueError:
            return f"not a valid IPv4 address: {addr}"
        p = self._prefix().value
        if p and int(p) > 32:
            return "prefix must be 0-32"
        return None

    def focus_first(self) -> None:
        self._addr().focus()

    def navigate(self, inp: Input, event: events.Key) -> bool:
        """'/' in the address -> prefix; backspace in an empty prefix -> the
        address. Returns True if handled."""
        if inp is self._addr() and event.character == "/":
            self._prefix().focus()
            return True
        if inp is self._prefix() and event.key == "backspace" and not inp.value:
            a = self._addr()
            a.focus()
            a.cursor_position = len(a.value)
            return True
        return False
