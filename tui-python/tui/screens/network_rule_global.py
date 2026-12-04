"""Network Rules (global) — baseline allowlist editor top tab."""
from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import DataTable, Input, Label, Select, Static

from ..controllers import allowlist as al
from ..sorting import SortEngine, SortKey, apply_header_labels, header_click
from ..widgets.navigable_table import NavigableDataTable
from ..widgets.filter_bar import FilterBar
from ..widgets.popup import Popup


class GlobalRuleFormScreen(Popup):
    DEFAULT_CSS = """
    GlobalRuleFormScreen { align: center middle; }
    GlobalRuleFormScreen VerticalScroll { width: 64; height: auto; max-height: 80%; border: round $primary; padding: 1 2; }
    """

    def __init__(self, kind: str = "domain", entry: str = "", ports: str = "",
                 category: str = "", editing: bool = False, on_save=None) -> None:
        super().__init__()
        self.kind = kind
        self.entry = entry
        self.ports = ports
        self.category = category
        self.editing = editing
        self.on_save = on_save

    def compose(self) -> ComposeResult:
        with VerticalScroll() as v:
            v.border_title = ("edit" if self.editing else "add") + " baseline rule"
            yield Label("type: domain / ip / ip-cidr")
            yield Input(value=self.kind, id="grf-kind")
            yield Label("entry")
            yield Input(value=self.entry, id="grf-entry")
            yield Label("ports")
            yield Input(value=self.ports, id="grf-ports")
            yield Label("category (blank = catch-all; type a new name to create)")
            yield Input(value=self.category, id="grf-category")
            yield Label("", id="grf-status")
            yield Static("[dim]enter:save   esc:cancel[/dim]")

    def on_mount(self) -> None:
        self.query_one("#grf-entry", Input).focus()

    def _values(self) -> tuple[str, str, str, str]:
        kind = self.query_one("#grf-kind", Input).value.strip().lower()
        k = {"d": "domain", "i": "ip", "c": "ip-cidr"}.get(kind, kind)
        entry = self.query_one("#grf-entry", Input).value.strip()
        ports = self.query_one("#grf-ports", Input).value.strip()
        cat = self.query_one("#grf-category", Input).value.strip()
        return k, entry, ports, cat

    def on_key(self, event) -> None:
        if event.key == "enter":
            self._save()

    def _save(self) -> None:
        k, entry, ports, cat = self._values()
        if not entry:
            self.app.notify("entry is empty", severity="warning")
            return
        full = f"{entry}:{ports}" if ports else entry
        try:
            if k in ("ip", "ip-cidr"):
                al.parse_ip_port_entry(full)
                kind = "ip"
            else:
                al.normalize_domain(entry)
                kind = "domain"
        except ValueError as e:
            self.app.notify(f"invalid entry: {e}", severity="error")
            return
        # category: blank = catch-all (""); if non-empty and not existing, create it.
        if cat:
            existing = {c.name for c in al.baseline_category_files(kind)}
            if cat not in existing:
                try:
                    al.create_category(cat)
                except ValueError as e:
                    self.app.notify(str(e), severity="error")
                    return
        if self.on_save:
            self.on_save(kind, full, cat)
        self.dismiss()


