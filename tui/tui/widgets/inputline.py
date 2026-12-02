"""The `>` input line: `/` search mode vs `:` command mode.

The app switches the mode (on `/` or `:` when the input isn't already focused)
and focuses this widget. This widget handles escape (clear + return focus) and
enter (post a Search/Command message with the typed value).
"""
from __future__ import annotations

from textual import events
from textual.message import Message
from textual.widgets import Input


class InputLine(Input):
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

    def __init__(self) -> None:
        super().__init__(id="inputline")
        self.mode = self.MODE_NONE
        self.placeholder = "press / to search · : for a command"

    def set_mode(self, mode: str) -> None:
        self.mode = mode
        self.placeholder = "" if mode else "press / to search · : for a command"
        self.value = ""

    async def _on_key(self, event: events.Key) -> None:
        if event.key == "escape":
            self.set_mode(self.MODE_NONE)
            self.value = ""
            event.prevent_default()
            event.stop()
            return
        if event.key == "enter" and self.mode:
            val = self.value
            if self.mode == self.MODE_SEARCH:
                self.post_message(self.Search(val))
            else:
                self.post_message(self.Command(val))
            self.set_mode(self.MODE_NONE)
            self.value = ""
            event.prevent_default()
            event.stop()
            return
