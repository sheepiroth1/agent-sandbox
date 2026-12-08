"""Shared building blocks so every popup looks and behaves the same.

Layout (all popups):

    ╭ title ──────────────────────────────────────────╮
    │ Label            field                          │   .row  (fixed label column)
    │                  ╭ error ───────────────────╮   │   FieldError: directly ABOVE
    │ Label            │ not a directory: /x      │   │   the bad field, ON TOP of
    │                  ╰──────────────────────────╯   │   the rows above — nothing
    │ Label            [/x                      ]     │   moves
    │ enter:create  space:toggle                      │   ActionPanel (same style as
    ╰─────────────────────────────────────────────────╯    the main keybar)

Interaction (all popups, see widgets/popup.py): tab / shift+tab move between
fields (tab accepts ghost text or an open dropdown first), ↑/↓ only move
inside an open dropdown, space toggles a checkbox / opens a dropdown and
selects in it, enter submits, esc closes (an open dropdown first).
"""
from __future__ import annotations

import ipaddress

from rich.markup import escape
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.content import Content
from textual.widgets import Checkbox, Input, Label, Select, Static
from textual._widget_navigation import find_next_enabled_no_wrap
from textual.widgets._select import SelectOverlay

from .assist_input import AssistInput

LABEL_W = 26
# Between the entries of every action bar (keybar, popup action panels,
# message-line actions, help): `c:create • e:edit • d:delete`.
ACTION_SEP = " • "

FORM_CSS = f"""
.popup-box {{
    width: 80; height: auto; max-height: 90%;
    border: round $primary; padding: 1 2; background: $surface;
}}
.popup-box .row {{ height: 1; margin-bottom: 1; }}
.popup-box .label {{ width: {LABEL_W}; color: $text-muted; }}
/* The row the user is on: a tinted band across the whole row (the same
   blue family as the table cursor) + the label in the accent colour. */
.popup-box .row:focus-within {{ background: $primary 22%; }}
.popup-box .row:focus-within > .label {{ color: $accent; text-style: bold; }}
.popup-box .row.-error > .label {{ color: $error; text-style: bold; }}
.popup-box .field {{ width: 1fr; }}
.popup-box Input.field {{ background: $boost; }}
.popup-box Input.field:focus {{ background: $panel; }}
.popup-box .value {{ width: 1fr; }}
.popup-box .assist-box {{ width: 1fr; height: auto; margin-bottom: 1; }}
.popup-box .assist-box > .row {{ margin-bottom: 0; }}
.popup-box .assist-box > AssistDropdown {{ margin-left: {LABEL_W}; }}
"""


def actions_markup(pairs, width: int | None = None) -> str:
    """THE action-bar format (keybar, popup panels, message-line keys, notes,
    help): ``c: create • e: edit``. Contrast, highest first: key names (bold,
    the theme's `key` colour) > action text (normal) > the `•` (`sep`, close
    to the background but visible).

    ``width``: lay the entries out in lines of at most this many cells,
    breaking only between entries, so a ``key: action`` is never split over
    two lines (the line wrap would break at any space, e.g. ``r:`` / ``reset``).
    A line ends without a trailing `•`. An entry wider than ``width`` gets a
    line of its own."""
    from rich.cells import cell_len
    from .. import theme
    key, sep = theme.c("key"), theme.c("sep")
    sep_markup = f"[{sep}]{ACTION_SEP}[/]"
    entries = [(f"[bold {key}]{escape(str(k))}[/]: {escape(str(v))}", cell_len(f"{k}: {v}"))
               for k, v in pairs]
    if not width or width <= 0:
        return sep_markup.join(e for e, _ in entries)
    lines, used = [[]], 0
    for markup, n in entries:
        add = n + (len(ACTION_SEP) if lines[-1] else 0)
        if lines[-1] and used + add > width:
            lines.append([])
            used, add = 0, n
        lines[-1].append(markup)
        used += add
    return "\n".join(sep_markup.join(line) for line in lines)


class ActionBar(Static):
    """A line of actions (``key: action • key: action``) that wraps only
    between entries: it lays itself out again whenever its width changes."""

    DEFAULT_CSS = "ActionBar { height: auto; }"

    def __init__(self, *pairs: tuple[str, str], **kw) -> None:
        super().__init__("", **kw)
        self._pairs = tuple(pairs)

    def on_mount(self) -> None:
        self._reflow()

    def on_resize(self, event) -> None:
        self._reflow()

    def _reflow(self) -> None:
        self.update(actions_markup(self._pairs, self.content_region.width or None))

    def set_pairs(self, *pairs: tuple[str, str]) -> None:
        self._pairs = tuple(pairs)
        self._reflow()


