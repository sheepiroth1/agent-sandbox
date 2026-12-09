"""Network Log — right tab: what the selected sandbox's project connected to.

Reads the gateway's network log (controllers/logs.py, netlog.db). The log is
per project: every sandbox of the project shows here, whichever row is
selected (tui-design/ui_network_log.md). One row per (host, port, protocol,
status): the latest time, the host (name, or IP when no name is known), the
port and protocol (tcp / udp; both `-` when blocked at DNS: the client never
connected), the hits and the status.

The tab label counts the events that arrived since the tab was last viewed
for the project (`Network Log (7)`, at most `99+`); viewing the tab clears it.
The tally line above the table counts those events while the tab is viewed.
The last-viewed time per project is kept in the TUI settings
(`netlog_viewed`). The table refreshes every REFRESH_SECONDS.
"""
from __future__ import annotations

import time

from rich.markup import escape
from textual.widgets import DataTable

from .. import settings, theme
from ..controllers import logs as lc
from ..sorting import SortEngine, SortKey, apply_header_labels
from ..textutil import wrap_cell
from ..widgets.navigable_table import NavigableDataTable

COLS = ["DATE", "HOST", "PORT", "PROTO", "HITS", "STATUS"]
REFRESH_SECONDS = 2.0
_STATUS_COLOR = {"allowed": "success", "blocked": "error", "blocked_name": "error"}


def _now_ms() -> int:
    return int(time.time() * 1000)


def _count(n: int) -> str:
    return "99+" if n > 99 else str(n)


def _entry_key(e: lc.LogEntry) -> tuple:
    return (e.host, e.port, e.proto, e.status)


