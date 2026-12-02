"""Network Log right-tab — placeholder.

Implementation removed pending backend support: the egress gateway does not
yet emit a structured per-connection allowed/blocked log. See
`tui-design/ui_network_log.md` and `implementation_plan.md` (M3).

The `NetworkLog` class is kept as a no-op placeholder so `main_layout`'s import
and `query_one(NetworkLog).mark_viewed()` calls remain valid.
"""
from __future__ import annotations

from textual.widgets import Static


class NetworkLog(Static):
    """Placeholder for the Network Log tab."""

    DEFAULT_CSS = "NetworkLog { padding: 1 2; color: grey; }"

    def __init__(self) -> None:
        super().__init__(
            "Network Log — pending backend support.\n\n"
            "The egress gateway needs structured per-connection logging "
            "before this tab can be implemented.\n"
            "(see tui-design/ui_network_log.md)",
            id="nl-table",
        )

    # No-op compatibility stubs (main_layout calls these).
    def mark_viewed(self) -> None: ...
    def filter(self, needle: str) -> None: ...
    def refresh_log(self) -> None: ...
