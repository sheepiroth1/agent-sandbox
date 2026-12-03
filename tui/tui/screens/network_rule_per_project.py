"""Network Rules — per-project right tab + add/edit form.

Renders the merged baseline∪project allowlist as **collapsable bound units**:
overlapping rules group into a bound; collapsed shows only the most-permissive
(superset) rule with a `>` gutter arrow; `→` expands to show the members
(also sorted by the active column); `←` collapses. Sorting orders units by
their superset's value; a bound never splits across the table.
"""
from __future__ import annotations

from dataclasses import dataclass

from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import DataTable, Input, Label, Static

from ..controllers import allowlist as al
from ..textutil import wrap_cell, wrap_lines
from ..widgets.navigable_table import NavigableDataTable


COLS = ["SOURCE", "ENTRY", "PORTS", "FILE"]


def _wrap_host(host: str, width: int, highlight: str = "") -> str:
    """Wrap a host/cidr to ``width`` breaking at dots (cleaner than mid-token
    hard breaks). If ``highlight`` is set and ``host`` ends with it, the common
    suffix is underlined so expanded members show what they share."""
    text = str(host)
    if len(text) <= width:
        lines = [text]
    else:
        # Break at dot boundaries (keep the trailing dot on the upper line).
        parts = text.split(".")
        lines, cur = [], ""
        for i, p in enumerate(parts):
            piece = p + ("." if i < len(parts) - 1 else "")
            if not cur or len(cur) + len(piece) <= width:
                cur += piece
            else:
                lines.append(cur)
                cur = piece
        if cur:
            lines.append(cur)
    out = []
    for ln in lines:
        if len(ln) <= width:
            out.append(ln)
        else:
            out.extend(wrap_lines(ln, width))
    rendered = "\n".join(out)
    if highlight and rendered.endswith(highlight):
        rendered = rendered[: -len(highlight)] + f"[bold]{highlight}[/bold]"
    return rendered
_COL_W = {"arrow": 1, "SOURCE": 9, "ENTRY": 24, "PORTS": 10, "FILE": 22}
# (key, kind, base_width[, weight]) — dynamic columns fill the available width.
_COL_SPECS = [
    ("arrow", "fixed", 1),
    ("SOURCE", "fixed", 9),
    ("PORTS", "fixed", 10),
    ("ENTRY", "dynamic", 24, 2),
    ("FILE", "dynamic", 18, 1),
]


@dataclass
class _DisplayRow:
    bound_idx: int
    rule: al.Rule
    arrow: str  # ">" | "v" | " "


def _col_value(r: al.Rule, col: str, all_rules: list[al.Rule]) -> str:
    if col == "SOURCE":
        return r.source
    if col == "ENTRY":
        return r.host
    if col == "PORTS":
        return r.ports or ""
    if col == "FILE":
        return al.file_for(r)
    return ""


