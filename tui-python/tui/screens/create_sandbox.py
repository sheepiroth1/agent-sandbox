"""Create Sandbox popup.

    ╭ create sandbox ─────────────────────────────────────────────────╮
    │ Project folder            /home/user/my_proj                    │
    │                           ┌─────────────────────────────┐       │  folder dropdown:
    │                           │ my_project/                 │       │  ↓ enters it, ↑/↓ move,
    │                           │ my_project_old/             │       │  space/tab pick (closes),
    │                           └─────────────────────────────┘       │  keep typing afterwards
    │ Harness                   pi                              ▼     │  space opens, space picks
    │ Route via Egress Gateway  [x]                                   │  space toggles
    │ Enable IPv6               [ ]                                   │
    │                                                                 │
    │ enter:create  space:toggle/select                               │
    ╰─────────────────────────────────────────────────────────────────╯

The folder field is an AssistInput (widgets/assist_input.py): it starts empty
with ``/home/<user>`` as the placeholder and tab fills it in; the ghost text is
the common prefix of the matching folders, which tab accepts; with nothing to
accept tab moves on. In the dropdown, space or tab picks. While the folder
list or the harness list is open, enter does nothing (a hint says
"tab/space: select • esc: close list") - it never submits a form the user thinks is picking. Errors appear in a red box directly above the field, over the row above (the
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
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.suggester import Suggester
from textual.widgets import Checkbox, Input, Select, Static

from .. import paths, reuse, state
from ..controllers import images as imgc
from ..widgets.assist_input import AssistInput
from ..widgets.form import ActionPanel, PlainCheckbox, SpaceSelect, assist_row, row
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


def folder_candidates(value: str) -> list[tuple[str, str]]:
    """Dropdown matches for the folder field: the sub-folders matching what's
    typed; for an empty field (↓) the folders in the home dir."""
    if not value:
        value = HOME + "/"
    parent, _, names = _dir_matches(value)
    return [(n + "/", parent + n + "/") for n in names]


class CreateSandboxScreen(Popup):
    def __init__(self, profile: state.Profile | None = None) -> None:
        super().__init__()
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
                yield assist_row("Project folder", AssistInput(
                    placeholder=HOME, fill=HOME + "/", id="cs-folder",
                    suggester=PathSuggester(), candidates=folder_candidates,
                    compact=True, classes="field"), id="cs-folder-box")
            yield row("Harness", SpaceSelect([(h, h) for h in harnesses], value=harness,
                                             id="cs-harness", classes="field"))
            yield row("Route via Egress Gateway",
                      PlainCheckbox("", not flags.get("bypass_egress", False), id="cs-egress"))
            yield row("Enable IPv6", PlainCheckbox("", bool(flags.get("ipv6", False)), id="cs-ipv6"))
            yield ActionPanel(("enter", "save" if prof else "create"), ("space", "toggle/select"),
                              nav=True)

    def on_mount(self) -> None:
        if self._profile:
            self.query_one("#cs-harness").focus()
        else:
            self.query_one("#cs-folder", Input).focus()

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
            self.show_error(f"not a directory: {paths.shown(p)}", inp)
            return
        if reuse.inside_sandbox_dir(p, paths.env()):
            self.show_error(f"{paths.shown(p)} is inside the sandbox folder (a no-go area) - "
                            f"choose a folder outside it", inp)
            return
        prof = state.register(str(p), harness, flags=flags)
        self.dismiss()
        self.app.notify(f"created [b]{escape(prof.project_name)}[/b] - space starts it")
        self.app._refresh_status(select=prof.id)
