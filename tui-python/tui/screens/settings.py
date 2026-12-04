"""Settings popup (``S`` anywhere, or the ⚙ button top right) — the same
layout as the create popups.

    ╭ settings ───────────────────────────────────────────────╮
    │ Theme                      ▌ dark ▐  light               │   space toggles
    │                                                         │
    │ enter: save • space: toggle                             │
    ╰─────────────────────────────────────────────────────────╯

Saved to ~/.config/agent-sandbox/settings.json (tui/settings.py) and applied
at once; a saved theme wins over the detected one.
"""
from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.widgets import Static

from .. import settings, theme
from ..widgets.form import ActionPanel, row
from ..widgets.popup import Popup


class ToggleValue(Static, can_focus=True):
    """Two-value toggle (space flips): the chosen value is drawn as a
    highlighted chip, the other plain beside it."""

    BINDINGS = [Binding("space", "toggle", "toggle", show=False)]
    DEFAULT_CSS = """
    ToggleValue { width: 1fr; height: 1; }
    ToggleValue:focus { background: $boost; }
    """

    def __init__(self, values: tuple[str, str], value: str, **kw) -> None:
        super().__init__("", **kw)
        self.values = values
        self.value = value if value in values else values[0]

    def on_mount(self) -> None:
        self._paint()

    def _paint(self) -> None:
        parts = []
        for v in self.values:
            parts.append(f"[bold reverse {theme.c('key')}] {v} [/]" if v == self.value else f" {v} ")
        self.update("  ".join(parts))

    def action_toggle(self) -> None:
        a, b = self.values
        self.value = b if self.value == a else a
        self._paint()

    def on_click(self) -> None:
        self.action_toggle()


class SettingsPopup(Popup):
    def compose(self) -> ComposeResult:
        with Vertical(classes="popup-box") as v:
            v.border_title = "settings"
            yield row("Theme", ToggleValue(("dark", "light"), theme.MODE, id="set-theme"))
            yield ActionPanel(("enter", "save"), ("space", "toggle"))

    def on_mount(self) -> None:
        self.query_one("#set-theme").focus()

    def submit(self) -> None:
        mode = self.query_one("#set-theme", ToggleValue).value
        settings.save(theme=mode)
        self.dismiss()
        self.app.apply_theme(mode)
        self.app.notify(f"theme: {mode} (saved)")
