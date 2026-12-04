"""Sort popup (`s`) for the rules tables — multi-column with priority.

Every column always takes part (no "off"); the list is the priority order.

    ╭ sort ───────────────────────────────╮
    │  1  ENTRY     ▲ asc                 │   <- selected row (reverse)
    │  2  SOURCE    ▲ asc                 │
    │  3  PORTS     ▼ desc                │
    │  4  FILE      ▲ asc                 │
    │                                     │
    │ space:asc/desc  shift+↑/↓:priority  r:reset
    ╰─────────────────────────────────────╯

↑/↓ select a column (the selection never jumps: it stays on the same column,
which moves only when you change its priority). Changes apply live.
"""
from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import Static

from ..sorting import SortEngine
from ..widgets.form import ActionPanel
from ..widgets.popup import Popup


class SortScreen(Popup):
    FIELD_NAV = False  # ↑/↓ select a column

    DEFAULT_CSS = """
    SortScreen .popup-box { width: 52; }
    SortScreen #sort-list { height: auto; }
    """

    def __init__(self, engine: SortEngine, on_change) -> None:
        super().__init__()
        self.engine = engine
        self.on_change = on_change
        self._col = engine.columns[0] if engine.columns else None  # selection = a column

    def compose(self) -> ComposeResult:
        with Vertical(classes="popup-box") as v:
            v.border_title = "sort"
            yield Static("", id="sort-list")
            yield ActionPanel(("space", "asc/desc"), ("shift+↑/↓", "priority"), ("r", "reset"))

    def on_mount(self) -> None:
        self._paint()

    def _paint(self) -> None:
        lines = []
        for col in self.engine.columns:
            d = self.engine.direction(col)
            state = "▲ asc" if d == "asc" else "▼ desc"
            line = f" {self.engine.priority(col)}  {col:<9} {state}  "
            lines.append(f"[reverse]{line}[/reverse]" if col == self._col else line)
        self.query_one("#sort-list", Static).update("\n".join(lines))

    def _changed(self) -> None:
        self._paint()
        self.on_change()

    def on_key(self, event) -> None:
        cols = self.engine.columns
        if not cols:
            return
        i = cols.index(self._col)
        key = event.key
        if key == "up":
            self._col = cols[max(0, i - 1)]; self._paint()
        elif key == "down":
            self._col = cols[min(len(cols) - 1, i + 1)]; self._paint()
        elif key == "space":
            self.engine.toggle(self._col); self._changed()
        elif key == "shift+up":
            self.engine.move(self._col, -1); self._changed()
        elif key == "shift+down":
            self.engine.move(self._col, +1); self._changed()
        elif key == "r":
            self.engine.reset(); self._changed()
        elif key == "s":
            self.dismiss()
        else:
            return
        event.stop()
        event.prevent_default()
