"""Keyboard sort popup (multi-column, with priority) for the rules tables.

Opened with `s`. Lists every sortable column; active sort columns come first in
priority order, then the unsorted ones. Changes apply live to the table.

    ↑/↓          select a column
    space/enter  cycle  off → asc → desc → off  (new columns join as lowest priority)
    +/- or shift+↑/↓   raise / lower the selected column's priority
    c            clear all sorting
    esc / s      close
"""
from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Vertical
from ..widgets.popup import Popup
from textual.widgets import Static

from ..sorting import SortEngine


class SortScreen(Popup):
    FIELD_NAV = False  # ↑/↓ select a column

    DEFAULT_CSS = """
    SortScreen { align: center middle; }
    SortScreen Vertical { width: 46; height: auto; border: round $primary; padding: 0 1; }
    SortScreen #sort-list { height: auto; }
    SortScreen #sort-help { color: grey; height: auto; margin-top: 1; }
    """

    def __init__(self, engine: SortEngine, columns: list[str], on_change) -> None:
        super().__init__()
        self.engine = engine
        self.columns = columns
        self.on_change = on_change
        self._sel = 0

    def compose(self) -> ComposeResult:
        with Vertical() as v:
            v.border_title = "sort"
            yield Static("", id="sort-list")
            yield Static("↑/↓ select   space: off→asc→desc\n"
                         "+/- or shift+↑/↓: priority   c: clear\n"
                         "esc: close", id="sort-help")

    def on_mount(self) -> None:
        self._paint()

    def _order(self) -> list[str]:
        active = [k.column for k in self.engine.keys if k.column in self.columns]
        return active + [c for c in self.columns if c not in active]

    def _paint(self) -> None:
        lines = []
        for i, col in enumerate(self._order()):
            pr = self.engine.priority(col)
            d = self.engine.direction(col)
            mark = "▶" if i == self._sel else " "
            num = str(pr) if pr else "-"
            state = {"asc": "▲ asc", "desc": "▼ desc"}.get(d, "[dim]off[/dim]")
            line = f"{mark} {num}  {col:<8} {state}"
            lines.append(f"[reverse]{line}[/reverse]" if i == self._sel else line)
        self.query_one("#sort-list", Static).update("\n".join(lines))

    def _changed(self, keep: str | None = None) -> None:
        # Keep the selection on the same column after a reorder.
        if keep is not None:
            self._sel = self._order().index(keep)
        self._paint()
        self.on_change()

    def on_key(self, event) -> None:
        key = event.key
        order = self._order()
        col = order[self._sel] if order else None
        handled = True
        if key in ("s", "q"):
            self.dismiss()
        elif key == "up":
            self._sel = max(0, self._sel - 1); self._paint()
        elif key == "down":
            self._sel = min(len(order) - 1, self._sel + 1); self._paint()
        elif key in ("space", "enter") and col:
            self.engine.cycle(col); self._changed(col)
        elif key in ("plus", "shift+up", "equals_sign") or event.character == "+":
            if col:
                self.engine.move(col, -1); self._changed(col)
        elif key in ("minus", "shift+down") or event.character == "-":
            if col:
                self.engine.move(col, +1); self._changed(col)
        elif key == "c":
            self.engine.clear(); self._changed(col)
        else:
            handled = False
        if handled:
            event.stop()
            event.prevent_default()
