"""Create Sandbox popup.

    ╭ create sandbox ─────────────────────────────────────────────────╮
    │ Project folder            /home/user/my_proj                    │
    │                           ┌─────────────────────────────┐       │  folder dropdown:
    │                           │ my_project/                 │       │  ↓ enters it, ↑/↓ move,
    │                           │ my_project_old/             │       │  space/enter pick (closes),
    │                           └─────────────────────────────┘       │  keep typing afterwards
    │ Harness                   pi                              ▼     │  space opens, space picks
    │ Route via Egress Gateway  [x]                                   │  space toggles
    │ Enable IPv6               [ ]                                   │
    │                                                                 │
    │ enter:create  space:toggle/select                               │
    ╰─────────────────────────────────────────────────────────────────╯

The folder field starts empty with ``/home/<user>`` as the placeholder; tab on
the empty field fills it in. Tab also completes the common prefix of the
matching folders; in the dropdown, space or tab picks (enter never picks - it
creates). Errors appear in a red box under the field, over the rows below (the
form doesn't shift). On create the profile is registered and the list
refreshes; nothing is copied (space on the new row copies the start command).

Edit mode (``e`` on the sandbox list, ``CreateSandboxScreen(profile)``): the
folder is fixed; harness, egress gateway and IPv6 can change. The new
settings apply the next time the sandbox starts.
"""
from __future__ import annotations

import os
from pathlib import Path

from rich.markup import escape
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.suggester import Suggester
from textual.widgets import Checkbox, Input, OptionList, Select, Static
from textual.widgets.option_list import Option

from .. import paths, reuse, state
from ..controllers import images as imgc
from ..widgets.form import ActionPanel, PlainCheckbox, SpaceSelect, row
from ..widgets.popup import Popup

_MAX_MATCHES = 8
HOME = str(Path.home())


def _dir_matches(value: str) -> tuple[str, str, list[str]]:
    """(parent dir as typed, typed basename, sorted matching sub-directory
    names). Hidden dirs are only listed once the user types a leading dot."""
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
    typed_parent = value[: len(value) - len(base)] if base else value
    return typed_parent, base, names


class PathSuggester(Suggester):
    """Inline (faded) completion: the common prefix of the matching folders."""

    def __init__(self) -> None:
        super().__init__(use_cache=False, case_sensitive=True)

    async def get_suggestion(self, value: str) -> str | None:
        if not value:
            return None
        _, base, names = _dir_matches(value)
        if not names:
            return None
        completion = names[0] + "/" if len(names) == 1 else os.path.commonprefix(names)
        if len(completion) <= len(base):
            return None
        return value + completion[len(base):]


class FolderDropdown(OptionList):
    """Matching folders under the path input (an overlay, like Select's).
    ↑ on the first option goes back to the input; space or tab picks. enter
    never picks — it creates (the Popup closes the list and submits)."""

    BINDINGS = [Binding("space", "select", "pick", show=False),
                Binding("tab", "select", "pick", show=False, priority=True)]
    DEFAULT_CSS = """
    FolderDropdown {
        display: none; overlay: screen; constrain: none inside;
        width: 1fr; height: auto; max-height: 10;
        border: round $accent; background: $panel; padding: 0;
    }
    FolderDropdown.-open { display: block; }
    """

    def close_dropdown(self) -> bool:
        self.remove_class("-open")
        self.screen.query_one("#cs-folder", Input).focus()
        return True

    async def _on_key(self, event: events.Key) -> None:
        if event.key == "up" and (self.highlighted or 0) == 0:
            event.stop(); event.prevent_default()
            self.screen.query_one("#cs-folder", Input).focus()
            return
        await super()._on_key(event)


class PathInput(Input):
    """Folder input: tab fills the placeholder (home) when empty, else accepts
    the inline completion; ↓ enters the dropdown when it's open."""

    async def _on_key(self, event: events.Key) -> None:
        dd = self.screen.query_one(FolderDropdown)
        if event.key == "tab":
            if not self.value:
                event.stop(); event.prevent_default()
                self.value = HOME + "/"
                self.cursor_position = len(self.value)
                return
            if self._suggestion and self._suggestion != self.value:
                event.stop(); event.prevent_default()
                self.value = self._suggestion
                self.cursor_position = len(self.value)
                return
        if event.key == "down" and dd.has_class("-open"):
            event.stop(); event.prevent_default()
            dd.highlighted = 0
            dd.focus()
            return
        await super()._on_key(event)

    def close_dropdown(self) -> bool:
        dd = self.screen.query_one(FolderDropdown)
        if dd.has_class("-open"):
            dd.remove_class("-open")
            return True
        return False


