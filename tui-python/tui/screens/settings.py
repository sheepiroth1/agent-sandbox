"""Settings popup (``S`` anywhere, or the ⚙ button top right) — the same
layout as the create popups.

    ╭ settings ────────────────────────────────────────────────────╮
    │ Theme                      ▌ dark ▐  light                    │
    │▒DNS filter ⟳▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▌ builtin ▐▒ dnsmasq▒▒▒▒▒▒▒▒▒▒▒▒▒▒│ <- the row you're on;
    │                                                               │    ⟳ = a change restarts
    │ ┃ Resolves sandbox DNS and updates firewall accordingly.      │ <- help for that row
    │ ┃ dnsmasq: One process per sandbox (~5 MB RAM each).          │    (fixed height:
    │ ┃ builtin: Single shared filter in gateway; constant memory.  │     nothing moves)
    │                                                               │
    │ ! saving restarts the gateway: running sandboxes lose network │ <- only while such a
    │   for a few seconds                                           │    change is pending
    │ enter: save • space: toggle • tab: next • shift+tab: prev     │
    ╰───────────────────────────────────────────────────────────────╯

The focused row is highlighted (every popup does this, widgets/form.py). The
help panel describes the setting on that row and each of its values; it
changes as focus moves, like the contextual keybar.

Every setting whose change can disrupt something (a restart, dropped
connections) is listed in DISRUPTIVE. That one table gives it a yellow ⟳ tag
on its row label (always visible) and a yellow line above the action panel
while a change to it is pending and would really disrupt (e.g. the gateway
runs). The notice slot is reserved (one 2-line slot per disruptive setting),
so nothing moves.

Theme: saved to ~/.config/agent-sandbox/settings.json (tui/settings.py) and
applied at once; a saved theme wins over the detected one.

DNS filter: DNS_FILTER in the repo's settings.conf (read by start_gateway.py).
A change needs a gateway restart, so when the gateway is running a y/n popup
asks first: y writes settings.conf and restarts the gateway with the new
value; n / esc return to the settings popup (choices kept, nothing saved).
When the gateway is not running
the value is just saved and used at its next start.
"""
from __future__ import annotations

from rich.markup import escape
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.message import Message
from textual.widgets import Static

from .. import settings, theme
from ..controllers import admin as adm
from ..widgets.form import ActionPanel, row
from ..widgets.popup import Popup


class ToggleValue(Static, can_focus=True):
    """Two-value toggle (space flips): the chosen value is drawn as a
    highlighted chip, the other plain beside it."""

    BINDINGS = [Binding("space", "toggle", "toggle", show=False)]
    DEFAULT_CSS = """
    ToggleValue { width: 1fr; height: 1; }
    ToggleValue:focus { background: $boost; }
    """

    def __init__(self, values: tuple[str, str], value: str, **kw) -> None:
        super().__init__("", **kw)
        self.values = values
        self.value = value if value in values else values[0]

    def on_mount(self) -> None:
        self._paint()

    def _paint(self) -> None:
        parts = []
        for v in self.values:
            parts.append(f"[bold reverse {theme.c('key')}] {v} [/]" if v == self.value else f" {v} ")
        self.update("  ".join(parts))

    class Changed(Message):
        pass

    def action_toggle(self) -> None:
        a, b = self.values
        self.value = b if self.value == a else a
        self._paint()
        self.post_message(self.Changed())

    def on_click(self) -> None:
        self.action_toggle()


# What each setting does: (summary, [(value, what it means)]). Shown in the
# help panel for the focused row.
SETTING_HELP = {
    "set-theme": (
        "Colours of the TUI. Applies at once and is kept for the next start.",
        [("dark", "for a dark terminal background"),
         ("light", "for a light terminal background")]),
    "set-dns": (
        "Resolves sandbox DNS and updates firewall accordingly.",
        [("builtin", "custom-built. Better compatibility with the sandbox setup. May miss "
                     "edge cases. Requires maintenance if there are changes to the DNS."),
         ("dnsmasq", "widely used. Lesser compatibility with the sandbox setup. Handles most "
                     "edge cases. Minimal maintenance.")]),
}


# Settings whose change can disrupt something. field id ->
# (notice shown while a change is pending, "does it disrupt now?" check).
# Adding an entry gives the setting the ⟳ tag and the notice line.
DISRUPTIVE = {
    "set-dns": ("saving restarts the gateway: running sandboxes lose network "
                "for a few seconds",
                lambda app: getattr(app, "_gw_status", "?") == "running"),
}
DISRUPT_TAG = "⟳"
NOTICE_MARK = "!"  # starts each notice line, bold in the warning colour


class RestartNotice(Static):
    """Yellow lines above the action panel, one per pending change that would
    disrupt something. One 2-line slot per disruptive setting is reserved
    (the popup never moves); empty when there's nothing to say."""

    DEFAULT_CSS = """
    RestartNotice { margin-top: 1; color: $warning; }
    """

    def on_mount(self) -> None:
        self.styles.height = 2 * max(1, len(DISRUPTIVE))