class RuleFormScreen(ModalScreen):
    """Add/edit a project rule. type = domain | ip | ip-cidr."""

    DEFAULT_CSS = """
    RuleFormScreen { align: center middle; }
    RuleFormScreen VerticalScroll { width: 64; height: auto; max-height: 80%; border: round cyan; padding: 1 2; }
    """

    def __init__(self, project_id: str, kind: str = "domain", entry: str = "", ports: str = "",
                 editing: bool = False, on_save=None) -> None:
        super().__init__()
        self.project_id = project_id
        self.kind = kind
        self.entry = entry
        self.ports = ports
        self.editing = editing
        self.on_save = on_save

    def compose(self) -> ComposeResult:
        with VerticalScroll() as v:
            v.border_title = ("edit" if self.editing else "add") + " rule - project"
            yield Label("type    (d)omain  (i)p  (c)idr")
            yield Input(value=self.kind, id="rf-kind")
            yield Label("entry")
            yield Input(value=self.entry, id="rf-entry")
            yield Label("ports")
            yield Input(value=self.ports, id="rf-ports")
            yield Label("", id="rf-overlap")
            yield Static("[dim]enter:save   esc:cancel[/dim]")

    def on_mount(self) -> None:
        self.query_one("#rf-entry", Input).focus()

    def _current_entry(self) -> tuple[str, str, str]:
        kind = self.query_one("#rf-kind", Input).value.strip().lower()
        k = {"d": "domain", "i": "ip", "c": "ip-cidr"}.get(kind, kind)
        entry = self.query_one("#rf-entry", Input).value.strip()
        ports = self.query_one("#rf-ports", Input).value.strip()
        return k, entry, ports

    def _update_overlap(self) -> None:
        k, entry, ports = self._current_entry()
        if not entry:
            self.query_one("#rf-overlap", Label).update("overlap: -")
            return
        full = f"{entry}:{ports}" if ports else entry
        rules = al.merged_view(self.project_id)
        try:
            if k in ("ip", "ip-cidr"):
                net, pset, _ = al.parse_ip_port_entry(full)
                from ..reuse import format_port_spec
                r = al.Rule("project", "ip", full, str(net), format_port_spec(pset) if pset else "")
            else:
                host = al.normalize_domain(entry)
                r = al.Rule("project", "domain", full, host, ports)
        except ValueError as e:
            self.query_one("#rf-overlap", Label).update(f"[red]invalid: {e}[/red]")
            return
        ov = al.overlap_for(r, rules)
        self.query_one("#rf-overlap", Label).update(f"overlap: {ov}")

    def on_input_changed(self, event: Input.Changed) -> None:
        self._update_overlap()

    def on_key(self, event) -> None:
        if event.key == "escape":
            self.dismiss()
        elif event.key == "enter":
            self._save()

    def _save(self) -> None:
        k, entry, ports = self._current_entry()
        if not entry:
            self.app.notify("entry is empty", severity="warning")
            return
        full = f"{entry}:{ports}" if ports else entry
        try:
            if k in ("ip", "ip-cidr"):
                al.parse_ip_port_entry(full)
            else:
                al.normalize_domain(entry)
        except ValueError as e:
            self.app.notify(f"invalid entry: {e}", severity="error")
            return
        kind = "ip" if k in ("ip", "ip-cidr") else "domain"
        if self.on_save:
            self.on_save(kind, full)
        self.dismiss()


