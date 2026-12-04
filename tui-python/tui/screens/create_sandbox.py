"""Create Sandbox popup.

Layout: one aligned row per field (fixed label column + field), and a single
reserved status line under the folder field that shows — in this order — an
error, the matching sub-directories, or a dim hint. The dialog never changes
size.

    Project folder  /home/user/my_project/photo_mer
                    photo_merge/  photo_merge_old/
    Harness         pi                              ▼
    Egress gateway  [x]  route traffic through the egress gateway + rules
    IPv6            [ ]

    enter create · esc cancel · ↑/↓ field · tab/→ complete · space toggle

Keys: ↑/↓ move between fields; tab or → accepts the inline path completion;
the harness picker opens with → and closes with ← (taking the highlighted
value); space toggles a checkbox; enter creates.

On create the profile is registered and the start command is copied to the
clipboard (same as starting an existing sandbox) — the TUI does not exit.
"""
from __future__ import annotations

import os
import shlex
from pathlib import Path

from rich.markup import escape
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.content import Content
from textual.suggester import Suggester
from textual.widgets import Checkbox, Input, Label, Select, Static
from textual.widgets._select import SelectOverlay

from .. import paths, reuse, state
from ..controllers import images as imgc
from ..controllers import sandbox as sbc
from ..widgets.popup import Popup

_MAX_MATCHES = 6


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
    """Checkbox drawn as a simple ``[x]`` / ``[ ]``. Only space toggles —
    enter is left for the form (create)."""

    inherit_bindings = False
    BINDINGS = [Binding("space", "toggle_button", "toggle", show=False)]

    DEFAULT_CSS = """
    PlainCheckbox { border: none; padding: 0; height: 1; background: transparent; width: 1fr; }
    PlainCheckbox:focus { border: none; background: $boost; }
    PlainCheckbox > .toggle--label { color: $text-muted; }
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


class CreateSandboxScreen(Popup):
    DEFAULT_CSS = """
    CreateSandboxScreen { align: center middle; }
    CreateSandboxScreen > Vertical {
        width: 80; height: auto; border: round $primary; padding: 1 2;
        background: $surface;
    }
    CreateSandboxScreen .row { height: 1; margin-bottom: 1; }
    CreateSandboxScreen .row.tight { margin-bottom: 0; }
    CreateSandboxScreen .label { width: 17; color: $text-muted; }
    CreateSandboxScreen .row:focus-within > .label { color: $accent; text-style: bold; }
    CreateSandboxScreen .field { width: 1fr; }
    CreateSandboxScreen Input.field { background: $boost; }
    CreateSandboxScreen Input.field:focus { background: $panel; }
    CreateSandboxScreen #cs-status-row { height: 1; margin-bottom: 1; }
    CreateSandboxScreen #cs-status-pad { width: 17; }
    CreateSandboxScreen #cs-status { width: 1fr; color: $text-muted; }
    CreateSandboxScreen #cs-status.error { color: $error; }
    CreateSandboxScreen #cs-keys { color: $text-muted; margin-top: 1; }
    """

    def compose(self) -> ComposeResult:
        harnesses = imgc.list_harnesses() or ["pi"]
        with Vertical() as v:
            v.border_title = "create sandbox"
            with Horizontal(classes="row tight"):
                yield Label("Project folder", classes="label")
                yield PathInput(placeholder="/home/user/my_project/...", id="cs-folder",
                                suggester=PathSuggester(), compact=True, classes="field")
            with Horizontal(id="cs-status-row"):
                yield Static("", id="cs-status-pad")
                yield Static("", id="cs-status")
            with Horizontal(classes="row"):
                yield Label("Harness", classes="label")
                yield HarnessSelect([(h, h) for h in harnesses], value=harnesses[0],
                                    allow_blank=False, compact=True, id="cs-harness",
                                    classes="field")
            with Horizontal(classes="row"):
                yield Label("Egress gateway", classes="label")
                yield PlainCheckbox("route traffic via the gateway + network rules",
                                    True, id="cs-egress", classes="field")
            with Horizontal(classes="row tight"):
                yield Label("IPv6", classes="label")
                yield PlainCheckbox("", False, id="cs-ipv6", classes="field")
            yield Static("[b]enter[/b] create · [b]esc[/b] cancel · [b]↑/↓[/b] field · "
                         "[b]tab/→[/b] complete · [b]space[/b] toggle · "
                         "[b]→/←[/b] open/choose harness", id="cs-keys")

    def on_mount(self) -> None:
        self.query_one("#cs-folder", Input).focus()
        self._status("")

    # ---- the single status line under the folder field ----
    def _status(self, value: str, error: str = "") -> None:
        w = self.query_one("#cs-status", Static)
        w.set_class(bool(error), "error")
        if error:
            w.update(f"✗ {escape(error)}")
            return
        if not value:
            w.update("type a path — tab completes, matching folders show here")
            return
        _, names = _dir_matches(value)
        if not names:
            w.update("no matching folders")
            return
        shown = names[:_MAX_MATCHES]
        more = f"  +{len(names) - len(shown)} more" if len(names) > len(shown) else ""
        w.update("  ".join(escape(n) + "/" for n in shown) + more)

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "cs-folder":
            self._status(event.value)

    def on_key(self, event) -> None:
        # Enter creates — except while choosing a harness (enter picks it).
        if event.key == "enter" and not isinstance(self.focused, (SelectOverlay, HarnessSelect)):
            event.stop()
            self._create()

    def _create(self) -> None:
        folder = self.query_one("#cs-folder", Input).value.strip()
        harness = self.query_one("#cs-harness", Select).value
        egress = self.query_one("#cs-egress", Checkbox).value
        ipv6 = self.query_one("#cs-ipv6", Checkbox).value

        if not folder:
            self._status("", "project folder is required")
            return
        p = Path(folder).expanduser()
        if not p.is_dir():
            self._status(folder, f"not a directory: {p}")
            return
        if reuse.inside_sandbox_dir(p, paths.env()):
            self._status(folder, f"{p} is inside the sandbox folder — choose a folder outside it")
            return

        prof = state.register(str(p), harness, flags={"ipv6": ipv6, "bypass_egress": not egress})
        cmd = f"cd {shlex.quote(str(prof.project_path))} && " + shlex.join(sbc.start_argv(prof))
        self.dismiss()
        # Same as starting an existing sandbox: copy the start command (the
        # user pastes it into their own console) and refresh the list.
        self.app.notify(f"created [b]{escape(prof.project_name)}[/b]")
        self.app._copy_cmd(cmd)
        self.app._refresh_status()
