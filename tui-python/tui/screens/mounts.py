"""Mounts right-tab widget."""
from __future__ import annotations

from rich.markup import escape
from textual.widgets import DataTable

from ..textutil import wrap_cell

from ..controllers import mounts as mc
from .. import state
from ..widgets.navigable_table import NavigableDataTable


class MountsTable(NavigableDataTable):
    """Container mounts for the selected sandbox (ovl: the harness config overlay)."""

    # (key, kind, base_width[, weight]) — CONTAINER PATH + HOST SOURCE fill.
    _COL_SPECS = [
        ("CONTAINER PATH", "dynamic", 32, 1),
        ("HOST SOURCE", "dynamic", 34, 1),
        ("MODE", "fixed", 4),
        ("TYPE", "fixed", 5),
        ("PERSIST", "fixed", 7),
    ]

    def __init__(self) -> None:
        super().__init__(cursor_type="row", id="mounts-table")
        self._profile_id = ""
        self._needle = ""
        self._fit_w = None

    def on_mount(self) -> None:
        # Arrows at an edge hand focus to the right-pane tab bar (UP/LEFT/RIGHT)
        # so the user can switch sub-tabs or exit to the sandbox.
        self.on_left = lambda: self.app._focus_right_pane()
        self.on_right = lambda: self.app._focus_right_pane()
        self.on_up = lambda: self.app._focus_right_pane()
        self.add_column("CONTAINER PATH", width=32, key="CONTAINER PATH")
        self.add_column("HOST SOURCE", width=34, key="HOST SOURCE")
        self.add_column("MODE", width=4, key="MODE")
        self.add_column("TYPE", width=5, key="TYPE")
        self.add_column("PERSIST", width=7, key="PERSIST")
        self._fit_columns()

    def _fit_columns(self) -> None:
        from ..textutil import fit_columns
        w = self.size.width
        if not w or w == self._fit_w:
            return  # width unchanged (tab shown/hidden, content height change)
        self._fit_w = w
        fit_columns(self, w, self._COL_SPECS)
        self.refresh_mounts()

    def on_resize(self, event) -> None:
        self._fit_columns()

    def set_profile(self, profile_id: str) -> None:
        # No-op when the project hasn't changed — otherwise the 2s sandbox
        # auto-refresh (move_cursor → RowHighlighted → sync_right_panes) would
        # rebuild this table every tick and reset the cursor to row 0.
        if profile_id == self._profile_id:
            return
        self._profile_id = profile_id
        self.refresh_mounts(keep_cursor=False)  # different sandbox -> top

    def filter(self, needle: str) -> None:
        self._needle = needle.lower()
        self.refresh_mounts()

    def refresh_view(self) -> str:
        """F5 (App.action_refresh)."""
        self.refresh_mounts()
        return "mounts"

    def refresh_mounts(self, keep_cursor: bool = True) -> None:
        cur = self.cursor_row if keep_cursor else 0
        self.clear()
        if not self._profile_id:
            return
        prof = next((p for p in state.load() if p.id == self._profile_id), None)
        if prof is None:
            return
        mounts = mc.mounts_for(prof)
        cw = lambda k: (self.columns[k].width or 20)
        for m in mounts:
            if self._needle and self._needle not in m.container.lower() \
                    and self._needle not in m.host.lower():
                continue
            # Paths come from the user's folders / persist entries: wrap them.
            cont = wrap_cell(m.container, cw("CONTAINER PATH"))
            host = wrap_cell(m.host, cw("HOST SOURCE"))
            self.add_row(escape(cont), escape(host), m.mode, m.type, "*" if m.persist else "",
                         height=max(cont.count("\n"), host.count("\n")) + 1)
        try:
            self.app.query_one("#mounts-filter").show(self._needle, self.row_count, len(mounts))
        except Exception:
            pass
        if cur and 0 < cur < self.row_count:
            self.move_cursor(row=cur)
