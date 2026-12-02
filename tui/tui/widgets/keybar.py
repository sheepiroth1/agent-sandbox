"""Bottom contextual keybar."""
from __future__ import annotations

from textual.reactive import reactive
from textual.widgets import Static


class KeyBar(Static):
    """A single line of contextual key hints, always at the bottom."""

    renderable: reactive[str] = reactive("")

    def __init__(self) -> None:
        super().__init__("")
        self._version = "v0.1"
        self._keys = ""

    def set_keys(self, keys: str) -> None:
        self._keys = keys
        self.update(self._render_str())

    def _render_str(self) -> str:
        k = self._keys or "^c quit   / search   ?:help"
        return f"{k}   {self._version}"