class SettingHelp(Static):
    """The help panel: what the setting on the focused row does (normal text),
    then each value as a borderless table: the value name in its own column
    (key colour), its description in the next one (muted colour), wrapping
    there, so the values line up and stand apart from the setting's text.

    Height: that of the longest help at the panel's width, so every help fits
    and the popup never moves when focus changes."""

    DEFAULT_CSS = """
    SettingHelp {
        height: 4; margin-top: 1; padding: 0 1;
        border-left: thick $primary; background: $primary 8%; color: $text;
    }
    """
    _field_id = None

    @classmethod
    def renderable(cls, field_id: str | None):
        from rich.console import Group
        from rich.table import Table
        from rich.text import Text
        summary, values = SETTING_HELP.get(field_id or "", ("", []))
        grid = Table.grid(padding=(0, 1))
        grid.add_column(no_wrap=True)
        grid.add_column(ratio=1)
        for value, text in values:
            grid.add_row(Text(f"{value}:", style=f"bold {theme.c('key')}"),
                         Text(text, style=theme.c("muted")))
        return Group(Text(summary), grid)

    def show_for(self, field_id: str | None) -> None:
        self._field_id = field_id
        self.update(self.renderable(field_id))

    def plain_text(self) -> str:
        """What the panel shows, as lines of text at its width (for tests)."""
        width = max(self.content_size.width, 1)
        options = self.app.console.options.update_width(width)
        lines = self.app.console.render_lines(self.renderable(self._field_id), options, pad=False)
        return "\n".join("".join(seg.text for seg in line).rstrip() for line in lines)

    def on_resize(self, event) -> None:
        """Fit the longest help at this width (wrapping depends on it)."""
        width = self.content_size.width
        if width <= 0:
            return
        options = self.app.console.options.update_width(width)
        lines = max(len(self.app.console.render_lines(self.renderable(f), options, pad=False))
                    for f in SETTING_HELP)
        if self.styles.height is None or self.styles.height.value != lines:
            self.styles.height = lines


class SettingsPopup(Popup):

    def compose(self) -> ComposeResult:
        self._dns_before = adm.dns_filter_setting()
        with Vertical(classes="popup-box") as v:
            v.border_title = "settings"
            yield self._row("Theme", ToggleValue(("dark", "light"), theme.MODE, id="set-theme"))
            yield self._row("DNS filter", ToggleValue(adm.DNS_FILTERS, self._dns_before, id="set-dns"))
            yield SettingHelp(id="s-help")
            yield RestartNotice(id="s-restart")
            yield ActionPanel(("enter", "save"), ("space", "toggle"), nav=True)

    def on_mount(self) -> None:
        self.query_one("#set-theme").focus()
        self.query_one(SettingHelp).show_for("set-theme")

    def _row(self, label: str, field: ToggleValue):
        """A settings row; disruptive settings get the yellow ⟳ tag."""
        self._initial = getattr(self, "_initial", {})
        self._initial[field.id] = field.value
        text = escape(label)
        if field.id in DISRUPTIVE:
            text += f" [{theme.c('warning')}]{DISRUPT_TAG}[/]"
        return row(text, field)

    def on_toggle_value_changed(self, event: ToggleValue.Changed) -> None:
        self._update_notice()

    def _update_notice(self) -> None:
        lines = []
        for fid, (notice, disrupts_now) in DISRUPTIVE.items():
            changed = self.query_one(f"#{fid}", ToggleValue).value != self._initial[fid]
            if changed and disrupts_now(self.app):
                # "!" not ⚠: ⚠ is ambiguous-width (drawn 2 cells, counted 1),
                # so it runs into the text in some terminals. "!" is always 1.
                lines.append(f"[bold {theme.c('warning')}]{NOTICE_MARK}[/] {escape(notice)}")
        self.query_one(RestartNotice).update("\n".join(lines))

    def on_descendant_focus(self, event) -> None:
        f = self.focused
        if f is not None and f.id in SETTING_HELP:
            self.query_one(SettingHelp).show_for(f.id)

    def submit(self) -> None:
        app = self.app
        mode = self.query_one("#set-theme", ToggleValue).value
        dns = self.query_one("#set-dns", ToggleValue).value
        if dns != self._dns_before and getattr(app, "_gw_status", "?") == "running":
            # Ask first; nothing is saved until y. n / esc returns here.
            self._confirm_restart(app, mode, dns)
            return
        self._save_theme(app, mode)
        if dns == self._dns_before:
            app.notify(f"theme: {mode} (saved)")
            return
        if getattr(app, "_gw_status", "?") != "running":
            # Nothing to restart: start_gateway.py reads it at the next start.
            if self._save_dns(app, dns):
                app.notify(f"theme: {mode} • DNS filter: {dns} (saved; used when the gateway starts)")
            return

    def _save_theme(self, app, mode: str) -> None:
        settings.save(theme=mode)
        self.dismiss()
        app.apply_theme(mode)

    def _confirm_restart(self, app, mode: str, dns: str) -> None:
        before = self._dns_before
        from .build_images import ConfirmScreen

        def yes():
            self._save_theme(app, mode)
            if self._save_dns(app, dns):
                app._admin(adm.gateway_restart(dns))

        def no():
            # Back to the settings popup, the user's choices still there.
            self.query_one("#set-dns").focus()

        app.push_screen(ConfirmScreen(
            "restart gateway?", [], yes,
            header=(f"Change the DNS filter from {before} to {dns}?\n\n"
                    "The gateway restarts now. Running sandboxes lose network access "
                    "for a few seconds and open connections drop."),
            footer="", on_cancel=no))

    @staticmethod
    def _save_dns(app, dns: str) -> bool:
        try:
            adm.set_dns_filter(dns)
            return True
        except Exception as e:
            app.show_banner(f"Couldn't save DNS_FILTER to {adm.SETTINGS_CONF}: {e}", error=True)
            return False
