"""Persist — right-pane sub-tab: what the selected sandbox keeps across starts.

    STATE      NAME               CONTAINER PATH                    FROM      NOTE
    kept       pi-web-access/     /opt/pi-agent/pi-web-access/      harness
    kept       my-cache/          /opt/pi-agent/my-cache/           project
    not kept   ext-state/         /opt/pi-agent/ext-state/          last run  12 files, 340 KB

"not kept" rows come from the start script's report of the last run (what Pi
wrote in /opt/pi-agent that was lost). ``a`` adds the selected suggestion to
the project's persist.conf; ``c`` creates an entry by hand; ``d`` removes a
project entry (harness defaults live in <harness>/persist.conf and are edited
there). Every change is checked with the start script's own rules first and
applies at the sandbox's next start.
"""
from __future__ import annotations

from rich.markup import escape
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import Checkbox, Input

from .. import theme
from .. import paths, state
from ..controllers import persist as pc
from ..widgets.assist_input import AssistInput
from ..widgets.form import ActionPanel, PlainCheckbox, row
from ..widgets.navigable_table import NavigableDataTable
from ..widgets.popup import Popup

_STATE = {"harness": ("kept", "success"), "project": ("kept", "success"),
          "suggested": ("not kept", "warning")}   # (label, colour role)
_FROM = {"harness": "harness", "project": "project", "suggested": "last run"}


class PersistForm(Popup):
    """c: a persist entry by hand."""

    def __init__(self, on_save) -> None:
        super().__init__()
        self._on_save = on_save   # (name, path, folder) -> None; may raise ValueError

    def compose(self) -> ComposeResult:
        from .. import reuse
        with Vertical(classes="popup-box") as v:
            v.border_title = "create persist entry"
            yield row("Store name", Input(id="pf-name", compact=True, classes="field",
                                          placeholder="e.g. my-cache"))
            # The placeholder is a real value: tab in the empty field fills it.
            base = f"{reuse.CONTAINER_AGENT_DIR}/"
            yield row("Container path", AssistInput(id="pf-path", compact=True, classes="field",
                                                    placeholder=base, fill=base))
            yield row("Folder", PlainCheckbox("", True, id="pf-folder"))
            yield ActionPanel(("enter", "create"), ("space", "toggle"), nav=True)

    def on_mount(self) -> None:
        self.query_one("#pf-name").focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        # Fill the container path from the name until the user edits it.
        from .. import reuse
        if event.input.id == "pf-name":
            p = self.query_one("#pf-path", Input)
            if not p.value or p.value.startswith(reuse.CONTAINER_AGENT_DIR + "/") and \
                    getattr(self, "_auto", True):
                p.value = f"{reuse.CONTAINER_AGENT_DIR}/{event.value.strip()}" if event.value.strip() else ""
                self._auto = True
        elif event.input.id == "pf-path" and self.focused is event.input:
            self._auto = False

    def submit(self) -> None:
        name = self.query_one("#pf-name", Input)
        path = self.query_one("#pf-path", Input)
        try:
            self._on_save(name.value, path.value, self.query_one("#pf-folder", Checkbox).value)
        except ValueError as e:
            msg = str(e)
            self.show_error(msg, name if ("store" in msg or "name" in msg) and "path" not in msg else path)
            return
        self.dismiss()


