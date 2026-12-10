"""Network Rules (Global) — baseline allowlist editor (top tab).

Domains and IPs share one table (domains first); colour tells them apart.
c:create · e:edit · d:delete · s:sort (popup) · click a heading to sort.
After create/edit the saved rule is selected and centred in the view.
"""
from __future__ import annotations

from rich.markup import escape
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import DataTable

from .. import theme
from ..controllers import allowlist as al
from ..sorting import SortEngine, apply_header_labels
from ..textutil import fit_columns, wrap_cell, wrap_ports
from ..widgets.filter_bar import FilterBar
from ..widgets.navigable_table import NavigableDataTable
from .rule_form import RuleForm, split_raw


class GlobalRulesScreen(Vertical):
    DEFAULT_CSS = "GlobalRulesScreen { padding: 0 1; }"

    BINDINGS = [
        ("c", "create", "create"),
        ("e", "edit", "edit"),
        ("d", "delete", "delete"),
        ("s", "sort_popup", "sort"),
    ]
    _SORT_COLS = ["ENTRY", "PORTS", "PROTO", "FILE"]
    # (key, kind, base_width[, weight]) — ENTRY + FILE fill the screen.
    _COL_SPECS = [
        ("ENTRY", "dynamic", 28, 2),
        ("PORTS", "fixed", 12),
        ("PROTO", "fixed", 7),
        ("FILE", "dynamic", 20, 1),
    ]
    # Domains and IPs share one table; colour tells them apart.
    # Colour roles (tui/theme.py); @keywords (e.g. @wsl-host) aren't real IPs.
    _KIND_COLOR = {"domain": "domain", "ip": "ip"}
    _PLACEHOLDER_COLOR = "keyword"

    def __init__(self) -> None:
        super().__init__()
        self._needle = ""
        self._rules: list[al.Rule] = []
        self._fit_w = None
        self._sort = SortEngine(extractors={
            "ENTRY": lambda r: r.host.lower(),
            "PORTS": lambda r: r.ports or "",
            "FILE": lambda r: al.file_for(r).lower(),
            "PROTO": lambda r: r.protocol,
        })

    def compose(self) -> ComposeResult:
        yield FilterBar(noun="rules", id="gr-filter")
        table = NavigableDataTable(id="gr-table", cursor_type="row")
        table.add_column("ENTRY", width=28, key="ENTRY")
        table.add_column("PORTS", width=12, key="PORTS")
        table.add_column("PROTO", width=7, key="PROTO")
        table.add_column("FILE", width=20, key="FILE")
        yield table

    @property
    def table(self) -> NavigableDataTable:
        return self.query_one("#gr-table", NavigableDataTable)

    def on_mount(self) -> None:
        t = self.table
        # UP/LEFT/RIGHT at an edge return focus to the top tab bar.
        t.on_up = t.on_left = t.on_right = lambda: self.app._focus_top_tabs()
        self.refresh_table()

    def _col_width(self, key: str) -> int:
        col = self.table.columns.get(key)
        return col.width if col is not None and col.width else 20

    def on_resize(self, event) -> None:
        w = self.table.size.width or self.size.width
        if not w or w == self._fit_w:
            return
        self._fit_w = w
        fit_columns(self.table, w, self._COL_SPECS)
        self.refresh_table()

    def _row_color(self, r) -> str:
        if r.host.startswith("@"):
            return theme.c(self._PLACEHOLDER_COLOR)
        return theme.c(self._KIND_COLOR.get(r.kind, "text"))

    def refresh_view(self) -> str:
        """F5 (App.action_refresh)."""
        self.refresh_table()
        return "global rules"

    def refresh_table(self, select: al.Rule | None = None, center: bool = False) -> None:
        """Rebuild rows, keeping the cursor + viewport (or selecting `select`,
        optionally centred)."""
        table = self.table
        cur = table.cursor_row
        cur_rule = self._rules[cur] if self._rules and cur is not None and cur < len(self._rules) else None
        prev_scroll = table.scroll_y
        apply_header_labels(table, self._sort, self._SORT_COLS)
        table.clear()
        rules = self._baseline()
        total = len(rules)
        if self._needle:
            rules = [r for r in rules if self._needle in r.host.lower()
                     or self._needle in al.file_for(r).lower()]
        self.query_one("#gr-filter", FilterBar).show(self._needle, len(rules), total)
        # Domains first, then IPs; within each, every sort column by priority.
        self._rules = sorted(rules, key=lambda r: (r.kind != "domain",) + self._sort.key(r))
        ew, pw, fw = self._col_width("ENTRY"), self._col_width("PORTS"), self._col_width("FILE")
        heights = []
        for r in self._rules:
            c = self._row_color(r)
            # Every user-entered column wraps (nothing is cut off).
            entry = wrap_cell(r.host, ew)
            ports = wrap_ports(r.ports or "-", pw)
            file_cell = wrap_cell(al.file_for(r), fw)
            h = max(x.count("\n") + 1 for x in (entry, ports, file_cell))
            heights.append(h)
            paint = lambda t: "\n".join(f"[{c}]{escape(ln)}[/{c}]" for ln in t.split("\n"))
            table.add_row(paint(entry), paint(ports), paint(r.protocol or "-"), escape(file_cell),
                          height=h)
        if not self._rules:
            return
        want = select or cur_rule
        target = next((i for i, r in enumerate(self._rules) if want is not None
                       and (r.kind, r.raw.lower(), r.category) == (want.kind, want.raw.lower(), want.category)),
                      None)
        if target is None:
            target = min(cur or 0, len(self._rules) - 1)
        top = sum(heights[:target])
        table.keep_scroll(prev_scroll, top, top + heights[target], center=center)
        table.move_cursor(row=target, scroll=False)

    def _baseline(self) -> list[al.Rule]:
        """Baseline rules; a file the gateway can't load -> sticky banner with
        x:delete that line, and an empty table."""
        try:
            rules = al.load_baseline()
        except ValueError as e:
            from .rule_file_error import report
            fe = al.parse_error(str(e)) or al.FileError(al.Path("?"), 0, str(e), "")
            report(self.app, fe, "#gr-banner", self._after_fix)
            return []
        b = getattr(self.app, "_active_banner", None)
        if b is not None and b.sticky and b.tag == "#gr-banner":
            b.hide()
        return rules

    def _after_fix(self) -> None:
        self._after_crud()
        self.table.focus()

    def focus_rule(self, kind: str, raw: str, category: str = "") -> None:
        """Select the rule (kind, raw[, category]) and centre it."""
        self._needle = ""  # make sure it's visible
        match = next((r for r in self._baseline() if r.kind == kind and r.raw.lower() == raw.lower()
                      and (not category or r.category == category)), None)
        self.refresh_table(select=match, center=True)
        self.table.focus()

    def filter(self, needle: str) -> None:
        """`/` search: show rules whose entry or file contains needle."""
        self._needle = needle.lower()
        self.refresh_table()
        self._refocus_table()

    def _after_crud(self, kind: str | None = None, raw: str | None = None, cat: str = "") -> None:
        """Baseline changed: reload this table (selecting + centring the saved
        rule) and the per-project rules view (it merges the baseline in)."""
        if raw is not None:
            match = next((r for r in self._baseline() if r.kind == kind
                          and r.raw.lower() == raw.lower() and r.category == (cat or r.category)), None)
            self.refresh_table(select=match, center=True)
        else:
            self.refresh_table()
        try:
            from .network_rule_per_project import NetworkRules
            self.app.query_one(NetworkRules).refresh_rules()
        except Exception:
            pass

    def on_data_table_header_selected(self, event: DataTable.HeaderSelected) -> None:
        if event.column_key is None:
            return
        key = str(event.column_key.value)
        if key in self._SORT_COLS:
            self._sort.promote(key)
            self.refresh_table()

    def action_sort_popup(self) -> None:
        from .sort_popup import SortScreen
        self.app.push_screen(SortScreen(self._sort, on_change=self.refresh_table),
                             callback=self._refocus_table)

    # ---- CRUD ----
    def _selected(self) -> al.Rule | None:
        idx = self.table.cursor_row
        if idx is None or not 0 <= idx < len(self._rules):
            return None
        return self._rules[idx]

    def _refocus_table(self, result=None) -> None:
        """Return focus to the table after a popup (deferred so it runs after
        the screen's own focus restoration)."""
        self.app.call_after_refresh(self.table.focus)

    @staticmethod
    def _ensure_category(kind: str, cat: str) -> None:
        if cat and cat not in {c.name for c in al.baseline_category_files(kind)}:
            al.create_category(cat)

    def action_create(self) -> None:
        sel = self._selected()

        def on_save(kind, full, cat):
            self._ensure_category(kind, cat)
            al.add_baseline(cat, kind, full)
            self._after_crud(kind, full, cat)
            self.app.notify("baseline rule created")

        self.app.push_screen(RuleForm("create baseline rule", kind=sel.kind if sel else "domain",
                                      category="", on_save=on_save),
                             callback=self._refocus_table)

    def action_edit(self) -> None:
        r = self._selected()
        if r is None:
            return
        entry, ports = split_raw(r.raw)

        def on_save(kind, full, cat):
            self._ensure_category(kind, cat)
            # The type may have changed: an ip rule always lands in allowed_ips*.
            al.edit_baseline(r.kind, r.raw, full, r.category, cat, new_kind=kind)
            self._after_crud(kind, full, cat)
            self.app.notify("baseline rule updated")

        self.app.push_screen(RuleForm("edit baseline rule", kind=r.kind, entry=entry, ports=ports,
                                      category=r.category, editing=True, on_save=on_save),
                             callback=self._refocus_table)

    def action_delete(self) -> None:
        r = self._selected()
        if r is None:
            return
        from .build_images import ConfirmScreen

        def do():
            try:
                al.delete_baseline(r.kind, r.category, r.raw)
            except ValueError as e:
                self.app.show_banner(str(e), error=True, target="#gr-banner", owner=self.table)
                return
            self._after_crud()
            self.app.notify("baseline rule deleted")

        self.app.push_screen(ConfirmScreen("delete baseline rule", [r.raw], on_confirm=do,
                                           header=f"Delete this rule from {al.file_for(r)}? "
                                                  f"It applies to every sandbox.",
                                           footer=""),
                             callback=self._refocus_table)
