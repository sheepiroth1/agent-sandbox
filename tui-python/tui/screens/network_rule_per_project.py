"""Network Rules — per-project right tab.

Renders the merged baseline∪project allowlist as **collapsable bound units**:
overlapping rules group into a bound; collapsed shows only the most-permissive
(superset) rule with a ▶ gutter arrow; space expands/collapses (A: all). The
parent stays first when expanded. Sorting (s popup / header click) orders units
by their superset; a bound never splits across the table.

Text colour tells the source apart (baseline muted, project gold); an expanded
bound additionally gets whole-row backgrounds (parent stronger, members subtle).
"""
from __future__ import annotations

from dataclasses import dataclass

from rich.style import Style
from textual.widgets import DataTable

from ..controllers import allowlist as al
from ..sorting import SortEngine, apply_header_labels
from ..textutil import wrap_cell, wrap_lines
from ..widgets.navigable_table import NavigableDataTable
from .rule_form import RuleForm, split_raw


COLS = ["SOURCE", "ENTRY", "PORTS", "FILE"]

# Source = text colour (always). Expanded bound = row background (only then);
# indigo, not blue, so it's never mistaken for the (blue) cursor row.
_SOURCE_COLOR = {"baseline": "grey66", "project": "gold1"}
_PARENT_BG = Style(bgcolor="#4b3f8f")
_CHILD_BG = Style(bgcolor="#262044")


def _rule_key(r: al.Rule) -> tuple[str, str, str]:
    return (r.source, r.kind, r.raw)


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
    group: str = ""  # "parent" | "child" (rows of an expanded bound) | ""



