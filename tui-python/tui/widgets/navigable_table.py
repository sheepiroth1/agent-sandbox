"""DataTable subclass with edge-arrow focus hand-off.

When the cursor sits at a table edge, arrow keys hand focus to a registered
neighbour callback instead of being swallowed by the DataTable (which would
otherwise consume the key and do nothing). For row-cursor tables, left/right
always hand focus outward — there is no horizontal movement to consume.

Callbacks (``on_up``/``on_down``/``on_left``/``on_right``) are optional
zero-argument callables; ``None`` means "let the default behaviour through".
"""
from __future__ import annotations

from textual import events
from textual.widgets import DataTable


class NavigableDataTable(DataTable):
    """A DataTable that calls callbacks when an arrow hits a table edge."""

    def __init__(self, *args, on_up=None, on_down=None, on_left=None,
                 on_right=None, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.on_up = on_up
        self.on_down = on_down
        self.on_left = on_left
        self.on_right = on_right

    def _at_edge(self, key: str) -> bool:
        if key == "up":
            return self.cursor_row is None or self.cursor_row <= 0
        if key == "down":
            return self.row_count == 0 or self.cursor_row >= self.row_count - 1
        # left/right: row-cursor tables never move horizontally, so an edge
        # arrow always hands focus outward.
        return True

    _click_mod = False

    async def _on_click(self, event: events.Click) -> None:
        # HeaderSelected carries no modifiers; remember them for its handler
        # (shift/ctrl-click on a header = add as a lower-priority sort column).
        self._click_mod = bool(event.shift or event.ctrl or event.meta)
        await super()._on_click(event)

    async def _on_key(self, event: events.Key) -> None:
        key = event.key
        handler = {
            "up": self.on_up,
            "down": self.on_down,
            "left": self.on_left,
            "right": self.on_right,
        }.get(key)
        if handler is not None and self._at_edge(key):
            event.stop()
            event.prevent_default()
            try:
                handler()
            except Exception:
                pass
            return
        await super()._on_key(event)
