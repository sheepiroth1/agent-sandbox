"""Network Rules — per-project right tab + add/edit form."""
from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import DataTable, Input, Label, Static

from ..controllers import allowlist as al


class RuleFormScreen(ModalScreen):
    """Add/edit a project rule. type = domain | ip | ip-cidr."""

    DEFAULT_CSS = """
    RuleFormScreen { align: center middle; }
    RuleFormScreen VerticalScroll { width: 64; height: auto; max-height: 80%; border: round $primary; padding: 1 2; }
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
        # Build a transient rule and check overlap against the merged set.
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
        # validate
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
    """Per-project merged allowlist: SOURCE / ENTRY / PORTS / CATEGORY / OVERLAP."""

    BINDINGS = [
        ("a", "add_rule", "add"),
        ("e", "edit_rule", "edit"),
        ("d", "delete_rule", "delete"),
    ]

    def __init__(self) -> None:
        super().__init__(cursor_type="row", id="rules-table")
        self._project_id = ""
        self._rules: list[al.Rule] = []

    def on_mount(self) -> None:
        self.add_column("SOURCE", width=9)
        self.add_column("ENTRY", width=26)
        self.add_column("PORTS", width=10)
        self.add_column("CATEGORY", width=14)
        self.add_column("OVERLAP", width=12)

    def set_project(self, project_id: str) -> None:
        self._project_id = project_id
        self.refresh_rules()

    def refresh_rules(self) -> None:
        if not self._project_id:
            self.clear()
            self._rules = []
            return
        self._rules = al.merged_view(self._project_id)
        self.clear()
        for r in self._rules:
            src = "[dim]baseline[/dim]" if r.source == "baseline" else "project"
            cat = r.category or "-"
            ov = al.overlap_for(r, self._rules)
            self.add_row(src, r.host, r.ports or "-", cat, ov)

    def selected_rule(self) -> al.Rule | None:
        idx = self.cursor_row
        if idx is None or idx < 0 or idx >= len(self._rules):
            return None
        return self._rules[idx]

    # ---- actions ----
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
        r = self.selected_rule()
        if r is None or r.source != "project":
            self.app.notify("only project rows are editable here", severity="warning")
            return
        # parse the raw into kind/entry/ports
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
        r = self.selected_rule()
        if r is None or r.source != "project":
            self.app.notify("only project rows are editable here", severity="warning")
            return
        al.delete_project(self._project_id, r.kind, r.raw)
        self.refresh_rules()
        self.app.notify("rule deleted")

