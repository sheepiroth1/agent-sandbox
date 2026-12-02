"""Create Sandbox page — full-page form (no left panel)."""
from __future__ import annotations

from pathlib import Path

from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Checkbox, Input, Label, Select, Static

from .. import paths, reuse, state
from ..controllers import sandbox as sbc
from ..controllers import images as imgc


class CreateSandboxScreen(ModalScreen):
    DEFAULT_CSS = """
    CreateSandboxScreen { align: center middle; }
    CreateSandboxScreen VerticalScroll { width: 76; height: auto; max-height: 90%; border: round $primary; padding: 1 2; }
    CreateSandboxScreen #cs-error { color: red; border: round red; padding: 0 1; height: auto; }
    """

    def __init__(self) -> None:
        super().__init__()

    def compose(self) -> ComposeResult:
        with VerticalScroll() as v:
            v.border_title = "create sandbox"
            yield Label("project folder")
            yield Input(placeholder="/home/user/my_project/...", id="cs-folder")
            yield Label("harness")
            harnesses = imgc.list_harnesses() or ["pi"]
            yield Select([(h, h) for h in harnesses], value=harnesses[0], id="cs-harness")
            yield Checkbox("egress gateway (use the egress gateway + network rules)", True, id="cs-egress")
            yield Checkbox("ipv6", False, id="cs-ipv6")
            yield Label("")
            yield Static("[b]enter[/b]: create   [b]esc[/b]: cancel", id="cs-actions")
            yield Static("", id="cs-error")

    def on_mount(self) -> None:
        self.query_one("#cs-folder", Input).focus()

    def _show_error(self, msg: str) -> None:
        self.query_one("#cs-error", Static).update(msg)

    def on_key(self, event) -> None:
        if event.key == "escape":
            self.app.pop_screen()
        elif event.key == "enter":
            self._create()

    def _create(self) -> None:
        folder = self.query_one("#cs-folder", Input).value.strip()
        harness = self.query_one("#cs-harness", Select).value
        egress = self.query_one("#cs-egress", Checkbox).value
        ipv6 = self.query_one("#cs-ipv6", Checkbox).value

        if not folder:
            self._show_error("project folder is required")
            return
        p = Path(folder).expanduser()
        if not p.is_dir():
            self._show_error(f"not a directory: {p}")
            return
        if reuse.inside_sandbox_dir(p, paths.env()):
            self._show_error(f"{p} is inside the sandbox folder (no-go area). Choose a folder outside it.")
            return

        self._show_error("")
        flags = {"ipv6": ipv6, "bypass_egress": not egress}
        prof = state.register(str(p), harness, flags)
        self.app.notify(f"created {prof.project_name}; starting…")
        # Start: hand the tty over.
        state.update_last_started(prof.id)
        state.write_handover(sbc.start_argv(prof), prof.project_path)
        self.app.exit()
