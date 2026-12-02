"""Bottom contextual keybar."""
from __future__ import annotations

from textual.reactive import reactive
from textual.widgets import Static


class KeyBar(Static):
    """A single line of contextual key hints, always at the bottom."""

    keys: reactive[str] = reactive("")

    def __init__(self) -> None:
        super().__init__()
        self._version = "v0.1"

    def set_keys(self, keys: str) -> None:
        self.keys = keys

    def render(self) -> str:  # type: ignore[override]
        k = self.keys or "^c quit   / search   ?:help"
        return f"{k}   {self._version}"
