"""Popups for search (`/`), help (`?`) and the egress gateway (`g`).

All use the shared layout (widgets/form.py): aligned rows, error panel, one
action line in the keybar style. esc closes and returns focus to where it was.
"""
from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import Input, Static

from .. import theme
from ..widgets.form import ActionPanel, row
from ..widgets.popup import Popup


_HELP = """[b]Sandboxes[/b]
  c:create • e:edit • d:delete • space:start/stop • s:shell • i:info

[b]Network Rules (per sandbox)[/b]
  c:create • e:edit • d:delete • space:expand • A:expand all • s:sort

[b]Network Rules (Global)[/b]
  c:create • e:edit • d:delete • s:sort

[b]Build & Images[/b]
  b:build • r:rebuild • a:rebuild+children • R:rebuild-stale • p:prune • l:log

[b]Sorting[/b]
  s: sort popup — every column takes part, in priority order
     space:asc/desc • shift+↑/↓:priority • r:reset
  click a heading: make it the primary sort (click again: flip)

[b]Gateway (g)[/b]
  s:start/stop • r:restart • c:clean up crashed

[b]Popups[/b]
  tab/shift+tab: next/previous field (tab accepts ghost text or the list first)
  ↑/↓ move inside an open list • space toggles / opens a list • enter submits

[b]Everywhere[/b]
  /:search • f5:refresh • g:gateway • S:settings • ?:help • esc:back
  ctrl-c:exit • arrows:navigate"""


HELP_W = 76 - 2 - 4      # popup width - border - padding


def _help_markup(width: int = HELP_W) -> str:
    """Key lines (`c:create • e:edit`) in the action-bar format, wrapped only
    between entries (continuation lines keep the indent); prose lines as
    written."""
    import re
    from ..widgets.form import actions_markup
    out = []
    for ln in _HELP.split("\n"):
        indent = ln[: len(ln) - len(ln.lstrip())]
        entries = ln.strip().split(" • ")
        pairs = [re.match(r"^(\S+?):(\S.*)$", e) for e in entries]
        if ln.strip() and all(pairs):
            text = actions_markup([(m.group(1), m.group(2)) for m in pairs], width - len(indent))
            out.extend(indent + line for line in text.split("\n"))
        else:
            out.append(ln)
    return "\n".join(out)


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
            yield Static(_help_markup())

    def on_key(self, event) -> None:
        event.stop()
        self.dismiss()


class GatewayPopup(Popup):
    """`g` (anywhere): egress gateway status + actions. ``s`` toggles: stop
    when it's running, start otherwise. Stop / restart / clean ask for
    confirmation."""

    FIELD_NAV = False

    def __init__(self, status: str, on_action) -> None:
        super().__init__()
        self._status = status
        self._on_action = on_action  # called with "start" | "stop" | "restart" | "clean"
        toggle = "stop" if status == "running" else "start"
        self._KEYS = {"s": toggle, "r": "restart", "c": "clean"}

    def compose(self) -> ComposeResult:
        color = theme.c("running" if self._status == "running" else
                        "pending" if self._status == "?" else "stopped")
        with Vertical(classes="popup-box") as v:
            v.border_title = "egress gateway"
            icon = "●" if self._status == "running" else "?" if self._status == "?" else "○"
            yield row("Status", Static(f"[{color}]{icon} {self._status}[/]", classes="value"))
            yield ActionPanel(("s", self._KEYS["s"]), ("r", "restart"), ("c", "clean up crashed"))

    def on_key(self, event) -> None:
        action = self._KEYS.get(event.key)
        if action:
            event.stop()
            self.dismiss()
            self._on_action(action)