def row(label: str, *fields, id: str | None = None) -> Horizontal:
    """One aligned form row: fixed-width label + field(s)."""
    return Horizontal(Label(label, classes="label"), *fields, classes="row", id=id)


def assist_row(label: str, inp, id: str | None = None) -> Vertical:
    """Row for an AssistInput with a dropdown: the row + its dropdown (an
    overlay under the field, so the form doesn't move when it opens)."""
    parts = [row(label, inp)]
    if getattr(inp, "dropdown", None) is not None:
        parts.append(inp.dropdown)
    return Vertical(*parts, classes="assist-box", id=id)


PORTS_RESTRICT = r"[0-9,\- ]*"


def check_domain(value: str) -> str | None:
    """TUI-side check of a domain entry, in plain English (the gateway's own
    check runs after it, but its messages are technical, e.g. "Invalid
    internationalized domain"). None if it looks valid."""
    v = value.strip().lower().rstrip(".")
    if not v:
        return "enter a domain, e.g. example.com or *.example.com"
    if v == "*":
        return "* on its own would allow every site — write e.g. *.example.com"
    if "://" in v or "/" in v:
        return "enter only the domain, without http:// or a path — e.g. example.com"
    if ":" in v:
        return "put the port in Ports, not after the domain"
    if " " in v:
        return "a domain can't contain spaces"
    wildcard = v.startswith("*.")
    host = v[2:] if wildcard else v
    if "*" in host:
        return "* is only allowed at the start, like *.example.com"
    for c in host:
        if not (c.isalnum() or c in ".-" or ord(c) > 127):
            shown = "_ (underscore)" if c == "_" else c
            return (f"a domain can't contain {shown} — use letters, digits, dots and "
                    f"hyphens only, e.g. {host.replace(c, '-')}")
    if not host or ".." in host or host.startswith("."):
        return "a domain can't start with a dot or have two dots in a row"
    for part in host.split("."):
        if part.startswith("-") or part.endswith("-"):
            return f"a part of a domain can't start or end with a hyphen: {part}"
        if len(part) > 63:
            return "each part between the dots can be at most 63 characters"
    if len(host) > 253:
        return "this domain is too long (at most 253 characters)"
    return None


def check_ports(spec: str) -> str | None:
    """TUI-side check of a port spec (``443``, ``80,443``, ``8000-8100``):
    an error message in plain words, or None if valid."""
    spec = spec.strip()
    if not spec:
        return "enter the ports, e.g. 443 — a rule without ports allows nothing"
    for part in spec.split(","):
        p = part.strip()
        if not p:
            return "empty port between commas — e.g. 80,443"
        lo, dash, hi = p.partition("-")
        lo, hi = lo.strip(), hi.strip()
        if not lo.isdigit() or (dash and not hi.isdigit()):
            return f"not a port or range: {p!r} — use numbers, e.g. 443 or 8000-8100"
        a, b = int(lo), int(hi) if dash else int(lo)
        if not 1 <= a <= 65535 or not 1 <= b <= 65535:
            return f"port out of range (1-65535): {p}"
        if a > b:
            return f"range goes backwards: {p} — write it low-high"
    return None


class FieldError(Static):
    """The box for every message about a field — errors and hints share one
    standard (``Popup.show_field_message``): directly ABOVE the field, left
    edge on the field's, as wide as the field, drawn over what's there
    (overlay), so nothing in the form moves. Errors: red, title ``error``;
    hints: yellow, title ``note``. Plain text, no ✗/✓ glyphs. One per popup.

                                  ╭ error ───────────────────────╮
        Type                      │ not a valid IPv4 address     │  <- over the
                                  ╰──────────────────────────────╯     row above
        Entry                     [192.168.1.999         ]
    """

    DEFAULT_CSS = """
    FieldError {
        overlay: screen; position: absolute; display: none;
        width: 40; height: auto;
        border: round $error; border-title-color: $error; border-title-align: left;
        background: $surface; color: $error; padding: 0 1;
    }
    FieldError.-note { border: round $warning; border-title-color: $warning; color: $text; }
    FieldError.-active { display: block; }
    """

    def show(self, msg: str, x: int, y: int, width: int, kind: str = "error",
             markup: bool = False) -> None:
        """`kind`: "error" (red) or "note" (yellow). As wide as the field
        (at least 24), text wraps. `markup`: msg is markup (e.g. key hints)."""
        self.update(msg if markup else escape(msg))
        self.border_title = kind
        self.set_class(kind == "note", "-note")
        self.styles.width = max(24, width)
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