class GlobalRulesScreen(VerticalScroll):
    DEFAULT_CSS = "GlobalRulesScreen { padding: 0 1; }"

    BINDINGS = [
        ("a", "add", "add"),
        ("e", "edit", "edit"),
        ("d", "delete", "delete"),
        ("s", "sort_popup", "sort"),
    ]
    _SORT_COLS = ["ENTRY", "PORTS", "FILE"]

    def __init__(self) -> None:
        super().__init__()
        self._cat_filter = ""
        self._needle = ""
        self._sort = SortEngine(
            extractors={
                "ENTRY": lambda r: r.host.lower(),
                "PORTS": lambda r: r.ports or "",
                "FILE": lambda r: al.file_for(r).lower(),
            },
            keys=[SortKey("ENTRY")],
        )

    # (key, kind, base_width[, weight]) — ENTRY + CATEGORY fill the screen.
    _COL_SPECS = [
        ("ENTRY", "dynamic", 28, 2),
        ("PORTS", "fixed", 12),
        ("FILE", "dynamic", 20, 1),
    ]

    def compose(self) -> ComposeResult:
        yield Static("[b]Network Rules (Global)[/b]", id="gr-title")
        table = NavigableDataTable(id="gr-table", cursor_type="row")
        table.add_column("ENTRY", width=28, key="ENTRY")
        table.add_column("PORTS", width=12, key="PORTS")
        table.add_column("FILE", width=20, key="FILE")
        yield FilterBar(noun="rules", id="gr-filter")
        yield table

    def on_mount(self) -> None:
        self.refresh_table()
        self._fit_columns()
        # UP/LEFT/RIGHT at an edge return focus to the top tab bar (this table
        # has no left/right actions of its own, so those arrows navigate).
        try:
            t = self.query_one("#gr-table", NavigableDataTable)
            t.on_up = lambda: self.app._focus_top_tabs()
            t.on_left = lambda: self.app._focus_top_tabs()
            t.on_right = lambda: self.app._focus_top_tabs()
        except Exception:
            pass

    def _col_width(self, key: str) -> int:
        try:
            col = self.query_one("#gr-table", NavigableDataTable).columns.get(key)
            if col is not None and col.width:
                return col.width
        except Exception:
            pass
        return {"ENTRY": 28, "PORTS": 12, "FILE": 20}.get(key, 20)

    def _fit_columns(self) -> None:
        from ..textutil import fit_columns
        try:
            table = self.query_one("#gr-table", NavigableDataTable)
        except Exception:
            return
        w = table.size.width
        if not w:
            w = self.size.width
        if not w:
            return
        fit_columns(table, w, self._COL_SPECS)
        self.refresh_table()

    def on_resize(self, event) -> None:
        self._fit_columns()

    # Domains and IPs share one table; colour tells them apart.
    _KIND_COLOR = {"domain": "cyan", "ip": "medium_purple1"}
    # @keywords (e.g. @wsl-host) are placeholders, not real IPs.
    _PLACEHOLDER_COLOR = "orange1"

    def _row_color(self, r) -> str:
        if r.host.startswith("@"):
            return self._PLACEHOLDER_COLOR
        return self._KIND_COLOR.get(r.kind, "white")

    def _sort_rules(self, rules: list) -> list:
        # Domains first, then IPs; within each, every sort column by priority.
        return sorted(rules, key=lambda r: (r.kind != "domain",) + self._sort.key(r))

    def refresh_table(self) -> None:
        from ..textutil import wrap_cell
        table = self.query_one("#gr-table", DataTable)
        cur = table.cursor_row
        apply_header_labels(table, self._sort, self._SORT_COLS)
        table.clear()
        rules = al.load_baseline()
        total = len(rules)
        if self._cat_filter:
            rules = [r for r in rules if r.category == self._cat_filter]
        if self._needle:
            rules = [r for r in rules if self._needle in r.host.lower()
                     or self._needle in al.file_for(r).lower()]
        self.query_one("#gr-filter", FilterBar).show(self._needle, len(rules), total)
        # Domains first, then IPs; sorted by the active column within that.
        self._rules = self._sort_rules(
            [r for r in rules if r.kind == "domain"]
            + [r for r in rules if r.kind != "domain"])
        ew = self._col_width("ENTRY")
        fw = self._col_width("FILE")
        for r in self._rules:
            c = self._row_color(r)
            entry = wrap_cell(r.host, ew)
            file_cell = wrap_cell(al.file_for(r), fw)
            height = max(entry.count("\n") + 1, file_cell.count("\n") + 1, 1)
            entry_m = "\n".join(f"[{c}]{ln}[/{c}]" for ln in entry.split("\n"))
            table.add_row(entry_m, f"[{c}]{r.ports or '-'}[/{c}]", file_cell, height=height)
        if cur is not None and 0 <= cur < len(self._rules):
            try:
                table.move_cursor(row=cur)
            except Exception:
                pass

    def filter(self, needle: str) -> None:
        """`/` search: show rules whose entry or file contains needle."""
        self._needle = needle.lower()
        self.refresh_table()
        self._refocus_table()

    def _after_crud(self) -> None:
        """Baseline changed: reload this table and the per-project rules view
        (it merges the baseline in)."""
        self.refresh_table()
        try:
            from .network_rule_per_project import NetworkRules
            self.app.query_one(NetworkRules).refresh_rules()
        except Exception:
            pass

    def on_data_table_header_selected(self, event: DataTable.HeaderSelected) -> None:
        """Click a column heading to sort by it (toggle asc/desc)."""
        if event.column_key is None:
            return
        key = str(event.column_key.value)
        if key not in self._SORT_COLS:
            return
        t = self.query_one("#gr-table", NavigableDataTable)
        header_click(self._sort, key, getattr(t, "_click_mod", False))
        self.refresh_table()

    def action_sort_popup(self) -> None:
        from .sort_popup import SortScreen
        self.app.push_screen(SortScreen(self._sort, self._SORT_COLS,
                                        on_change=self.refresh_table),
                             callback=self._refocus_table)

    def on_key(self, event) -> None:
        # Let the table handle its own keys when focused.
        pass

    # ---- actions on the table ----
    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        pass  # selection only

    def _selected_kind(self) -> str:
        table = self.query_one("#gr-table", DataTable)
        idx = table.cursor_row
        rules = getattr(self, "_rules", [])
        if idx is not None and 0 <= idx < len(rules):
            return rules[idx].kind
        return "domain"

    def _refocus_table(self, result=None) -> None:
        """Return focus to the table after a modal/action. Deferred to the next
        refresh so it runs after the screen's own focus restoration settles."""
        def _do():
            try:
                self.query_one("#gr-table", NavigableDataTable).focus()
            except Exception:
                pass
        self.app.call_after_refresh(_do)

    def action_add(self) -> None:
        def on_save(kind, full, cat):
            al.add_baseline(cat, kind, full)
            self._after_crud()
            self.app.notify("baseline rule added")
        self.app.push_screen(GlobalRuleFormScreen(kind=self._selected_kind(), on_save=on_save),
                             callback=self._refocus_table)

    def action_edit(self) -> None:
        table = self.query_one("#gr-table", DataTable)
        idx = table.cursor_row
        if idx is None or idx < 0 or idx >= len(getattr(self, "_rules", [])):
            return
        r = self._rules[idx]

        def on_save(kind, full, cat):
            al.edit_baseline(r.kind, r.raw, full, r.category, cat)
            self._after_crud()
            self.app.notify("baseline rule updated")
        parts = r.raw.split(":", 1)
        self.app.push_screen(GlobalRuleFormScreen(kind=r.kind, entry=parts[0],
                                                  ports=parts[1] if len(parts) == 2 else "",
                                                  category=r.category, editing=True, on_save=on_save),
                             callback=self._refocus_table)

    def action_delete(self) -> None:
        table = self.query_one("#gr-table", DataTable)
        idx = table.cursor_row
        if idx is None or idx < 0 or idx >= len(getattr(self, "_rules", [])):
            return
        r = self._rules[idx]
        al.delete_baseline(r.kind, r.category, r.raw)
        self._after_crud()
        self.app.notify("baseline rule deleted")
        self._refocus_table()
