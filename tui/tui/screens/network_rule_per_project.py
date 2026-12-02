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


COLS = ["SOURCE", "ENTRY", "PORTS", "CATEGORY", "OVERLAP"]


@dataclass
class _DisplayRow:
    bound_idx: int
    rule: al.Rule | None   # None on a collapsed multi-bound (union row)
    arrow: str             # ">" | "v" | " "


def _col_value(r: al.Rule, col: str, all_rules: list[al.Rule]) -> str:
    if col == "SOURCE":
        return r.source
    if col == "ENTRY":
        return r.host
    if col == "PORTS":
        return r.ports or ""
    if col == "CATEGORY":
        return r.category or ""
    if col == "OVERLAP":
        return al.overlap_for(r, all_rules)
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
            self.app.pop_screen()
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
        self.app.pop_screen()


class NetworkRules(DataTable):
    """Per-project merged allowlist with collapsable bound units."""

    BINDINGS = [
        ("a", "add_rule", "add"),
        ("e", "edit_rule", "edit"),
        ("d", "delete_rule", "delete"),
        ("right", "expand", "expand"),
        ("left", "collapse", "collapse"),
    ]

    def __init__(self) -> None:
        super().__init__(cursor_type="row", id="rules-table")
        self._project_id = ""
        self._bounds: list[al.Bound] = []
        self._row_map: list[_DisplayRow] = []
        self._expanded: set[str] = set()
        self._sort_col = "ENTRY"
        self._sort_rev = False

    def on_mount(self) -> None:
        self.add_column(" ", width=1, key="arrow")
        self.add_column("SOURCE", width=9, key="SOURCE")
        self.add_column("ENTRY", width=26, key="ENTRY")
        self.add_column("PORTS", width=10, key="PORTS")
        self.add_column("CATEGORY", width=14, key="CATEGORY")
        self.add_column("OVERLAP", width=12, key="OVERLAP")

    def set_project(self, project_id: str) -> None:
        self._project_id = project_id
        self.refresh_rules()

    def refresh_rules(self) -> None:
        if not self._project_id:
            self.clear()
            self._bounds = []
            self._row_map = []
            return
        # Remember current bound so we can keep the cursor on it after reload.
        cur_bound = self._current_bound_idx()
        self._bounds = al.bounds_for(self._project_id)
        self._render(keep_bound=cur_bound)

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
        self.clear()
        target_row = None
        for bi, b in enumerate(self._bounds):
            if b.is_multi and b.id in self._expanded:
                members = sorted(
                    b.members,
                    key=lambda r: _col_value(r, self._sort_col, all_rules),
                    reverse=rev,
                )
                for i, r in enumerate(members):
                    arrow = "v" if i == 0 else " "
                    self._add_member_row(bi, b, r, arrow, all_rules)
                    if keep_bound == bi and i == 0:
                        target_row = len(self._row_map) - 1
            elif b.is_multi:
                # Collapsed multi-bound: show the union (effective merged rule).
                self._add_union_row(bi, b, all_rules)
                if keep_bound == bi:
                    target_row = len(self._row_map) - 1
            else:
                # Singleton: ordinary member row.
                self._add_member_row(bi, b, b.superset, " ", all_rules)
                if keep_bound == bi:
                    target_row = len(self._row_map) - 1
        if target_row is None:
            target_row = 0
        if self._row_map:
            try:
                self.move_cursor(row=target_row)
            except Exception:
                self.cursor_row = target_row

    def _add_member_row(self, bi: int, b: al.Bound, r: al.Rule, arrow: str,
                        all_rules: list[al.Rule]) -> None:
        src = "[dim]baseline[/dim]" if r.source == "baseline" else "project"
        cat = r.category or "-"
        ov = al.overlap_for(r, all_rules)
        self.add_row(arrow, src, r.host, r.ports or "-", cat, ov)
        self._row_map.append(_DisplayRow(bound_idx=bi, rule=r, arrow=arrow))

    def _add_union_row(self, bi: int, b: al.Bound,
                       all_rules: list[al.Rule]) -> None:
        # Collapsed bound: the union (most-permissive / effective merged rule).
        src = b.sources.replace("baseline", "[dim]baseline[/dim]")
        cat = b.category or "-"
        ov = al.overlap_for(b.superset, all_rules)
        self.add_row(">", src, b.superset.host, b.union_ports, cat, ov)
        self._row_map.append(_DisplayRow(bound_idx=bi, rule=None, arrow=">"))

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

    def _expand_for_edit(self) -> bool:
        """If the cursor is on a collapsed multi-bound, expand it for editing.
        Returns True if expanded (caller should not proceed with the edit)."""
        dr = self._current_row()
        if not dr or dr.rule is not None:
            return False
        b = self._bounds[dr.bound_idx]
        if b.is_multi and b.id not in self._expanded:
            self._expanded.add(b.id)
            self._render(keep_bound=dr.bound_idx)
            self.app.notify("bound expanded — select a member to edit", severity="information")
            return True
        return False

    def action_collapse(self) -> None:
        dr = self._current_row()
        if not dr:
            return
        b = self._bounds[dr.bound_idx]
        if not b.is_multi or b.id not in self._expanded:
            return
        self._expanded.discard(b.id)
        self._render(keep_bound=dr.bound_idx)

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

    def action_add_rule(self) -> None:
        if not self._project_id:
            self.app.notify("select a sandbox first", severity="warning")
            return

        def on_save(kind, full):
            al.add_project(self._project_id, kind, full)
            self.refresh_rules()
            self.app.notify("rule added")

        self.app.push_screen(RuleFormScreen(self._project_id, on_save=on_save))

    def action_edit_rule(self) -> None:
        if self._expand_for_edit():
            return
        r = self.selected_rule()
        if r is None or r.source != "project":
            self.app.notify("only project rows are editable here (press g for global)",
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
                                            ports=ports, editing=True, on_save=on_save))

    def action_delete_rule(self) -> None:
        if self._expand_for_edit():
            return
        r = self.selected_rule()
        if r is None or r.source != "project":
            self.app.notify("only project rows are editable here (press g for global)",
                            severity="warning")
            return
        al.delete_project(self._project_id, r.kind, r.raw)
        self.refresh_rules()
        self.app.notify("rule deleted")
