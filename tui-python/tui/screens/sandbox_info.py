"""Sandbox info popup (`i`) — read-only details, aligned label/value rows."""
from __future__ import annotations

from rich.markup import escape
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import Static

from ..widgets.form import row
from ..widgets.popup import Popup


class SandboxInfoScreen(Popup):
    FIELD_NAV = False

    def __init__(self, info: dict) -> None:
        super().__init__()
        self._info = info

    def compose(self) -> ComposeResult:
        prof = self._info.get("profile")
        fields = [
            ("Project folder", prof.project_path if prof else ""),
            ("Harness", prof.harness if prof else ""),
            ("Container", self._info.get("container")),
            ("Status", self._info.get("status")),
            ("Image", self._info.get("image")),
            ("Network", self._info.get("net")),
            ("Last started", prof.last_started if prof else ""),
        ]
        with Vertical(classes="popup-box") as v:
            v.border_title = f"info — {prof.project_name}" if prof else "info"
            for label, value in fields:
                yield row(label, Static(escape(str(value or "-")), classes="value"))
