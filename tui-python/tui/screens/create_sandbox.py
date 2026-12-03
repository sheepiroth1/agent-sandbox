"""Create Sandbox page — full-page form (no left panel).

Field navigation: ↑/↓ move between fields. The project folder input offers
inline directory completion (→ or tab accepts) plus a list of matching
directories below it. The harness picker opens with → and closes with ←
(taking the highlighted value). Checkboxes render as a plain ``[x]`` / ``[ ]``.
"""
from __future__ import annotations

import os
from pathlib import Path

from textual import events
from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.content import Content
from textual.screen import ModalScreen
from textual.suggester import Suggester
from textual.widgets import Checkbox, Input, Label, Select, Static
from textual.widgets._select import SelectOverlay

from .. import paths, reuse, state
from ..controllers import sandbox as sbc
from ..controllers import images as imgc

_MAX_MATCHES = 8


def _dir_matches(value: str) -> tuple[str, list[str]]:
    """(typed basename, sorted matching sub-directory names) for a path being
    typed. Hidden dirs are only listed once the user types a leading dot."""
    expanded = os.path.expanduser(value)
    parent, base = os.path.split(expanded)
    try:
        names = sorted(
            e.name for e in os.scandir(parent or ".")
            if e.is_dir() and e.name.startswith(base)
            and (base.startswith(".") or not e.name.startswith("."))
        )
    except OSError:
        names = []
    return base, names


class PathSuggester(Suggester):
    """Inline completion of directory paths (longest common prefix; a single
    match also gets a trailing slash)."""

    def __init__(self) -> None:
        super().__init__(use_cache=False, case_sensitive=True)

    async def get_suggestion(self, value: str) -> str | None:
        if not value:
            return None
        base, names = _dir_matches(value)
        if not names:
            return None
        completion = names[0] + "/" if len(names) == 1 else os.path.commonprefix(names)
        if len(completion) <= len(base):
            return None
        return value + completion[len(base):]


class PathInput(Input):
    """Input where tab accepts the inline completion (instead of moving
    focus) when there is one to accept."""

    async def _on_key(self, event: events.Key) -> None:
        if event.key == "tab" and self._suggestion and self._suggestion != self.value:
            event.stop()
            event.prevent_default()
            self.value = self._suggestion
            self.cursor_position = len(self.value)
            return
        await super()._on_key(event)


class PlainCheckbox(Checkbox):
    """Checkbox drawn as a simple ``[x]`` / ``[ ]``."""

    DEFAULT_CSS = """
    PlainCheckbox { border: none; padding: 0; height: 1; background: transparent; }
    PlainCheckbox:focus { border: none; background: $boost; }
    PlainCheckbox:focus > .toggle--label { text-style: bold; }
    """

    @property
    def _button(self) -> Content:
        return Content("[x]" if self.value else "[ ]")


class HarnessSelect(Select):
    """→ opens the list and focuses it; ← closes it taking the highlighted
    value; ↑/↓ (while closed) move to the previous/next form field."""

    async def _on_key(self, event: events.Key) -> None:
        key = event.key
        if self.expanded:
            if key == "left":
                event.stop()
                event.prevent_default()
                overlay = self.query_one(SelectOverlay)
                idx = overlay.highlighted
                if idx is not None:
                    self.value = self._options[idx][1]
                self.expanded = False
                self.focus()
                return
        else:
            if key == "right":
                event.stop()
                event.prevent_default()
                self.action_show_overlay()
                return
            if key in ("up", "down"):
                event.stop()
                event.prevent_default()
                if key == "up":
                    self.screen.focus_previous()
                else:
                    self.screen.focus_next()
                return
        await super()._on_key(event)


class CreateSandboxScreen(ModalScreen):
    DEFAULT_CSS = """
    CreateSandboxScreen { align: center middle; }
    CreateSandboxScreen VerticalScroll { width: 76; height: auto; max-height: 90%; border: round $primary; padding: 1 2; }
    CreateSandboxScreen #cs-matches { color: grey; height: auto; }
    CreateSandboxScreen #cs-error { color: red; border: round red; padding: 0 1; height: auto; }
    """

    def __init__(self) -> None:
        super().__init__()

    def compose(self) -> ComposeResult:
        with VerticalScroll() as v:
            v.border_title = "create sandbox"
            yield Label("project folder")
            yield PathInput(placeholder="/home/user/my_project/...", id="cs-folder",
                            suggester=PathSuggester())
            yield Static("", id="cs-matches")
            yield Label("harness  [dim](→ open, ← choose)[/dim]")
            harnesses = imgc.list_harnesses() or ["pi"]
            yield HarnessSelect([(h, h) for h in harnesses], value=harnesses[0],
                                allow_blank=False, id="cs-harness")
            yield PlainCheckbox("egress gateway (use the egress gateway + network rules)", True,
                                id="cs-egress")
            yield PlainCheckbox("ipv6", False, id="cs-ipv6")
            yield Label("")
            yield Static("[b]enter[/b]: create   [b]esc[/b]: cancel   "
                         "[b]↑/↓[/b]: field   [b]tab/→[/b]: complete path   "
                         "[b]space[/b]: toggle", id="cs-actions")
            yield Static("", id="cs-error")

    def on_mount(self) -> None:
        self.query_one("#cs-folder", Input).focus()
        self._show_matches("")

    def _show_error(self, msg: str) -> None:
        self.query_one("#cs-error", Static).update(msg)

    def _show_matches(self, value: str) -> None:
        """List matching sub-directories under the folder input."""
        w = self.query_one("#cs-matches", Static)
        if not value:
            w.update("")
            return
        _, names = _dir_matches(value)
        if not names:
            w.update("")
            return
        shown = names[:_MAX_MATCHES]
        more = f"  … +{len(names) - len(shown)}" if len(names) > len(shown) else ""
        w.update("  " + "   ".join(n + "/" for n in shown) + more)

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "cs-folder":
            self._show_matches(event.value)

    def on_key(self, event) -> None:
        # While the harness list is open (or focus is on the picker), its own
        # enter/arrows are for choosing — don't create or change field.
        in_harness = isinstance(self.focused, (SelectOverlay, HarnessSelect))
        if event.key == "escape":
            if isinstance(self.focused, SelectOverlay):
                return  # escape just closes the list
            self.app.pop_screen()
        elif event.key == "enter":
            if in_harness:
                return
            self._create()
        elif event.key in ("up", "down"):
            if in_harness:
                return
            event.stop()
            if event.key == "up":
                self.focus_previous()
            else:
                self.focus_next()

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
