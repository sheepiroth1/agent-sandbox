"""Create / edit a network rule (per-project and baseline share this form).

    ╭ create rule ─────────────────────────────────────────────╮
    │ Type                      domain                      ▼  │   space opens the list
    │ Entry                     example.com or *.example.com   │   domain
    │                           [10.0.0.1             ] / [32] │   ip (32 = faded hint)
    │ Ports                     443 · 80,443 · 8000-8100       │   required
    │ Protocol                  choose                      ▼  │   tcp · udp · tcp,udp
    │ Category                  (baseline only; ghost text +   │
    │                            dropdown of existing ones)    │
    │                                                          │
    │ enter:create  space:select type  tab:next  shift+tab:prev│
    ╰──────────────────────────────────────────────────────────╯

Errors appear in a red box directly above the field that's wrong, on top of
the row above (Popup.show_error) — the form never shifts. Ports are
required: the gateway ignores a rule without ports ("allows nothing").

Protocol is required and has no default: ``tcp``, ``udp`` or ``tcp,udp``,
written as ``:<ports>/<protocol>``. A rule without one allows nothing.

Type ``ip`` = an address box + a prefix box. An existing ip rule those can't
show (an ``@keyword`` like ``@wsl-host``, IPv6) is edited in one plain text box.
The ``/32`` hint is display only: an empty prefix isn't written to the rule.
"""
from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Vertical
from textual.suggester import SuggestFromList
from textual.widgets import Input, Select

from ..controllers import allowlist as al
from ..widgets.assist_input import AssistInput, prefix_candidates
from ..widgets.form import (PORTS_RESTRICT, ActionPanel, IPv4Field, SpaceSelect, assist_row,
                            check_domain, check_ports, row)
from ..widgets.popup import Popup

KINDS = [("domain", "domain"), ("ip", "ip")]
PROTOCOLS = [("tcp", "tcp"), ("udp", "udp"), ("tcp,udp", "tcp,udp")]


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
        # 'ports/proto' (from split_raw) -> ports + protocol. No protocol (or an
        # unknown one) -> none selected: the user must choose.
        ports, sep, proto = ports.rpartition('/') if '/' in ports else (ports, '', '')
        try:
            self._protocol = ','.join(al.reuse.merge_allowlist.parse_protocol(proto)) if sep \
                else None
        except ValueError:
            self._protocol = None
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
                                     restrict=PORTS_RESTRICT,
                                     placeholder="443 · 80,443 · 8000-8100"))
            proto_kw = {"value": self._protocol} if self._protocol else {}
            yield row("Protocol", SpaceSelect(PROTOCOLS, id="rf-proto", classes="field",
                                              allow_blank=True, prompt="choose",
                                              **proto_kw))
            if self._category is not None:
                names = sorted({c.name for k in ("domain", "ip")
                                for c in al.baseline_category_files(k) if c.name})
                # Ghost text + dropdown of the existing categories (like the
                # project folder in create sandbox).
                yield assist_row("Category", AssistInput(
                    self._category, id="rf-category", compact=True, classes="field",
                    suggester=SuggestFromList(names, case_sensitive=False),
                    candidates=prefix_candidates(lambda: names),
                    placeholder="blank = catch-all; a new name creates one"))
            yield ActionPanel(("enter", "save" if self._editing else "create"), ("space", "select"),
                              nav=True)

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
            self.clear_error()

    # ---- save ----
    class _Bad(ValueError):
        """A validation error and the field it belongs to."""
        def __init__(self, msg: str, field) -> None:
            super().__init__(msg)
            self.field = field

    def _check(self, field, fn, *args):
        try:
            return fn(*args)
        except ValueError as e:
            raise self._Bad(str(e), field) from None

    def _full(self) -> tuple[str, str]:
        """(kind, 'entry[:ports]'); raises _Bad(message, field)."""
        kind = self._kind_value()
        ports_in = self.query_one("#rf-ports", Input)
        ports = ports_in.value.strip()
        if kind == "domain":
            w = self.query_one("#rf-domain", Input)
            entry = w.value.strip()
            if not entry:
                raise self._Bad("enter a domain, e.g. example.com or *.example.com", w)
            err = check_domain(entry)
            if err:
                raise self._Bad(err, w)
            try:
                al.normalize_domain(entry)
            except ValueError:
                # Passed the plain-English check but not the gateway's.
                raise self._Bad(f"not a valid domain name: {entry}", w) from None
        elif self._ip_plain:
            w = self.query_one("#rf-ip-plain", Input)
            entry = w.value.strip()
            if not entry:
                raise self._Bad("enter an IP, CIDR or @keyword", w)
        else:
            w = self.query_one(IPv4Field)
            err = w.validate()
            if err:
                raise self._Bad(err, w)
            entry = w.value
        err = check_ports(ports)
        if err:
            raise self._Bad(err, ports_in)
        self._check(ports_in, al.parse_port_spec, ports)
        proto_in = self.query_one("#rf-proto", Select)
        if proto_in.is_blank():
            raise self._Bad("choose a protocol: tcp, udp or tcp,udp "
                            "(a rule without one allows nothing)", proto_in)
        full = f"{entry}:{ports}/{proto_in.value}"
        if kind == "ip":
            self._check(w, al.parse_ip_port_entry, full)
        self._entry_field = w
        return kind, full

    def submit(self) -> None:
        self._entry_field = None
        try:
            kind, full = self._full()
            cat = (self.query_one("#rf-category", Input).value.strip()
                   if self._category is not None else None)
            if self._on_save is not None:
                self._on_save(kind, full, cat)
        except self._Bad as e:
            self.show_error(str(e), e.field)
            return
        except ValueError as e:
            # From the save itself (e.g. already in the file, or the file it
            # goes to is invalid): about the entry.
            self.show_error(str(e) or "invalid entry", self._entry_field)
            return
        self.dismiss()
