"""Popups for search (`/`), help (`?`) and the egress gateway (`g`).

All use the shared layout (widgets/form.py): aligned rows, error panel, one
action line in the keybar style. esc closes and returns focus to where it was.
"""
from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import Input, Static

from ..widgets.form import ActionPanel, row
from ..widgets.popup import Popup


_HELP = """[b]Sandboxes[/b]
  c:create  d:delete  space:start/stop  s:shell  i:info  r:refresh

[b]Network Rules (per sandbox)[/b]
  c:create  e:edit  d:delete  space:expand  A:expand all  s:sort

[b]Network Rules (Global)[/b]
  c:create  e:edit  d:delete  s:sort

[b]Build & Images[/b]
  b:build  r:rebuild  R:rebuild-all  p:prune  l:log

[b]Sorting[/b]
  s: sort popup — every column takes part, in priority order
     space:asc/desc  shift+↑/↓:priority  r:reset
  click a heading: make it the primary sort (click again: flip)

[b]Popups[/b]
  ↑/↓ move between fields · space toggles / opens a list · enter submits

[b]Everywhere[/b]
  /:search  g:gateway  ?:help  esc:back  ctrl-c:exit  arrows:navigate"""


class SearchOverlay(Popup):
    """`/`: filter the table the user is in (empty = clear the filter)."""

    def __init__(self, on_submit=None) -> None:
        super().__init__()
        self._on_submit = on_submit

    def compose(self) -> ComposeResult:
        with Vertical(classes="popup-box") as v:
            v.border_title = "search"
            yield row("Filter", Input(id="ov-search", compact=True, classes="field",
                                      placeholder="text to match (empty clears)"))
            yield ActionPanel(("enter", "apply"))

    def on_mount(self) -> None:
        self.query_one("#ov-search", Input).focus()

    def submit(self) -> None:
        val = self.query_one("#ov-search", Input).value
        self.dismiss()
        if self._on_submit is not None:
            self._on_submit(val)


class HelpOverlay(Popup):
    """Key reference; any key closes it."""

    FIELD_NAV = False
    DEFAULT_CSS = "HelpOverlay .popup-box { width: 76; }"

    def compose(self) -> ComposeResult:
        with Vertical(classes="popup-box") as v:
            v.border_title = "help"
            yield Static(_HELP)

    def on_key(self, event) -> None:
        event.stop()
        self.dismiss()


class GatewayPopup(Popup):
    """`g` (anywhere): egress gateway status + actions. Stop / restart / clean
    ask for confirmation."""

    FIELD_NAV = False
    DEFAULT_CSS = "GatewayPopup .popup-box { width: 74; }"
    _KEYS = {"s": "start", "x": "stop", "r": "restart", "c": "clean"}

    def __init__(self, status: str, on_action) -> None:
        super().__init__()
        self._status = status
        self._on_action = on_action  # called with "start" | "stop" | "restart" | "clean"

    def compose(self) -> ComposeResult:
        color = "green" if self._status == "running" else ("grey50" if self._status == "?" else "red")
        with Vertical(classes="popup-box") as v:
            v.border_title = "egress gateway"
            yield row("Status", Static(f"[{color}]{self._status}[/{color}]", classes="value"))
            yield ActionPanel(("s", "start"), ("x", "stop"), ("r", "restart"),
                              ("c", "clean up crashed sandboxes"))

    def on_key(self, event) -> None:
        action = self._KEYS.get(event.key)
        if action:
            event.stop()
            self.dismiss()
            self._on_action(action)
