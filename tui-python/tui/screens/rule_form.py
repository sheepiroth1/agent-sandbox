"""Create / edit a network rule (per-project and baseline share this form).

    ╭ create rule ─────────────────────────────────────────────╮
    │ Type                      domain                      ▼  │   space opens the list
    │ Entry                     example.com or *.example.com   │   domain
    │                           [10.0.0.1             ] / [32] │   ip (32 = faded hint)
    │ Ports                     all ports, or 443 · 80,443 · … │
    │ File                      (baseline only)                │
    │                                                          │
    │ ╭ error ───────────────────────────────────────────────╮ │
    │ │ invalid domain: …                                    │ │
    │ ╰──────────────────────────────────────────────────────╯ │
    │                                                          │
    │ enter:create  space:select type                          │
    ╰──────────────────────────────────────────────────────────╯

Type ``ip`` = an address box + a prefix box. An existing ip rule those can't
show (an ``@keyword`` like ``@wsl-host``, IPv6) is edited in one plain text box.
The ``/32`` hint is display only: an empty prefix isn't written to the rule.
"""
from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import Input, Select

from ..controllers import allowlist as al
from ..widgets.form import ActionPanel, ErrorPanel, IPv4Field, SpaceSelect, row
from ..widgets.popup import Popup

KINDS = [("domain", "domain"), ("ip", "ip")]


def split_raw(raw: str) -> tuple[str, str]:
    """'host:ports' -> (host, ports). IPv6 hosts keep their colons."""
    if raw.count(":") > 1 and not raw.startswith("["):
        return raw, ""  # bare IPv6
    host, sep, ports = raw.rpartition(":")
    return (host, ports) if sep else (raw, "")


class RuleForm(Popup):
    DEFAULT_CSS = "RuleForm .popup-box { width: 84; }"

    def __init__(self, title: str, *, kind: str = "domain", entry: str = "", ports: str = "",
                 category: str | None = None, editing: bool = False, on_save=None) -> None:
        super().__init__()
        self._title = title
        self._kind = kind if kind in ("domain", "ip") else "domain"
        self._entry = entry
        self._ports = ports
        self._category = category       # None = no File row (per-project form)
        self._editing = editing
        self._on_save = on_save         # (kind, full, category) -> None; may raise ValueError
        # Existing ip values the mask can't show (e.g. @wsl-host) use plain text.
        self._ip_plain = self._kind == "ip" and bool(entry) and not IPv4Field.fits(entry)

    def compose(self) -> ComposeResult:
        with Vertical(classes="popup-box") as v:
            v.border_title = self._title
            yield row("Type", SpaceSelect(KINDS, value=self._kind, id="rf-kind", classes="field"))
            yield row("Entry",
                      Input(self._entry if self._kind == "domain" else "", id="rf-domain",
                            placeholder="example.com or *.example.com", compact=True,
                            classes="field"),
                      IPv4Field(self._entry if self._kind == "ip" and not self._ip_plain else "",
                                id="rf-ip"),
                      Input(self._entry if self._ip_plain else "", id="rf-ip-plain",
                            placeholder="IP, CIDR or @keyword", compact=True, classes="field"),
                      id="rf-entry-row")
            yield row("Ports", Input(self._ports, id="rf-ports", compact=True, classes="field",
                                     placeholder="all ports, or 443 · 80,443 · 8000-8100"))
            if self._category is not None:
                yield row("File", Input(self._category, id="rf-category", compact=True, classes="field",
                                        placeholder="blank = catch-all file; a new name creates one"))
            yield ErrorPanel(id="rf-error")
            yield ActionPanel(("enter", "save" if self._editing else "create"), ("space", "select type"))

    def on_mount(self) -> None:
        self._show_entry(self._kind)
        w = self._entry_widget()
        if isinstance(w, IPv4Field):
            w.focus_first()
        else:
            w.focus()

    # ---- type switch ----
    def _kind_value(self) -> str:
        return str(self.query_one("#rf-kind", Select).value)

    def _entry_widget(self):
        if self._kind_value() == "domain":
            return self.query_one("#rf-domain", Input)
        return self.query_one("#rf-ip-plain" if self._ip_plain else "#rf-ip")

    def _show_entry(self, kind: str) -> None:
        self.query_one("#rf-domain").display = kind == "domain"
        self.query_one("#rf-ip").display = kind == "ip" and not self._ip_plain
        self.query_one("#rf-ip-plain").display = kind == "ip" and self._ip_plain

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "rf-kind":
            self._show_entry(str(event.value))
            self.query_one(ErrorPanel).clear()

    def on_input_changed(self, event: Input.Changed) -> None:
        self.query_one(ErrorPanel).clear()

    # ---- save ----
    def _full(self) -> tuple[str, str]:
        """(kind, 'entry[:ports]'); raises ValueError with a user message."""
        kind = self._kind_value()
        ports = self.query_one("#rf-ports", Input).value.strip()
        if kind == "domain":
            entry = self.query_one("#rf-domain", Input).value.strip()
            if not entry:
                raise ValueError("enter a domain, e.g. example.com or *.example.com")
            al.normalize_domain(entry)
        elif self._ip_plain:
            entry = self.query_one("#rf-ip-plain", Input).value.strip()
            if not entry:
                raise ValueError("enter an IP, CIDR or @keyword")
        else:
            ipf = self.query_one(IPv4Field)
            err = ipf.validate()
            if err:
                raise ValueError(err)
            entry = ipf.value
        if ports:
            al.parse_port_spec(ports)
        full = f"{entry}:{ports}" if ports else entry
        if kind == "ip":
            al.parse_ip_port_entry(full)
        return kind, full

    def submit(self) -> None:
        err = self.query_one(ErrorPanel)
        try:
            kind, full = self._full()
            cat = self.query_one("#rf-category", Input).value.strip() \
                if self._category is not None else None
            if self._on_save is not None:
                self._on_save(kind, full, cat)
        except ValueError as e:
            err.show(str(e) or "invalid entry")
            return
        self.dismiss()