class NetworkRules(NavigableDataTable):
    """Per-project merged allowlist with collapsable bound units."""

    BINDINGS = [
        ("c", "create_rule", "create"),
        ("e", "edit_rule", "edit"),
        ("d", "delete_rule", "delete"),
        ("space", "toggle_expand", "expand/collapse"),
        ("A", "toggle_all", "expand/collapse all"),
        ("s", "sort_popup", "sort"),
    ]

    def __init__(self) -> None:
        super().__init__(cursor_type="row", id="rules-table")
        self._project_id = ""
        self._bounds: list[al.Bound] = []
        self._row_map: list[_DisplayRow] = []
        self._expanded: set[str] = set()
        # Default priority: ENTRY, SOURCE, PORTS, FILE (all ascending).
        self._sort = SortEngine(extractors={
            "ENTRY": lambda r: r.host.lower(),
            "SOURCE": lambda r: r.source,
            "PORTS": lambda r: r.ports or "",
            "FILE": lambda r: al.file_for(r).lower(),
        })
        self._rendering = False  # re-entrancy guard for refresh_rules → render
        self._row_heights: list[int] = []
        self._fit_w: int | None = None
        self._needle = ""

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
        if not w or w == self._fit_w:
            # Width unchanged: Resize also fires when only the virtual (content)
            # size changes, e.g. after expanding a bound — don't re-render then.
            return
        self._fit_w = w
        fit_columns(self, w, _COL_SPECS)
        if self._project_id:
            self._render()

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
            # Keep the cursor on the same rule (by identity, not index — the
            # reload re-sorts the bounds).
            keep = self._current_key()
            self._bounds = al.bounds_for(self._project_id)
            self._render(keep=keep)
        finally:
            self._rendering = False

    def _all_rules(self) -> list[al.Rule]:
        return [r for b in self._bounds for r in b.members]

    def _render(self, keep=None, reveal_bound: bool = False, center: bool = False,
                keep_index: int | None = None) -> None:
        """Rebuild rows, keeping the cursor on ``keep`` = (bound_id, rule_key)
        (defaults to the current row; ``keep_index`` is the fallback row when
        that rule is gone, e.g. after a delete). The viewport stays where it
        was and only moves as needed to show the cursor row — or, with
        ``reveal_bound``, the whole bound (expand); ``center`` centres the
        cursor row (after create/edit)."""
        if keep is None:
            keep = self._current_key()
        if keep_index is None:
            keep_index = self.cursor_row
        keep_bid, keep_rule = keep if keep else (None, None)
        prev_scroll = self.scroll_y
        self._row_heights = []
        all_rules = self._all_rules()
        # Order units by their superset, using every sort column in priority
        # order (a bound never splits across the table).
        self._bounds.sort(key=lambda b: self._sort.key(b.superset))
        apply_header_labels(self, self._sort, COLS)
        self._row_map = []
        self.clear()
        target_row = None
        bound_row = None
        for bi, b in enumerate(self._bounds):
            if self._needle and not any(self._needle in r.host.lower() for r in b.members):
                continue
            first = len(self._row_map)
            if b.is_multi and b.id in self._expanded:
                # The parent (superset) stays on top — the row the user
                # expanded keeps its value; members follow in sort order.
                others = sorted(
                    (r for r in b.members if r is not b.superset),
                    key=self._sort.key,
                )
                # Common portion = the superset's base (without the *. prefix),
                # bolded in each member so the linkage is visible.
                highlight = b.superset.host[2:] if b.superset.host.startswith("*.") else b.superset.host
                self._add_row(bi, b, b.superset, "▼", all_rules, group="parent")
                for r in others:
                    self._add_row(bi, b, r, " ", all_rules, highlight=highlight, group="child")
            else:
                arrow = "▶" if b.is_multi else " "
                self._add_row(bi, b, b.superset, arrow, all_rules)
            if b.id == keep_bid:
                bound_row = first
                for i in range(first, len(self._row_map)):
                    if _rule_key(self._row_map[i].rule) == keep_rule:
                        target_row = i
                        break
        if target_row is None:
            if bound_row is not None:
                target_row = bound_row
            else:
                target_row = min(keep_index or 0, max(len(self._row_map) - 1, 0))
        self._update_filter_bar()
        if self._row_map:
            offs = [0]
            for h in self._row_heights:
                offs.append(offs[-1] + h)
            top = offs[target_row]
            end = target_row + 1
            if reveal_bound:
                bi = self._row_map[target_row].bound_idx
                while end < len(self._row_map) and self._row_map[end].bound_idx == bi:
                    end += 1
            self.keep_scroll(prev_scroll, top, offs[end], center=center)
            self.move_cursor(row=target_row, scroll=False)

    def _add_row(self, bi: int, b: al.Bound, r: al.Rule, arrow: str,
                 all_rules: list[al.Rule], highlight: str = "", group: str = "") -> None:
        c = _SOURCE_COLOR.get(r.source, "")
        if group == "parent":
            c = f"bold {c}"
        paint = (lambda t: f"[{c}]{t}[/]") if c else (lambda t: t)
        entry = _wrap_host(r.host, self._col_width("ENTRY"), highlight=highlight)
        file_cell = wrap_cell(al.file_for(r), self._col_width("FILE"))
        height = max(entry.count("\n") + 1, file_cell.count("\n") + 1, 1)
        self.add_row(paint(arrow), paint(r.source), paint(entry), paint(r.ports or "-"),
                     paint(file_cell), height=height)
        self._row_heights.append(height)
        self._row_map.append(_DisplayRow(bound_idx=bi, rule=r, arrow=arrow, group=group))

    # ---- selection / navigation ----

    def _current_row(self) -> _DisplayRow | None:
        idx = self.cursor_row
        if idx is None or idx < 0 or idx >= len(self._row_map):
            return None
        return self._row_map[idx]

    def _current_key(self):
        """(bound_id, rule_key) of the cursor row, or None."""
        dr = self._current_row()
        if not dr or dr.bound_idx >= len(self._bounds):
            return None
        return (self._bounds[dr.bound_idx].id, _rule_key(dr.rule))

    def filter(self, needle: str) -> None:
        """`/` search: show only bounds with a member host containing needle."""
        self._needle = needle.lower()
        self._render()

    def _update_filter_bar(self) -> None:
        total = sum(len(b.members) for b in self._bounds)
        shown = sum(len(b.members) for b in self._bounds
                    if not self._needle or any(self._needle in r.host.lower() for r in b.members))
        try:
            self.app.query_one("#rules-filter").show(self._needle, shown, total)
        except Exception:
            pass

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
        self._render(keep=(b.id, _rule_key(b.superset)), reveal_bound=True)

    def action_collapse(self) -> None:
        dr = self._current_row()
        if not dr:
            return
        b = self._bounds[dr.bound_idx]
        if not b.is_multi or b.id not in self._expanded:
            return
        self._expanded.discard(b.id)
        self._render(keep=(b.id, _rule_key(b.superset)))

    def action_toggle_expand(self) -> None:
        """Spacebar: expand a collapsed bound, collapse an expanded one."""
        dr = self._current_row()
        if not dr:
            return
        b = self._bounds[dr.bound_idx]
        if not b.is_multi:
            return
        expanding = b.id not in self._expanded
        if expanding:
            self._expanded.add(b.id)
        else:
            self._expanded.discard(b.id)
        self._render(keep=(b.id, _rule_key(b.superset)), reveal_bound=expanding)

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
        self._render()

    # ---- expanded-row background ----
    def _get_row_style(self, row_index: int, base_style: Style) -> Style:
        style = super()._get_row_style(row_index, base_style)
        rm = getattr(self, "_row_map", None)
        if rm and 0 <= row_index < len(rm):
            g = rm[row_index].group
            if g == "parent":
                return style + _PARENT_BG
            if g == "child":
                return style + _CHILD_BG
        return style

    # ---- sorting ----
    def on_data_table_header_selected(self, event: DataTable.HeaderSelected) -> None:
        if event.column_key is None:
            return
        key = str(event.column_key.value)
        if key not in COLS:
            return
        self._sort.promote(key)
        self._render()

    def action_sort_popup(self) -> None:
        from .sort_popup import SortScreen
        self.app.push_screen(SortScreen(self._sort, on_change=self._render),
                             callback=self._refocus)

    # ---- CRUD (project rows only) ----

    def _refocus(self, result=None) -> None:
        def _do():
            try:
                self.focus()
            except Exception:
                pass
        self.app.call_after_refresh(_do)

    def _need_project(self) -> bool:
        if self._project_id:
            return True
        self.app.show_banner("No sandbox selected.",
                             [("o", "open the sandbox list", self.app._focus_table)])
        return False

    def _baseline_redirect(self, r: al.Rule) -> None:
        self.app.show_banner("Baseline rules are edited in [b]Network Rules (Global)[/b].",
                             [("o", "open it there", lambda: self.app.open_global_rule(r))])

    def focus_rule(self, kind: str, raw: str, center: bool = True) -> None:
        """Reload, then put the cursor on the project rule `raw` (expanding its
        bound if needed) and centre it in the view."""
        self._bounds = al.bounds_for(self._project_id)
        for b in self._bounds:
            r = next((m for m in b.members if m.source == "project" and m.kind == kind
                      and m.raw.lower() == raw.lower()), None)
            if r is not None:
                if b.is_multi and r is not b.superset:
                    self._expanded.add(b.id)
                self._render(keep=(b.id, _rule_key(r)), center=center)
                return
        self._render()

    def action_create_rule(self) -> None:
        if not self._need_project():
            return

        def on_save(kind, full, _cat):
            al.add_project(self._project_id, kind, full)
            self.focus_rule(kind, full)
            self.app.notify("rule created")

        self.app.push_screen(RuleForm("create rule", on_save=on_save), callback=self._refocus)

    def action_edit_rule(self) -> None:
        r = self.selected_rule()
        if r is None:
            return
        if r.source != "project":
            self._baseline_redirect(r)
            return
        entry, ports = split_raw(r.raw)
        old = r.raw

        def on_save(kind, full, _cat):
            al.edit_project(self._project_id, kind, old, full)
            self.focus_rule(kind, full)
            self.app.notify("rule updated")

        self.app.push_screen(RuleForm("edit rule", kind=r.kind, entry=entry, ports=ports,
                                      editing=True, on_save=on_save),
                             callback=self._refocus)

    def action_delete_rule(self) -> None:
        r = self.selected_rule()
        if r is None:
            return
        if r.source != "project":
            self._baseline_redirect(r)
            return
        idx = self.cursor_row
        al.delete_project(self._project_id, r.kind, r.raw)
        self._bounds = al.bounds_for(self._project_id)
        self._render(keep_index=idx)
        self.app.notify("rule deleted")