class PersistTable(NavigableDataTable):
    BINDINGS = [
        ("a", "add_suggestion", "add"),
        ("c", "create_entry", "create"),
        ("d", "delete_entry", "delete"),
    ]

    _COL_SPECS = [
        ("STATE", "fixed", 9),
        ("NAME", "dynamic", 18, 1),
        ("CONTAINER PATH", "dynamic", 30, 2),
        ("FROM", "fixed", 8),
        ("NOTE", "dynamic", 18, 1),
    ]

    def __init__(self) -> None:
        super().__init__(cursor_type="row", id="persist-table")
        self._profile_id = ""
        self._entries: list[pc.Entry] = []
        self._fit_w = None

    def on_mount(self) -> None:
        self.on_left = lambda: self.app._focus_right_pane()
        self.on_right = lambda: self.app._focus_right_pane()
        self.on_up = lambda: self.app._focus_right_pane()
        for key, _kind, w, *_ in self._COL_SPECS:
            self.add_column(key, width=w, key=key)
        self._fit_columns()

    def _fit_columns(self) -> None:
        from ..textutil import fit_columns
        w = self.size.width
        if not w or w == self._fit_w:
            return
        self._fit_w = w
        fit_columns(self, w, self._COL_SPECS)
        self.refresh_entries()

    def on_resize(self, event) -> None:
        self._fit_columns()

    def _profile(self) -> state.Profile | None:
        return next((p for p in state.load() if p.id == self._profile_id), None)

    def set_profile(self, profile_id: str) -> None:
        if profile_id == self._profile_id:
            return
        self._profile_id = profile_id
        self.refresh_entries()

    def refresh_view(self) -> str:
        """F5 (App.action_refresh)."""
        self.refresh_entries()
        return "persist"

    def refresh_entries(self, select: str | None = None, by_position: bool = False) -> None:
        """Reload. Cursor: on `select`, else on the same entry, or with
        `by_position` (after a delete) at the same position / the last row."""
        from ..textutil import wrap_cell
        prof = self._profile()
        cur = self.cursor_row
        prev = self._entries[cur].name if self._entries and cur is not None and cur < len(self._entries) else None
        self.clear()
        self._entries = pc.entries(prof.id, prof.harness) if prof else []
        if not self._entries:
            self.add_row("", "[dim]nothing persisted — press c to create an entry[/dim]" if prof
                         else "[dim]no sandbox selected[/dim]", "", "", "")
            return
        cw = lambda k: (self.columns[k].width or 20)
        for e in self._entries:
            label, role = _STATE[e.source]
            color = theme.c(role)
            s = "/" if e.folder else ""
            cells = [wrap_cell(e.name + s, cw("NAME")), wrap_cell(e.path + s, cw("CONTAINER PATH")),
                     _FROM[e.source], wrap_cell(e.note, cw("NOTE"))]
            h = max(c.count("\n") + 1 for c in cells)
            self.add_row(f"[{color}]{label}[/{color}]", *[escape(c) for c in cells], height=h)
        want = None if by_position else (select or prev)
        idx = next((i for i, e in enumerate(self._entries) if e.name == want), None)
        if idx is None and cur is not None:
            idx = min(cur, len(self._entries) - 1)
        if idx is not None:
            self.move_cursor(row=idx)

    def _selected(self) -> pc.Entry | None:
        i = self.cursor_row
        return self._entries[i] if self._entries and i is not None and 0 <= i < len(self._entries) else None

    def _refocus(self, _=None) -> None:
        self.app.call_after_refresh(self.focus)

    def _saved(self, name: str | None, what: str) -> None:
        """Reload; select `name` (added) or, with None (deleted), keep the
        cursor's position (the last row if that position is gone)."""
        self.refresh_entries(select=name, by_position=name is None)
        self.app.notify(f"{what} — applies at the sandbox's next start")

    def action_add_suggestion(self) -> None:
        prof, e = self._profile(), self._selected()
        if prof is None:
            return
        if e is None or e.source != "suggested":
            self.app.show_banner("Select a [b]not kept[/b] row to add it, or create an entry.",
                                 [("c", "create one", self.action_create_entry)], owner=self)
            return
        try:
            pc.add(prof.id, prof.harness, e.name, e.path, e.folder)
        except ValueError as err:
            self.app.show_banner(escape(str(err)), error=True, owner=self)
            return
        self._saved(e.name, f"{e.name} will be kept")

    def action_create_entry(self) -> None:
        prof = self._profile()
        if prof is None:
            return

        def save(name, path, folder):
            pc.add(prof.id, prof.harness, name, path, folder)
            self._saved(name.strip().rstrip("/"), f"{name.strip()} will be kept")

        self.app.push_screen(PersistForm(save), callback=self._refocus)

    def action_delete_entry(self) -> None:
        prof, e = self._profile(), self._selected()
        if prof is None or e is None:
            return
        if e.source == "harness":
            self.app.show_banner(f"Harness defaults are set in [b]{escape(paths.shown(pc.harness_conf(prof.harness)))}[/b].",
                                 owner=self)
            return
        if e.source != "project":
            return
        from .build_images import ConfirmScreen

        def do():
            try:
                pc.delete(prof.id, prof.harness, e.name)
            except ValueError as err:
                self.app.show_banner(escape(str(err)), error=True, owner=self)
                return
            self._saved(None, f"{e.name} won't be kept (its saved data stays on disk)")

        self.app.push_screen(ConfirmScreen("delete persist entry", [e.line], on_confirm=do,
                                           header="Stop keeping this entry? The saved data stays in "
                                                  f"{pc.project_dir(prof.id, prof.harness)}.",
                                           footer=""),
                             callback=self._refocus)
