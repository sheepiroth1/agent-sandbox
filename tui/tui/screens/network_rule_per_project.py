"""Network Rules — per-project right tab + add/edit form.

Renders the merged baseline∪project allowlist as a **Tree** of collapsable
bound units: each bound is a parent node showing its superset (most-permissive)
rule; expanding reveals the member rules. Using a Tree (instead of a DataTable)
means expand/collapse never shifts the viewport — the view stays put and the
user scrolls to see children that fall below.

Sorting is multi-column (see ``sorting.SortEngine``): click a heading to sort by
it (toggle direction on repeat); shift-click to add a column as a secondary
tie-breaker.
"""
from __future__ import annotations

from dataclasses import dataclass

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.message import Message
from textual.screen import ModalScreen
from textual.widgets import Input, Label, Static, Tree
from textual.widgets.tree import TreeNode

from ..controllers import allowlist as al
from ..sorting import SortEngine
from ..textutil import wrap_lines


# Column order + fixed widths (the Tree indents children, so perfect column
# alignment across levels isn't possible; columns within each row stay aligned).
COLS = ["SOURCE", "ENTRY", "PORTS", "FILE"]
_COL_W = {"SOURCE": 9, "ENTRY": 24, "PORTS": 10, "FILE": 18}
# Tree reserves ~2 cells for its expand icon; the header pads to match.
_TREE_PAD = 2


def _col_value(r: al.Rule, col: str) -> str:
    if col == "SOURCE":
        return r.source
    if col == "ENTRY":
        return r.host
    if col == "PORTS":
        return r.ports or ""
    if col == "FILE":
        return al.file_for(r)
    return ""


def _wrap_host(host: str, width: int, highlight: str = "") -> str:
    """Wrap a host to ``width`` breaking at dots; bold the trailing
    ``highlight`` (the bound's common suffix) so the linkage reads."""
    text = str(host)
    if len(text) <= width:
        lines = [text]
    else:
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
        lines = out
    rendered = "\n".join(lines)
    if highlight and rendered.endswith(highlight):
        rendered = rendered[: -len(highlight)] + f"[bold]{highlight}[/bold]"
    return rendered


@dataclass
class _NodeData:
    """Carried on each TreeNode so selection/CRUD can recover the rule."""
    rule: al.Rule | None
    bound_idx: int


class _Hdr(Static):
    """A clickable column heading."""

    class SortClicked(Message):
        def __init__(self, column: str, additive: bool) -> None:
            self.column = column
            self.additive = additive
            super().__init__()

    def __init__(self, column: str, width: int) -> None:
        super().__init__("", id=f"hdr-{column}", markup=True)
        self.column = column
        self._width = width

    def render_label(self, direction: str | None) -> str:
        arrow = {"asc": " ▲", "desc": " ▼"}.get(direction, "")
        return f"{self.column}{arrow}"

    def set_direction(self, direction: str | None) -> None:
        self.update(self.render_label(direction))

    def on_click(self, event) -> None:
        event.stop()
        self.post_message(self.SortClicked(self.column, bool(getattr(event, "shift", False))))


