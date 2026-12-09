"""Config — right-pane sub-tab: what the selected sandbox's project wrote in
its harness config folder (/opt/<harness>: the global harness config with the
project's own layer on top).

    ENTRY                  FILES  CHANGE
    mcp.json                   1  changed
    npm                      214  changed
    sessions                  12  changed

``d`` undoes the selected entry: the project's copy is removed, the global one
(if any) applies again at the next start.
"""
from __future__ import annotations

from rich.markup import escape

from .. import paths, state
from ..controllers import config_changes as cc
from ..widgets.navigable_table import NavigableDataTable


class ConfigTable(NavigableDataTable):
    BINDINGS = [
        ("d", "undo_entry", "undo"),
    ]

    _COL_SPECS = [
        ("ENTRY", "dynamic", 30, 2),
        ("FILES", "fixed", 6),
        ("CHANGE", "dynamic", 12, 1),
    ]

    def __init__(self) -> None:
        super().__init__(cursor_type="row", id="config-table")
        self._profile_id = ""
        self._entries: list = []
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
        return "config"

    def refresh_entries(self) -> None:
        prof = self._profile()
        cur = self.cursor_row
        self.clear()
        try:
            self._entries = cc.entries(prof.id, prof.harness) if prof else []
        except OSError:
            self._entries = []
        if not self._entries:
            self.add_row("[dim]no changes — the project uses the global config[/dim]" if prof
                         else "[dim]no sandbox selected[/dim]", "", "")
            return
        for e in self._entries:
            self.add_row(escape(e.name), str(e.files), e.kind)
        if cur is not None:
            self.move_cursor(row=min(cur, len(self._entries) - 1))

    def _selected(self):
        i = self.cursor_row
        return self._entries[i] if self._entries and i is not None and 0 <= i < len(self._entries) else None

    def _refocus(self, _=None) -> None:
        self.app.call_after_refresh(self.focus)

    def action_undo_entry(self) -> None:
        prof, e = self._profile(), self._selected()
        if prof is None or e is None:
            return
        from .build_images import ConfirmScreen

        def do():
            try:
                cc.undo(prof.id, prof.harness, e.name)
            except (RuntimeError, OSError) as err:
                self.app.show_banner(escape(str(err)), error=True, owner=self)
                return
            self.refresh_entries()
            self.app.notify(f"{e.name}: undone — the global version applies at the next start")

        where = paths.shown(cc.layout(prof.id, prof.harness).upper)
        self.app.push_screen(ConfirmScreen("undo config change", [e.name], on_confirm=do,
                                           header=f"Remove the project's copy from {where}? "
                                                  "The global version (if any) applies again.",
                                           footer=""),
                             callback=self._refocus)
