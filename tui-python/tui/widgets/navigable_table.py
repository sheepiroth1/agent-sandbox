"""DataTable subclass with edge-arrow focus hand-off + viewport control.

Edge arrows: when the cursor sits at a table edge, arrow keys hand focus to a
registered neighbour callback (``on_up``/``on_down``/``on_left``/``on_right``)
instead of being swallowed. Row-cursor tables never move horizontally, so
left/right always hand focus outward.

Viewport control (:meth:`keep_scroll`) — re-rendering a DataTable normally
resets the view: ``clear()`` zeroes ``scroll_y`` AND ``scroll_target_y`` (the
mouse wheel scrolls from the latter), the cursor auto-scrolls asynchronously,
and new row heights (so ``max_scroll_y``) are only known after
``_update_dimensions`` runs on idle. A screen that rebuilds its rows calls
``keep_scroll(prev_scroll, top, bottom)`` with the content offsets of the rows
that must be visible; the restore is applied once dimensions are known:

- default: keep the previous viewport, moving only as much as needed to show
  [top, bottom) (never pushing ``top`` off the top);
- ``center=True``: centre [top, bottom) in the view (used after create/edit to
  bring the saved rule to the middle).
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

    # ---- viewport control ----
    _pending_scroll: tuple[float, int, int, bool] | None = None

    def keep_scroll(self, prev: float, top: int, bottom: int, center: bool = False,
                    anchor: int | None = None) -> None:
        """Restore the viewport after a re-render. Default: stay at `prev`,
        moving just enough to show rows [top, bottom). `center`: centre them.
        `anchor`: keep row `top` at this many lines below the view top (so the
        cursor row doesn't move on screen when rows above it grow/shrink)."""
        self._pending_scroll = (prev, top, bottom, center, anchor)

    def _scroll_cursor_into_view(self, animate: bool = False) -> None:
        # Suppressed while a restore is pending (it would scroll to the cursor
        # with stale dimensions, after the user may have wheel-scrolled).
        if getattr(self, "_pending_scroll", None) is not None:
            return
        super()._scroll_cursor_into_view(animate)

    def _update_dimensions(self, new_rows) -> None:
        super()._update_dimensions(new_rows)
        if self._pending_scroll is None:
            return
        prev, top, bottom, center, anchor = self._pending_scroll
        self._pending_scroll = None
        header = self.header_height if self.show_header else 0
        view = max(self.scrollable_content_region.height - header, 1)
        if anchor is not None:
            y = top - max(0, min(anchor, view - (bottom - top)))
        elif center:
            y = top - max(0, (view - (bottom - top)) // 2)
        else:
            y = prev
            if bottom > y + view:   # reveal the block's end
                y = bottom - view
            if top < y:             # ...but never push its first row off the top
                y = top
        y = max(0, y)
        self.scroll_target_y = y    # the wheel scrolls from scroll_target_y
        self.scroll_y = y

    # ---- edge arrows ----
    def _at_edge(self, key: str) -> bool:
        if key == "up":
            return self.cursor_row is None or self.cursor_row <= 0
        if key == "down":
            return self.row_count == 0 or self.cursor_row >= self.row_count - 1
        return True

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
