"""Mounts right-tab widget."""
from __future__ import annotations

from textual.widgets import DataTable

from ..controllers import mounts as mc
from .. import state


class MountsTable(DataTable):
    """Container bind mounts + persist symlinks for the selected sandbox."""

    def __init__(self) -> None:
        super().__init__(cursor_type="row", id="mounts-table")
        self._profile_id = ""
        self._needle = ""

    def on_mount(self) -> None:
        self.add_column("CONTAINER PATH", width=32)
        self.add_column("HOST SOURCE", width=34)
        self.add_column("MODE", width=4)
        self.add_column("TYPE", width=5)
        self.add_column("PERSIST", width=7)

    def set_profile(self, profile_id: str) -> None:
        self._profile_id = profile_id
        self.refresh_mounts()

    def filter(self, needle: str) -> None:
        self._needle = needle.lower()
        self.refresh_mounts()

    def refresh_mounts(self) -> None:
        self.clear()
        if not self._profile_id:
            return
        prof = next((p for p in state.load() if p.id == self._profile_id), None)
        if prof is None:
            return
        for m in mc.mounts_for(prof):
            row = (m.container, m.host, m.mode, m.type, "*" if m.persist else "")
            if self._needle and self._needle not in m.container.lower() \
                    and self._needle not in m.host.lower():
                continue
            self.add_row(*row)