class NetworkRules(Vertical):
    """Per-project merged allowlist as a sortable, collapsable Tree."""

    DEFAULT_CSS = """
    NetworkRules { height: 1fr; }
    NetworkRules #rules-header { height: 1; }
    NetworkRules #rules-header Horizontal { height: 1; }
    NetworkRules #rules-tree { height: 1fr; }
    NetworkRules _Hdr { color: $accent; width: auto; }
    """

    BINDINGS = [
        ("a", "add_rule", "add"),
        ("e", "edit_rule", "edit"),
        ("d", "delete_rule", "delete"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._project_id = ""
        self._bounds: list[al.Bound] = []
        self._sort = SortEngine(
            extractors={c: (lambda col=c: (lambda r: _col_value(r, col)))() for c in COLS}
        )

    # ---- compose ----
    def compose(self) -> ComposeResult:
        with Horizontal(id="rules-header"):
            yield Static(" " * _TREE_PAD)
            for c in COLS:
                yield _Hdr(c, _COL_W[c])
        yield Tree("rules", id="rules-tree")

    def on_mount(self) -> None:
        tree = self.query_one("#rules-tree", Tree)
        tree.show_root = False
        tree.show_guides = False
        tree.guide_depth = 0   # children align with parents → columns stay aligned
        tree.auto_expand = False
        # Arrow-edge navigation: LEFT exits to the right-pane tab bar.
        tree.focus()
        self._install_tree_nav()

    def _install_tree_nav(self) -> None:
        """Make LEFT on the tree hand focus to the right-pane tab bar (UP is left
        to the tree's own cursor navigation; `esc` exits globally)."""
        tree = self.query_one("#rules-tree", Tree)
        orig_on_key = type(tree)._on_key

        async def _on_key(event):
            if event.key == "left":
                try:
                    self.app._focus_right_pane()
                except Exception:
                    pass
                event.stop(); event.prevent_default()
                return
            await orig_on_key(tree, event)

        tree._on_key = _on_key

    # ---- data ----
    def set_project(self, project_id: str) -> None:
        if project_id == self._project_id:
            return
        self._project_id = project_id
        self.refresh_rules()

    def refresh_rules(self) -> None:
        if not self._project_id:
            self._bounds = []
            self._rebuild()
            return
        self._bounds = al.bounds_for(self._project_id)
        self._rebuild()

    # ---- rendering ----
    def _row_label(self, r: al.Rule, highlight: str = "", dim: bool = False) -> Text:
        style = "dim" if dim else ""
        segs = []
        for c in COLS:
            w = _COL_W[c]
            if c == "ENTRY":
                val = _wrap_host(r.host, w, highlight=highlight)
            else:
                val = _col_value(r, c)
            # pad each line to the column width
            padded = "\n".join(ln.ljust(w) for ln in val.split("\n"))
            segs.append((padded, style) if style else (padded, ""))
        return Text.assemble(*segs)

    def _rebuild(self) -> None:
        tree = self.query_one("#rules-tree", Tree)
        # remember which bound was under the cursor so we can restore it
        cur = tree.cursor_node
        keep_bound = cur.data.bound_idx if cur is not None and cur.data else None
        tree.reset("rules")
        root = tree.root
        # sort bounds by their superset's sort key; members within each bound too.
        bound_order = sorted(range(len(self._bounds)),
                             key=lambda i: self._sort.key(self._bounds[i].superset))
        target_node = None
        for i in bound_order:
            b = self._bounds[i]
            highlight = b.superset.host[2:] if b.superset.host.startswith("*.") else b.superset.host
            if b.is_multi:
                node = root.add(self._row_label(b.superset, highlight=highlight),
                                data=_NodeData(b.superset, i))
                members = self._sort.sort(b.members)
                for m in members:
                    node.add_leaf(self._row_label(m, highlight=highlight, dim=(m.source == "baseline")),
                                  data=_NodeData(m, i))
                if keep_bound == i:
                    target_node = node
            else:
                node = root.add_leaf(self._row_label(b.superset),
                                     data=_NodeData(b.superset, i))
                if keep_bound == i:
                    target_node = node
        root.expand()
        if target_node is not None:
            try:
                tree.cursor_node = target_node
            except Exception:
                pass
        else:
            try:
                tree.cursor_node = root.children[0] if root.children else None
            except Exception:
                pass

    # ---- header sort ----
    def _refresh_header(self) -> None:
        for c in COLS:
            try:
                self.query_one(f"#hdr-{c}", _Hdr).set_direction(self._sort.direction(c))
            except Exception:
                pass

    def on_hdr_sort_clicked(self, message: _Hdr.SortClicked) -> None:
        if message.additive:
            self._sort.add(message.column)
        else:
            self._sort.click(message.column)
        self._refresh_header()
        self._rebuild()

    # ---- selection / CRUD ----
    def _selected_rule(self) -> al.Rule | None:
        tree = self.query_one("#rules-tree", Tree)
        node = tree.cursor_node
        if node is None or node.data is None:
            return None
        return node.data.rule

    def _refocus(self, result=None) -> None:
        def _do():
            try:
                self.query_one("#rules-tree", Tree).focus()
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
        r = self._selected_rule()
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
        r = self._selected_rule()
        if r is None or r.source != "project":
            self.app.notify("baseline rows are edited in the Network Rules (Global) tab",
                            severity="warning")
            return
        al.delete_project(self._project_id, r.kind, r.raw)
        self.refresh_rules()
        self.app.notify("rule deleted")
        self._refocus()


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