class CreateSandboxScreen(Popup):
    DEFAULT_CSS = """
    CreateSandboxScreen #cs-folder-box { width: 1fr; height: auto; margin-bottom: 1; }
    CreateSandboxScreen #cs-folder-box > .row { margin-bottom: 0; }
    CreateSandboxScreen #cs-dropdown { margin-left: 26; }
    """

    def __init__(self, profile: state.Profile | None = None) -> None:
        super().__init__()
        self._suppress_dropdown = False
        self._profile = profile          # set = edit an existing sandbox

    def compose(self) -> ComposeResult:
        harnesses = imgc.list_harnesses() or ["pi"]
        prof = self._profile
        flags = prof.flags if prof else {}
        harness = harnesses[0]
        if prof:
            if prof.harness not in harnesses:
                harnesses = [prof.harness, *harnesses]
            harness = prof.harness
        with Vertical(classes="popup-box") as v:
            v.border_title = f"edit sandbox {prof.project_name}" if prof else "create sandbox"
            if prof:
                yield row("Project folder", Static(escape(prof.project_path), classes="value"))
            else:
                with Vertical(id="cs-folder-box"):
                    yield row("Project folder",
                              PathInput(placeholder=HOME, id="cs-folder", select_on_focus=False,
                                        suggester=PathSuggester(), compact=True, classes="field"))
                    yield FolderDropdown(id="cs-dropdown")
            yield row("Harness", SpaceSelect([(h, h) for h in harnesses], value=harness,
                                             id="cs-harness", classes="field"))
            yield row("Route via Egress Gateway",
                      PlainCheckbox("", not flags.get("bypass_egress", False), id="cs-egress"))
            yield row("Enable IPv6", PlainCheckbox("", bool(flags.get("ipv6", False)), id="cs-ipv6"))
            yield ActionPanel(("enter", "save" if prof else "create"), ("space", "toggle/select"))

    def on_mount(self) -> None:
        if self._profile:
            self.query_one("#cs-harness").focus()
        else:
            self.query_one("#cs-folder", Input).focus()

    # ---- folder dropdown ----
    def _dropdown(self) -> FolderDropdown:
        return self.query_one(FolderDropdown)

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id != "cs-folder":
            return
        dd = self._dropdown()
        if self._suppress_dropdown:      # just picked an option: stay closed
            self._suppress_dropdown = False
            dd.remove_class("-open")
            return
        _, _, names = _dir_matches(event.value) if event.value else ("", "", [])
        dd.clear_options()
        if not names:
            dd.remove_class("-open")
            return
        dd.add_options([Option(escape(n) + "/", id=n) for n in names[:_MAX_MATCHES]])
        if len(names) > _MAX_MATCHES:
            dd.add_option(Option(f"[dim]… {len(names) - _MAX_MATCHES} more — keep typing[/dim]",
                                 disabled=True))
        dd.add_class("-open")

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option_list.id != "cs-dropdown" or event.option.id is None:
            return
        inp = self.query_one("#cs-folder", Input)
        parent, _, _ = _dir_matches(inp.value)
        self._suppress_dropdown = True
        inp.value = parent + event.option.id + "/"
        inp.cursor_position = len(inp.value)
        self._dropdown().remove_class("-open")
        inp.focus()

    def on_descendant_blur(self, event) -> None:
        # Close the dropdown once focus leaves both the input and the list.
        if self._profile:
            return

        def check():
            if self.focused not in (self.query_one("#cs-folder"), self._dropdown()):
                self._dropdown().remove_class("-open")
        self.call_after_refresh(check)

    # ---- create ----
    def submit(self) -> None:
        harness = self.query_one("#cs-harness", Select).value
        egress = self.query_one("#cs-egress", Checkbox).value
        ipv6 = self.query_one("#cs-ipv6", Checkbox).value
        flags = {"ipv6": ipv6, "bypass_egress": not egress}
        if self._profile:
            prof = state.register(self._profile.project_path, harness, flags=flags)
            self.dismiss()
            self.app.notify(f"saved [b]{escape(prof.project_name)}[/b] - applies at its next start")
            self.app._refresh_status()
            return
        inp = self.query_one("#cs-folder", Input)
        folder = inp.value.strip()
        if not folder:
            self.show_error("choose a project folder", inp)
            return
        p = Path(folder).expanduser()
        if not p.is_dir():
            self.show_error(f"not a directory: {p}", inp)
            return
        if reuse.inside_sandbox_dir(p, paths.env()):
            self.show_error(f"{p} is inside the sandbox folder (a no-go area) - "
                            f"choose a folder outside it", inp)
            return
        prof = state.register(str(p), harness, flags=flags)
        self.dismiss()
        self.app.notify(f"created [b]{escape(prof.project_name)}[/b] - space starts it")
        self.app._refresh_status(select=prof.id)
