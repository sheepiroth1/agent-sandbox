"""Network Log right-tab widget (a DataTable)."""
from __future__ import annotations

from textual.widgets import DataTable

from ..controllers import logs as logc


def _cap(n: int) -> str:
    return "99+" if n > 99 else str(n)


def header_text(entries: list[logc.LogEntry], unread: int) -> str:
    allowed = sum(1 for e in entries if e.status == "allowed")
    blocked = len(entries) - allowed
    badge = f"({_cap(unread)})" if unread else ""
    return (f"Network Log {badge}   {len(entries)} total   "
            f"{allowed} allowed   {blocked} blocked")


class NetworkLog(DataTable):
    """Per-sandbox egress log: Date / Host / Port / Hits / Status."""

    def __init__(self) -> None:
        super().__init__(cursor_type="row", id="nl-table")
        self._entries: list[logc.LogEntry] = []
        self._unread = 0
        self._needle = ""
        self._sort_rev: dict[str, bool] = {}

    def on_mount(self) -> None:
        self.add_column("Date", width=17)
        self.add_column("Host", width=28)
        self.add_column("Port", width=6)
        self.add_column("Hits", width=4)
        self.add_column("Status", width=8)
        self.refresh_log()
        self.mark_viewed()

    def refresh_log(self) -> None:
        self._entries = logc.tail_gateway(500)
        self._unread = len(self._entries)
        self._render_rows()

    def mark_viewed(self) -> None:
        self._unread = 0
        self._emit_header()

    def filter(self, needle: str) -> None:
        self._needle = needle.lower()
        self._render_rows()

    def _render_rows(self) -> None:
        self.clear()
        for e in self._entries:
            if self._needle and self._needle not in e.host.lower():
                continue
            status = "[green]allowed[/green]" if e.status == "allowed" else "[red]blocked[/red]"
            self.add_row(e.date, e.host, e.port, _cap(e.hits), status)
        self._emit_header()

    def _emit_header(self) -> None:
        # Update the sibling header Static via the app, if present.
        try:
            from ..app import AgentSandboxApp  # local import to avoid cycle
            app = self.app
            hdr = app.query_one("#nl-header")
            hdr.update(header_text(self._entries, self._unread))
        except Exception:
            pass

    def on_data_table_header_selected(self, event: DataTable.HeaderSelected) -> None:
        if event.column_key is None:
            return
        key = event.column_key.value
        order = {
            "Date": lambda e: e.date,
            "Host": lambda e: e.host,
            "Port": lambda e: e.port,
            "Hits": lambda e: e.hits,
            "Status": lambda e: e.status,
        }.get(key)
        if order is None:
            return
        reverse = self._sort_rev.get(key, False)
        self._entries.sort(key=order, reverse=reverse)
        self._sort_rev[key] = not reverse
        self._render_rows()
