"""Popups for search (`/`), help (`?`) and the egress gateway (`g`).

All use the shared layout (widgets/form.py): aligned rows, error panel, one
action line in the keybar style. esc closes and returns focus to where it was.
"""
from __future__ import annotations

from rich.markup import escape
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import Input, RichLog, Static

from .. import theme
from ..controllers import gateway as gw_ctl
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
  s:start/stop • r:restart • c:clean up crashed • l:log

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
    confirmation. What the gateway reported is shown here: why it stopped
    itself, or which projects it blocked (their sandboxes have no network),
    each with the next step; ``l`` opens the gateway log."""

    FIELD_NAV = False

    def __init__(self, status: str, on_action, report: gw_ctl.Report | None = None,
                 names: dict | None = None) -> None:
        super().__init__()
        self._status = status
        self._report = report or gw_ctl.Report()
        self._names = names or {}    # project id -> project name (the sandbox list)
        self._on_action = on_action  # called with "start" | "stop" | "restart" | "clean" | "log"
        toggle = "stop" if status == "running" else "start"
        self._KEYS = {"s": toggle, "r": "restart", "c": "clean", "l": "log"}

    def _problem_rows(self, label: str, problem: gw_ctl.Problem):
        err = theme.c("error")
        text = "\n".join(f"[{err}]{escape(p)}[/]" for p in problem.problems) or "-"
        if problem.since:
            text += f"\n[{theme.c('muted')}]since {escape(problem.since)}[/]"
        yield row(label, Static(text, classes="value"))
        if problem.next_step:
            yield row("Next step", Static(escape(problem.next_step), classes="value"))

    def compose(self) -> ComposeResult:
        color = theme.c("running" if self._status == "running" else
                        "pending" if self._status == "?" else "stopped")
        with Vertical(classes="popup-box") as v:
            v.border_title = "egress gateway"
            icon = "●" if self._status == "running" else "?" if self._status == "?" else "○"
            yield row("Status", Static(f"[{color}]{icon} {self._status}[/]", classes="value"))
            if self._status != "running" and self._report.stopped:
                yield from self._problem_rows("Stopped by", self._report.stopped)
            if self._status == "running":
                for project, problem in sorted(self._report.blocked.items()):
                    name = self._names.get(project, project)
                    yield row("Blocked", Static(escape(name), classes="value"))
                    yield from self._problem_rows("Why", problem)
            yield row("Log", Static(escape(str(gw_ctl.log_file())), classes="value"))
            yield ActionPanel(("s", self._KEYS["s"]), ("r", "restart"), ("c", "clean up crashed"),
                              ("l", "log"))

    def on_key(self, event) -> None:
        action = self._KEYS.get(event.key)
        if action:
            event.stop()
            self.dismiss()
            self._on_action(action)


class GatewayLogScreen(Popup):
    """`l` in the gateway popup: the end of the gateway's controller.log (every
    policy update, retry, blocked project and why the gateway stopped, with
    the details). Read once when it opens; errors in red, warnings in yellow."""

    FIELD_NAV = False  # ↑/↓ scroll the log
    DEFAULT_CSS = """
    GatewayLogScreen .popup-box { width: 120; height: 80%; }
    GatewayLogScreen #gwlog { height: 1fr; border: none; }
    """

    def compose(self) -> ComposeResult:
        with Vertical(classes="popup-box") as v:
            v.border_title = f"gateway log — {gw_ctl.log_file()}"
            yield RichLog(id="gwlog", wrap=True, markup=False)
            yield ActionPanel(("↑↓", "scroll"))

    def on_mount(self) -> None:
        # Popup.on_mount runs as well (Textual calls each class's handler).
        log = self.query_one("#gwlog", RichLog)
        lines = gw_ctl.log_tail()
        if lines is None:
            log.write(Text("No gateway log yet (the gateway has not run with it).",
                           style=theme.c("muted")))
            return
        style = None
        for line in lines:
            # A message's continuation lines (tracebacks, next steps) keep its colour.
            if " ERROR " in line[:40]:
                style = theme.c("error")
            elif " WARNING " in line[:40]:
                style = theme.c("warning")
            elif line[:4].isdigit():
                style = None
            log.write(Text(line, style=style) if style else Text(line))
