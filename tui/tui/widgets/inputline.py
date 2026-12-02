"""The `>` input line: `/` search mode vs `:` command mode.

A single focused input that morphs by mode. In M1 it renders and accepts `/`
and `:` to switch prefix; later milestones wire it to filter frames / run
admin commands.
"""
from __future__ import annotations

from textual import events
from textual.message import Message
from textual.widgets import Input


class InputLine(Input):
    """An Input that prefixes its prompt with the current mode."""

    class Search(Message):
        def __init__(self, value: str) -> None:
            self.value = value
            super().__init__()

    class Command(Message):
        def __init__(self, value: str) -> None:
            self.value = value
            super().__init__()

    MODE_NONE = ""
    MODE_SEARCH = "/"
    MODE_CMD = ":"

    mode: str = MODE_NONE

    def __init__(self) -> None:
        super().__init__(placeholder="press / to search · : for a command", id="inputline")

    def _set_mode(self, mode: str) -> None:
        self.mode = mode
        self.placeholder = "" if mode else "press / to search · : for a command"
        if mode:
            self.value = ""
            # prefix is shown via the border_title / we just clear value and
            # let the user type; the mode char is not stored in value.

    async def _on_key(self, event: events.Key) -> None:
        # When empty and not in a mode, / or : enters that mode.
        if self.mode == self.MODE_NONE and not self.value:
            if event.key == "/":
                event.prevent_default()
                event.stop()
                self._set_mode(self.MODE_SEARCH)
                self.focus()
                return
            if event.key == ":":
                event.prevent_default()
                event.stop()
                self._set_mode(self.MODE_CMD)
                self.focus()
                return
        # Escape clears mode.
        if event.key == "escape":
            self._set_mode(self.MODE_NONE)
            self.value = ""
            event.prevent_default()
            event.stop()
            return
        # Enter commits.
        if event.key == "enter" and self.mode:
            val = self.value
            if self.mode == self.MODE_SEARCH:
                self.post_message(self.Search(val))
            else:
                self.post_message(self.Command(val))
            self._set_mode(self.MODE_NONE)
            self.value = ""
            event.prevent_default()
            event.stop()
            return