class NetworkLog(NavigableDataTable):
    """Network log of the selected sandbox's project."""

    BINDINGS = [("s", "sort_popup", "sort")]

    # (key, kind, base_width[, weight]) — HOST fills the rest.
    _COL_SPECS = [
        ("DATE", "fixed", 11),
        ("HOST", "dynamic", 28, 1),
        ("PORT", "fixed", 5),
        ("PROTO", "fixed", 5),
        ("HITS", "fixed", 4),
        ("STATUS", "fixed", 14),
    ]

    def __init__(self) -> None:
        super().__init__(cursor_type="row", id="nl-table")
        self._project_id = ""
        self._entries: list[lc.LogEntry] | None = []
        self._needle = ""
        self._fit_w = None
        self._since = 0          # tally: events after this (ms) are "new"
        self._badge = ""
        self._shown_rows: list[lc.LogEntry] = []
        # Default: newest first.
        self._sort = SortEngine(extractors={
            "DATE": lambda e: e.last,
            "HOST": lambda e: e.host.lower(),
            "PORT": lambda e: -1 if e.port is None else e.port,
            "PROTO": lambda e: e.proto or "",
            "HITS": lambda e: e.hits,
            "STATUS": lambda e: e.status,
        }, keys=[SortKey("DATE", True), SortKey("HOST"), SortKey("PORT"), SortKey("PROTO"),
                 SortKey("HITS"), SortKey("STATUS")])

    def on_mount(self) -> None:
        # Arrows at an edge hand focus to the right-pane tab bar.
        self.on_left = lambda: self.app._focus_right_pane()
        self.on_right = lambda: self.app._focus_right_pane()
        self.on_up = lambda: self.app._focus_right_pane()
        for key, _kind, width, *_ in self._COL_SPECS:
            self.add_column(key, width=width, key=key)
        self._fit_columns()
        self.set_interval(REFRESH_SECONDS, self.refresh_log)

    def _fit_columns(self) -> None:
        from ..textutil import fit_columns
        w = self.size.width
        if not w or w == self._fit_w:
            return
        self._fit_w = w
        fit_columns(self, w, self._COL_SPECS)
        self._render()

    def on_resize(self, event) -> None:
        self._fit_columns()

    # ---- project / viewed ----
    def _viewing(self) -> bool:
        """The tab is on screen (active sub-tab of the Sandboxes tab)."""
        try:
            return self.app._shown(self)
        except Exception:
            return False

    @staticmethod
    def _viewed() -> dict:
        v = settings.load().get("netlog_viewed")
        return v if isinstance(v, dict) else {}

    def _save_viewed(self, ts: int) -> None:
        if not self._project_id:
            return
        viewed = self._viewed()
        viewed[self._project_id] = ts
        try:
            settings.save(netlog_viewed=viewed)
        except OSError:
            pass

    def set_project(self, project_id: str) -> None:
        if project_id == self._project_id:
            return
        self._project_id = project_id
        self._entries = []
        if self._viewing():
            self.mark_viewed()
        else:
            self.refresh_log(force=True)
        self.move_cursor(row=0)

    def mark_viewed(self) -> None:
        """The tab is being viewed: the tally counts from the previous view;
        the badge clears."""
        if self._project_id:
            self._since = self._viewed().get(self._project_id, 0)
            self._save_viewed(_now_ms())
        self.refresh_log(force=True)

    # ---- refresh ----
    def refresh_view(self) -> str:
        """F5 (App.action_refresh)."""
        self.refresh_log(force=True)
        return "network log"

    def refresh_log(self, force: bool = False) -> None:
        if not self._project_id:
            self._entries = []
            self._set_badge("")
            self._set_tally("")
            self._render()
            return
        entries = lc.entries(self._project_id)
        viewing = self._viewing()
        if viewing:
            # Seen as they arrive while the tab is open; saved only when
            # something new came in (no settings write every refresh).
            viewed = self._viewed().get(self._project_id, 0)
            if entries and max(e.last for e in entries) > viewed:
                self._save_viewed(_now_ms())
            self._set_badge("")
            self._set_tally(self._tally(entries))
        else:
            new = sum(lc.counts_since(self._project_id,
                                      self._viewed().get(self._project_id, 0)).values())
            self._set_badge(f" ({_count(new)})" if new else "")
        if force or entries != self._entries:
            self._entries = entries
            self._render()

    def _tally(self, entries) -> str:
        if entries is None:
            return (f"[{theme.c('muted')}]No network log yet. The gateway records "
                    "connections once it runs with network logging "
                    "(rebuild the gateway image, then restart the gateway).[/]")
        counts = lc.counts_since(self._project_id, self._since)
        new = sum(counts.values())
        allowed = counts.get("allowed", 0)
        blocked = new - allowed
        return (f"[b]{new}[/b] new   "
                f"[{theme.c('success')}]{allowed} allowed[/]   "
                f"[{theme.c('error')}]{blocked} blocked[/]")

    def _set_badge(self, badge: str) -> None:
        if badge == self._badge:
            return
        self._badge = badge
        try:
            from textual.widgets import TabbedContent
            tc = next(a for a in self.ancestors if isinstance(a, TabbedContent))
            tc.get_tab("tab-netlog").label = "Network Log" + badge
        except Exception:
            pass

    def _set_tally(self, text: str) -> None:
        try:
            self.app.query_one("#nl-tally").update(text)
        except Exception:
            pass

    # ---- render ----
    def _render(self) -> None:
        entries = self._entries or []
        keep = None
        cur = self.cursor_row
        if self._shown_rows and cur is not None and 0 <= cur < len(self._shown_rows):
            keep = _entry_key(self._shown_rows[cur])
        prev_scroll = self.scroll_y
        apply_header_labels(self, self._sort, COLS)
        rows = [e for e in self._sort.sort(entries)
                if not self._needle or self._needle in e.host.lower()]
        self.clear()
        col = self.columns.get("HOST")
        host_w = (col.width if col is not None else 0) or 28
        offsets = [0]
        for e in rows:
            color = theme.c(_STATUS_COLOR.get(e.status, "text"))
            host = wrap_cell(e.host, host_w)
            self.add_row(time.strftime("%m-%d %H:%M", time.localtime(e.last / 1000)),
                         escape(host),
                         "-" if e.port is None else str(e.port),
                         e.proto or "-",
                         _count(e.hits),
                         f"[{color}]{escape(e.status_label)}[/]",
                         height=host.count("\n") + 1)
            offsets.append(offsets[-1] + host.count("\n") + 1)
        self._shown_rows = rows
        try:
            self.app.query_one("#netlog-filter").show(self._needle, len(rows), len(entries))
        except Exception:
            pass
        if rows:
            target = next((i for i, e in enumerate(rows) if _entry_key(e) == keep),
                          min(cur or 0, len(rows) - 1))
            self.keep_scroll(prev_scroll, offsets[target], offsets[target + 1])
            self.move_cursor(row=target, scroll=False)

    def filter(self, needle: str) -> None:
        """`/` search: only hosts containing needle."""
        self._needle = needle.lower()
        self._render()

    # ---- sorting ----
    def on_data_table_header_selected(self, event: DataTable.HeaderSelected) -> None:
        if event.column_key is None:
            return
        key = str(event.column_key.value)
        if key in COLS:
            self._sort.promote(key)
            self._render()

    def action_sort_popup(self) -> None:
        from .sort_popup import SortScreen

        def refocus(_=None):
            self.app.call_after_refresh(self.focus)
        self.app.push_screen(SortScreen(self._sort, on_change=self._render), callback=refocus)