class NetworkRules(NavigableDataTable):
    """Per-project merged allowlist with collapsable bound units."""

    BINDINGS = [
        ("a", "add_rule", "add"),
        ("e", "edit_rule", "edit"),
        ("d", "delete_rule", "delete"),
        ("space", "toggle_expand", "toggle expand/collapse"),
        ("A", "toggle_all", "expand/collapse all"),
    ]

    def __init__(self) -> None:
        super().__init__(cursor_type="row", id="rules-table")
        self._project_id = ""
        self._bounds: list[al.Bound] = []
        self._row_map: list[_DisplayRow] = []
        self._expanded: set[str] = set()
        self._sort_col = "ENTRY"
        self._sort_rev = False
        self._rendering = False  # re-entrancy guard for refresh_rules → render
        self._suppress_cursor_scroll = False  # suppress async auto-scroll in _render

    def _scroll_cursor_into_view(self, *args, **kwargs) -> None:
        # The cursor_coordinate watcher schedules this async, which would yank
        # the viewport back to the cursor after the user wheel-scrolls. Suppress
        # it during _render (which restores scroll_y itself).
        if getattr(self, "_suppress_cursor_scroll", False):
            return
        super()._scroll_cursor_into_view(*args, **kwargs)

    def on_mount(self) -> None:
        # Arrows at an edge hand focus to the right-pane tab bar (UP/LEFT/RIGHT)
        # so the user can switch sub-tabs or exit to the sandbox. Expand/collapse
        # is via spacebar (toggle) / A (toggle all) — NOT arrows, which are
        # navigation.
        self.on_left = lambda: self.app._focus_right_pane()
        self.on_right = lambda: self.app._focus_right_pane()
        self.on_up = lambda: self.app._focus_right_pane()
        self.add_column(" ", width=_COL_W["arrow"], key="arrow")
        self.add_column("SOURCE", width=_COL_W["SOURCE"], key="SOURCE")
        self.add_column("ENTRY", width=_COL_W["ENTRY"], key="ENTRY")
        self.add_column("PORTS", width=_COL_W["PORTS"], key="PORTS")
        self.add_column("FILE", width=_COL_W["FILE"], key="FILE")
        self._fit_columns()

    def _col_width(self, key: str) -> int:
        """Current rendered width of a column (falls back to the base width)."""
        try:
            col = self.columns.get(key)
            if col is not None and col.width:
                return col.width
        except Exception:
            pass
        return _COL_W.get(key, 20)

    def _fit_columns(self) -> None:
        """Size dynamic columns (ENTRY, FILE) to fill the right pane."""
        from ..textutil import fit_columns
        w = self.size.width
        if not w:
            return
        fit_columns(self, w, _COL_SPECS)
        if self._project_id:
            self._render(keep_bound=self._current_bound_idx())

    def on_resize(self, event) -> None:
        self._fit_columns()

    def set_project(self, project_id: str) -> None:
        # No-op when the project hasn't changed — avoids the render →
        # move_cursor → RowHighlighted → set_project feedback storm.
        if project_id == self._project_id:
            return
        self._project_id = project_id
        self.refresh_rules()

    def refresh_rules(self) -> None:
        if not self._project_id:
            self.clear()
            self._bounds = []
            self._row_map = []
            return
        if self._rendering:
            return
        self._rendering = True
        try:
            # Remember current bound so we can keep the cursor on it after reload.
            cur_bound = self._current_bound_idx()
            self._bounds = al.bounds_for(self._project_id)
            self._render(keep_bound=cur_bound)
        finally:
            self._rendering = False

    def _all_rules(self) -> list[al.Rule]:
        return [r for b in self._bounds for r in b.members]

    def _render(self, keep_bound: int | None = None) -> None:
        all_rules = self._all_rules()
        rev = self._sort_rev
        # Order units by their superset's value in the active sort column.
        self._bounds.sort(
            key=lambda b: _col_value(b.superset, self._sort_col, all_rules),
            reverse=rev,
        )
        self._row_map = []
        # clear() resets scroll_y to 0; save and restore it so the viewport
        # never shifts on expand/collapse/sort. move_cursor(scroll=False) below
        # doesn't auto-scroll, so the restore sticks (no async fight).
        saved_scroll = self.scroll_y
        self.clear()
        target_row = None
        for bi, b in enumerate(self._bounds):
            if b.is_multi and b.id in self._expanded:
                members = sorted(
                    b.members,
                    key=lambda r: _col_value(r, self._sort_col, all_rules),
                    reverse=rev,
                )
                # Common portion = the superset's base (without the *. prefix),
                # bolded in each member so the linkage is visible.
                highlight = b.superset.host[2:] if b.superset.host.startswith("*.") else b.superset.host
                for i, r in enumerate(members):
                    arrow = "v" if i == 0 else " "
                    self._add_row(bi, b, r, arrow, all_rules,
                                  highlight=highlight, colored=True)
                    if keep_bound == bi and i == 0:
                        target_row = len(self._row_map) - 1
            else:
                arrow = ">" if b.is_multi else " "
                self._add_row(bi, b, b.superset, arrow, all_rules)
                if keep_bound == bi:
                    target_row = len(self._row_map) - 1
        if target_row is None:
            target_row = 0
        if self._row_map:
            # move_cursor(scroll=False) still triggers the cursor_coordinate
            # watcher, which schedules an async _scroll_cursor_into_view — that
            # late auto-scroll is what yanked the viewport after wheel input.
            # Suppress it for this render and restore scroll_y ourselves.
            self._suppress_cursor_scroll = True
            try:
                self.move_cursor(row=target_row, scroll=False)
            except Exception:
                self.cursor_row = target_row
            self.scroll_y = saved_scroll
            self.app.call_after_refresh(self._clear_cursor_scroll_suppress)

    def _clear_cursor_scroll_suppress(self) -> None:
        self._suppress_cursor_scroll = False

    def _add_row(self, bi: int, b: al.Bound, r: al.Rule, arrow: str,
                 all_rules: list[al.Rule], highlight: str = "",
                 colored: bool = False) -> None:
        if colored:
            src = f"[cyan]{r.source}[/cyan]"
        else:
            src = f"[dim]{r.source}[/dim]"
        entry_w = self._col_width("ENTRY")
        file_w = self._col_width("FILE")
        entry = _wrap_host(r.host, entry_w, highlight=highlight)
        file_cell = wrap_cell(al.file_for(r), file_w)
        if colored:
            # Wrap cells in a group color so expanded members read as a block
            # (the bold common suffix inside the entry still stands out).
            entry = f"[cyan]{entry}[/cyan]"
            file_cell = f"[cyan]{file_cell}[/cyan]"
            ports = f"[cyan]{r.ports or '-'}[/cyan]"
            arrow = f"[cyan]{arrow}[/cyan]"
        else:
            ports = r.ports or "-"
        height = max(entry.count("\n") + 1, file_cell.count("\n") + 1, 1)
        self.add_row(arrow, src, entry, ports, file_cell, height=height)
        self._row_map.append(_DisplayRow(bound_idx=bi, rule=r, arrow=arrow))

    # ---- selection / navigation ----

    def _current_row(self) -> _DisplayRow | None:
        idx = self.cursor_row
        if idx is None or idx < 0 or idx >= len(self._row_map):
            return None
        return self._row_map[idx]

    def _current_bound_idx(self) -> int | None:
        dr = self._current_row()
        return dr.bound_idx if dr else None

    def selected_rule(self) -> al.Rule | None:
        dr = self._current_row()
        return dr.rule if dr else None

    def action_expand(self) -> None:
        dr = self._current_row()
        if not dr:
            return
        b = self._bounds[dr.bound_idx]
        if not b.is_multi or b.id in self._expanded:
            return
        self._expanded.add(b.id)
        self._render(keep_bound=dr.bound_idx)

    def action_collapse(self) -> None:
        dr = self._current_row()
        if not dr:
            return
        b = self._bounds[dr.bound_idx]
        if not b.is_multi or b.id not in self._expanded:
            return
        self._expanded.discard(b.id)
        self._render(keep_bound=dr.bound_idx)

    def action_toggle_expand(self) -> None:
        """Spacebar: expand a collapsed bound, collapse an expanded one."""
        dr = self._current_row()
        if not dr:
            return
        b = self._bounds[dr.bound_idx]
        if not b.is_multi:
            return
        if b.id in self._expanded:
            self._expanded.discard(b.id)
        else:
            self._expanded.add(b.id)
        self._render(keep_bound=dr.bound_idx)

    def action_toggle_all(self) -> None:
        """`A`: expand all multi-bounds if any are collapsed, else collapse all."""
        multi_ids = [b.id for b in self._bounds if b.is_multi]
        if not multi_ids:
            return
        if any(i not in self._expanded for i in multi_ids):
            self._expanded.update(multi_ids)
            self.app.notify(f"expanded {len(multi_ids)} bound(s)")
        else:
            self._expanded.clear()
            self.app.notify(f"collapsed {len(multi_ids)} bound(s)")
        self._render(keep_bound=self._current_bound_idx())

    def on_data_table_header_selected(self, event: DataTable.HeaderSelected) -> None:
        if event.column_key is None:
            return
        key = str(event.column_key.value)
        if key not in COLS:
            return
        if self._sort_col == key:
            self._sort_rev = not self._sort_rev
        else:
            self._sort_col = key
            self._sort_rev = False
        self._render(keep_bound=self._current_bound_idx())

    # ---- CRUD (project rows only) ----

    def _refocus(self, result=None) -> None:
        def _do():
            try:
                self.focus()
            except Exception:
                pass
        self.app.call_after_refresh(_do)

    def action_add_rule(self) -> None:
        if not self._project_id:
            self.app.notify("select a sandbox first", severity="warning")
            return

        def on_save(kind, full):
            al.add_project(self._project_id, kind, full)
            self.refresh_rules()
            self.app.notify("rule added")

        self.app.push_screen(RuleFormScreen(self._project_id, on_save=on_save),
                             callback=self._refocus)

    def action_edit_rule(self) -> None:
        r = self.selected_rule()
        if r is None or r.source != "project":
            self.app.notify("baseline rows are edited in the Network Rules (Global) tab",
                            severity="warning")
            return
        kind = r.kind
        parts = r.raw.split(":", 1)
        entry = parts[0]
        ports = parts[1] if len(parts) == 2 else ""
        old = r.raw

        def on_save(k, full):
            al.edit_project(self._project_id, k, old, full)
            self.refresh_rules()
            self.app.notify("rule updated")

        self.app.push_screen(RuleFormScreen(self._project_id, kind=kind, entry=entry,
                                            ports=ports, editing=True, on_save=on_save),
                             callback=self._refocus)

    def action_delete_rule(self) -> None:
        r = self.selected_rule()
        if r is None or r.source != "project":
            self.app.notify("baseline rows are edited in the Network Rules (Global) tab",
                            severity="warning")
            return
        al.delete_project(self._project_id, r.kind, r.raw)
        self.refresh_rules()
        self.app.notify("rule deleted")
