"""Modal overlays for search, command, and help.

These replace the old bottom KeyBar + InputLine. ``/``, ``:``, and ``?`` push
the corresponding overlay; each is a centered bordered ModalScreen styled like
the existing ConfirmScreen/RuleFormScreen pattern. Escape dismisses without
action.
"""
from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Input, Static


_HELP = """[b]Sandboxes[/b]
  enter:start  x:stop  e:exec  D:remove  i:info  n:new  r:refresh

[b]Global rules[/b]
  a:add  e:edit  d:delete  s:sort

[b]Build[/b]
  b:build  r:rebuild  R:rebuild-all  l:log

[b]Right-pane rules[/b]
  a:add  e:edit  d:delete  space:toggle  A:toggle all  s:sort

[b]Sorting (rules tables)[/b]
  s: sort popup (multi-column, priority)
  click heading: sort by it   shift/ctrl-click: add as next sort column

[b]General[/b]
  /:search  ::command  ?:help  ctrl-c:exit  tab/shift-tab:focus  arrows:navigate
"""


class _Overlay(ModalScreen):
    """Shared styling for the centered, bordered popups."""

    DEFAULT_CSS = """
    _Overlay { align: center middle; }
    _Overlay VerticalScroll { width: 64; height: auto; max-height: 80%;
                              border: round $primary; padding: 1 2; }
    """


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
        if event.key == "escape":
            self.app.pop_screen()
            return
        if event.key == "enter":
            val = self.query_one("#ov-search", Input).value
            self.app.pop_screen()
            if self._on_submit is not None:
                self._on_submit(val)


class CommandOverlay(_Overlay):
    """Single-input admin command popup (the ``:`` line)."""

    _HINT = ("[dim]build <sandbox-base|harness <H>|project <P>> · "
             "gateway start|stop|restart · gc_instances · "
             "image prune · status[/dim]")

    def __init__(self, on_submit=None) -> None:
        super().__init__()
        self._on_submit = on_submit

    def compose(self) -> ComposeResult:
        with VerticalScroll() as v:
            v.border_title = "command"
            yield Static(self._HINT)
            yield Input(id="ov-cmd")

    def on_mount(self) -> None:
        self.query_one("#ov-cmd", Input).focus()

    def on_key(self, event) -> None:
        if event.key == "escape":
            self.app.pop_screen()
            return
        if event.key == "enter":
            val = self.query_one("#ov-cmd", Input).value
            self.app.pop_screen()
            if self._on_submit is not None:
                self._on_submit(val)


class HelpOverlay(_Overlay):
    """Keybinding reference; any key dismisses it."""

    def compose(self) -> ComposeResult:
        with VerticalScroll() as v:
            v.border_title = "help"
            yield Static(_HELP)

    def on_key(self, event) -> None:
        # Any key (including escape) closes the help overlay.
        self.app.pop_screen()