class ActionPanel(ActionBar):
    """The popup's keys, in the same `key: label • key: label` style as the
    main keybar (wrapping only between entries). Not esc (well known).
    ``nav=True`` (forms with several fields) appends ``tab:next  shift+tab:prev``."""

    DEFAULT_CSS = "ActionPanel { height: auto; margin-top: 1; }"
    NAV = (("tab", "next"), ("shift+tab", "prev"))

    def __init__(self, *pairs: tuple[str, str], nav: bool = False, **kw) -> None:
        super().__init__(*(pairs + (self.NAV if nav else ())), **kw)


class PlainCheckbox(Checkbox):
    """Checkbox drawn as ``[x]`` / ``[ ]``; space toggles (enter = submit).

    The focus highlight sits ON the ``[ ]`` itself. (Textual highlights the
    label on focus; ours is empty but padded, so the highlight showed as a
    blank block to the right of the box.) No label is drawn."""

    inherit_bindings = False
    BINDINGS = [Binding("space", "toggle_button", "toggle", show=False)]
    DEFAULT_CSS = """
    PlainCheckbox { border: none; padding: 0; height: 1; background: transparent; width: auto; }
    PlainCheckbox:focus { border: none; background: transparent; background-tint: transparent 0%; }
    PlainCheckbox > .toggle--button { background: transparent; color: $text; }
    PlainCheckbox.-on > .toggle--button { background: transparent; color: $text; }
    PlainCheckbox:focus > .toggle--button {
        background: $block-cursor-background; color: $block-cursor-foreground; text-style: bold;
    }
    """

    @property
    def _button(self) -> Content:
        return Content.styled("[x]" if self.value else "[ ]", self.get_visual_style("toggle--button"))

    def render(self) -> Content:
        return self._button

    def get_content_width(self, container, viewport) -> int:
        return 3


class SpaceSelect(Select):
    """Dropdown: space or ↓ opens it; inside, ↑/↓ move and space or tab
    selects + closes; esc closes. enter submits the form (the list closes
    unchanged). No ←/→."""

    inherit_bindings = False
    BINDINGS = [Binding("space", "show_overlay", "open", show=False)]

    def on_mount(self) -> None:
        # The open list stops at its ends (Textual's wraps around).
        ov = self.query_one(SelectOverlay)

        def step(direction):
            def go():
                nxt = find_next_enabled_no_wrap(ov.options, ov.highlighted, direction)
                if nxt is not None:
                    ov.highlighted = nxt
            return go
        ov.action_cursor_down = step(1)
        ov.action_cursor_up = step(-1)

    def __init__(self, options, **kw) -> None:
        kw.setdefault("allow_blank", False)
        kw.setdefault("compact", True)
        kw.setdefault("type_to_search", False)  # space must reach us, not search
        super().__init__(options, **kw)

    async def _on_key(self, event: events.Key) -> None:
        # Open list: space or tab picks the highlighted option (tab accepts
        # first, like every dropdown); shift+tab just moves on.
        if not self.expanded and event.key in ("up", "down"):
            # Closed: ↓ shows the list (like every combo box), ↑ does
            # nothing; neither moves between fields — tab does.
            event.stop()
            event.prevent_default()
            if event.key == "down":
                self.action_show_overlay()
            return
        if self.expanded and event.key in ("space", "tab"):
            event.stop()
            event.prevent_default()
            self.query_one(SelectOverlay).action_select()
            return
        await super()._on_key(event)


class _IPPartInput(AssistInput):
    """Address / prefix box of IPv4Field. Handles '/' and backspace-at-empty
    itself (`restrict` would otherwise swallow '/' before the field sees it).
    The prefix's placeholder ``32`` is a real value: tab in the empty prefix
    fills it."""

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
        yield _IPPartInput(prefix, placeholder="32", fill="32", restrict=r"\d{0,2}", max_length=2,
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
