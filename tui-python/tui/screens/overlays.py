"""Popups for search (`/`), help (`?`) and the gateway (`g`).

Each is a centered bordered Popup; esc closes it and returns focus to where it
was. (The old `:` command line was removed — its actions are plain keys now.)
"""
from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import VerticalScroll
from ..widgets.popup import Popup
from textual.widgets import Input, Static


_HELP = """[b]Sandboxes[/b]
  a:add  d:delete  enter:start  x:stop  s:shell  i:info  c:clean  r:refresh

[b]Global rules[/b]
  a:add  e:edit  d:delete  s:sort

[b]Build[/b]
  b:build  r:rebuild  R:rebuild-all  p:prune  l:log  t:tree/flat

[b]Right-pane rules[/b]
  a:add  e:edit  d:delete  space:expand  A:expand all  s:sort

[b]Sorting (rules tables)[/b]
  s: sort popup (multi-column, priority)
  click heading: sort by it   shift/ctrl-click: add as next sort column

[b]General[/b]
  /:search  g:gateway  ?:help  ctrl-c:exit  esc:back  tab/shift-tab:focus  arrows:navigate
"""


class _Overlay(Popup):
    """Shared styling for the centered, bordered popups."""

    DEFAULT_CSS = """
    _Overlay { align: center middle; }
    _Overlay VerticalScroll { width: 64; height: auto; max-height: 80%;
                              border: round $primary; padding: 1 2; }
    """
    FIELD_NAV = False


class SearchOverlay(_Overlay):
    """Single-input search popup (the ``/`` line)."""

    def __init__(self, on_submit=None) -> None:
        super().__init__()
        self._on_submit = on_submit

    def compose(self) -> ComposeResult:
        with VerticalScroll() as v:
            v.border_title = "search"
            yield Input(id="ov-search")

    def on_mount(self) -> None:
        self.query_one("#ov-search", Input).focus()

    def on_key(self, event) -> None:
        if event.key == "enter":
            val = self.query_one("#ov-search", Input).value
            self.dismiss()
            if self._on_submit is not None:
                self._on_submit(val)


class GatewayPopup(_Overlay):
    """`g` (anywhere): egress gateway status + start / stop / restart.

    Stop and restart ask for confirmation (they cut every sandbox's network)."""

    def __init__(self, status: str, on_action) -> None:
        super().__init__()
        self._status = status
        self._on_action = on_action  # called with "start" | "stop" | "restart"

    def compose(self) -> ComposeResult:
        color = {"running": "green"}.get(self._status, "red" if self._status != "?" else "grey50")
        with VerticalScroll() as v:
            v.border_title = "egress gateway"
            yield Static(f"status   [{color}]{self._status}[/{color}]")
            yield Static("")
            yield Static("[b]s[/b] start    [b]x[/b] stop    [b]r[/b] restart    [b]esc[/b] close")

    def on_key(self, event) -> None:
        action = {"s": "start", "x": "stop", "r": "restart"}.get(event.key)
        if action:
            event.stop()
            self.dismiss()
            self._on_action(action)


class HelpOverlay(_Overlay):
    """Keybinding reference; any key dismisses it."""

    def compose(self) -> ComposeResult:
        with VerticalScroll() as v:
            v.border_title = "help"
            yield Static(_HELP)

    def on_key(self, event) -> None:
        # Any key closes the help overlay (escape via the Popup binding).
        event.stop()
        self.dismiss()
