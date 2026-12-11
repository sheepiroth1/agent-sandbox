"""Settings (S / ⚙), theme switch, ●/○ status, action-bar format, checkbox
focus. Settings go to the harness's temp file, never ~/.config."""
from __future__ import annotations

import json
import logging

from harness import Checker, _rules, is_modal, name_of, no_side_effects, running_app


async def run(t: Checker) -> None:
    logging.disable(logging.WARNING)
    calls = no_side_effects()
    from tui import settings, state, theme
    from tui.screens.settings import SettingsPopup
    t.check("settings write to a temp file (not ~/.config)",
            settings.FILE == _rules["settings"] and not str(settings.FILE).startswith(str(state.CONFIG_DIR)),
            settings.FILE)
    theme.set_mode("dark")

    async with running_app(notifications=True) as (app, pilot):
        t.check("app uses the Okabe–Ito dark theme", app.theme == "sandbox-dark", app.theme)

        # ---- top bar: ⚙ above the gateway status, gateway ●/○ ----
        btn, gw = app.query_one("#settings-btn"), app.query_one("#gw")
        t.check("⚙ top right, above the gateway status", str(btn.render()).strip() == "⚙"
                and btn.region.y < gw.region.y and btn.region.right == gw.region.right
                and btn.region.width >= 5, (btn.region, gw.region))
        app._apply_gateway("running"); await pilot.pause(0.1)
        t.check("gateway running: '● gateway: running' (green)", str(gw.render()) == "● gateway: running"
                and not gw.has_class("stopped"), str(gw.render()))
        app._apply_gateway("exited"); await pilot.pause(0.1)
        t.check("gateway stopped: '○ gateway: exited' (red)", str(gw.render()) == "○ gateway: exited"
                and gw.has_class("stopped"), str(gw.render()))
        sb = app.query_one("#sandbox-table")
        import re
        icons = {re.sub(r"\[/?[^\]]*\]", "", str(sb.get_row_at(i)[0])) for i in range(sb.row_count)}
        t.check("sandbox list: ● running / ○ stopped (no ▶ / ■)",
                icons and all(i in ("●", "○", "◐", "·", "") for i in icons), icons)

        # ---- action bar format: key bold + key colour, `: `, dim • ----
        kb = app.query_one("#kb-left")
        content = kb.render()
        spans = [(content.plain[s.start:s.end], str(s.style)) for s in content.spans]
        key_spans = [txt for txt, st in spans if "bold" in st and theme.c("key") in st.lower()]
        sep_spans = [txt for txt, st in spans if theme.c("sep") in st.lower()]
        t.check("keybar: keys bold in the key colour, `key: action`",
                "c" in key_spans and "c: create" in content.plain, (spans[:4], content.plain))
        t.check("keybar: • in the separator colour", sep_spans and all(s.strip() == "•" for s in sep_spans),
                sep_spans)
        common = str(app.query_one("#kb-common").render())
        t.check("global line in the same format, with S: settings", "S: settings" in common
                and " • " in common, common)

        # ---- S opens settings; space toggles; enter saves + applies ----
        app._focus_table(); await pilot.pause(0.2)
        await pilot.press("S"); await pilot.pause(0.4)
        t.check("S opens the settings popup", isinstance(app.screen, SettingsPopup))
        tog = app.screen.query_one("#set-theme")
        acts = str(app.screen.query_one("ActionPanel").render())
        t.check("settings: theme toggle (dark now), standard action panel",
                tog.value == "dark" and app.focused is tog
                and acts == "enter: save • space: toggle • tab: next • shift+tab: prev", acts)
        # ---- the row you're on is highlighted; the help panel follows it ----
        scr = app.screen
        rows = list(scr.query(".row"))
        bg = lambda r: r.styles.background
        t.check("focused row highlighted (Theme), the other row not",
                bg(rows[0]).a > 0 and bg(rows[1]).a == 0, (bg(rows[0]), bg(rows[1])))
        help_ = scr.query_one("#s-help")
        h1 = help_.plain_text()
        t.check("help panel describes Theme and its values (no old one-line DNS note)",
                "Colours of the TUI" in h1 and "dark: for a dark" in " ".join(h1.split())
                and "light: for a light" in " ".join(h1.split())
                # the values are a table: their descriptions in one column
                and "\ndark:  for a dark" in h1 and "\nlight: for a light" in h1
                and not scr.query(".s-note"), h1)
        box_before = scr.query_one(".popup-box").region
        await pilot.press("tab"); await pilot.pause(0.3)
        h2 = help_.plain_text()
        t.check("tab to DNS filter: highlight + help move with it",
                bg(rows[1]).a > 0 and bg(rows[0]).a == 0
                and "Resolves sandbox DNS and updates firewall accordingly" in h2
                and "builtin: custom-built. Better compatibility with the sandbox setup. May miss "
                    "edge cases. Requires maintenance if there are changes to the DNS."
                    in " ".join(h2.split())
                and "dnsmasq: widely used. Lesser compatibility with the sandbox setup. Handles "
                    "most edge cases. Minimal maintenance." in " ".join(h2.split()), h2)
        t.check("help panel fits (fixed height) — the popup doesn't move",
                scr.query_one(".popup-box").region == box_before
                and len(h2.splitlines()) <= help_.size.height, (box_before, help_.size, h2))
        await pilot.press("shift+tab"); await pilot.pause(0.2)
        await pilot.press("space"); await pilot.pause(0.2)
        t.check("space toggles to light", tog.value == "light")
        await pilot.press("enter"); await pilot.pause(0.6)
        saved = json.loads(settings.FILE.read_text()) if settings.FILE.exists() else {}
        t.check("enter: saved + applied (light theme, popup closed)",
                saved.get("theme") == "light" and theme.MODE == "light" and app.theme == "sandbox-light"
                and not is_modal(app), (saved, theme.MODE, app.theme))
        content = app.query_one("#kb-left").render()
        t.check("bars repainted in the light palette",
                any(theme.PALETTES["light"]["key"] in str(s.style).lower() for s in content.spans))
        # ---- the ⚙ button opens it too; esc cancels ----
        await pilot.click("#settings-btn"); await pilot.pause(0.4)
        t.check("clicking ⚙ opens settings", isinstance(app.screen, SettingsPopup))
        await pilot.press("space", "escape"); await pilot.pause(0.3)
        t.check("esc: nothing saved", json.loads(settings.FILE.read_text()).get("theme") == "light"
                and theme.MODE == "light" and not is_modal(app))
        app.apply_theme("dark"); await pilot.pause(0.2)

        # ---- DNS filter: settings.conf (a temp copy); a change restarts the gateway ----
        from tui.controllers import admin
        from tui.screens.build_images import ConfirmScreen
        conf = _rules["settings_conf"]
        t.check("settings.conf is a temp copy", admin.SETTINGS_CONF == conf
                and conf != admin.REPO_ROOT / "settings.conf", conf)
        admin.set_dns_filter("dnsmasq")
        calls.clear()

        async def open_dns():
            await pilot.press("S"); await pilot.pause(0.4)
            await pilot.press("tab"); await pilot.pause(0.2)
            return app.screen.query_one("#set-dns")

        dns = await open_dns()
        t.check("DNS filter row shows settings.conf (dnsmasq), tab reaches it",
                dns.value == "dnsmasq" and app.focused is dns, (dns.value, app.focused))
        # unchanged: no confirm, no restart
        await pilot.press("enter"); await pilot.pause(0.4)
        t.check("unchanged DNS filter: no confirm, no restart",
                not is_modal(app) and not calls, calls)

        # ---- ⟳ tag on the DNS row; restart notice only while a change is pending ----
        app._gw_status = "running"
        dns = await open_dns()
        scr = app.screen
        labels = [str(l.render()) for l in scr.query(".row > .label")]
        from tui.screens.settings import DISRUPTIVE
        t.check("every DISRUPTIVE setting's row has the ⟳ tag, the others don't",
                labels[1] == "DNS filter ⟳" and "⟳" not in labels[0]
                and set(DISRUPTIVE) == {"set-dns"}, labels)
        notice = scr.query_one("#s-restart")
        box0 = scr.query_one(".popup-box").region
        t.check("no restart notice while nothing changed", str(notice.render()).strip() == "")
        await pilot.press("space"); await pilot.pause(0.2)
        txt = str(notice.render())
        from textual.color import Color
        t.check("change while the gateway runs: restart notice, in the warning colour",
                txt.startswith("! saving restarts the gateway")
                and all(abs(a - b) <= 2 for a, b in zip(notice.styles.color.rgb,
                                                         Color.parse(theme.c("warning")).rgb)),
                (txt, notice.styles.color))
        mark = [str(s.style) for s in notice.render().spans if s.start == 0 and s.end == 1]
        t.check("notice mark '!' (1 cell, not ⚠): bold, in the warning colour",
                mark and "bold" in mark[0] and theme.c("warning").lower() in mark[0].lower(), mark)
        t.check("notice slot reserved: popup box unchanged", scr.query_one(".popup-box").region == box0,
                (box0, scr.query_one(".popup-box").region))
        await pilot.press("space"); await pilot.pause(0.2)
        t.check("toggle back: notice gone", str(notice.render()).strip() == "")
        app._gw_status = "exited"
        await pilot.press("space"); await pilot.pause(0.2)
        t.check("gateway stopped: no restart notice (nothing restarts)",
                str(notice.render()).strip() == "")
        app._gw_status = "running"
        await pilot.press("escape"); await pilot.pause(0.3)

        # gateway running + change: confirm; n keeps settings.conf
        dns = await open_dns()
        await pilot.press("space", "enter"); await pilot.pause(0.4)
        t.check("change while running: y/n confirm popup", isinstance(app.screen, ConfirmScreen)
                and "dnsmasq to builtin" in str(app.screen.query_one(".c-header").render()))
        await pilot.press("n"); await pilot.pause(0.4)
        t.check("n: back to settings (choice kept, DNS row focused), nothing saved, no restart",
                isinstance(app.screen, SettingsPopup) and dns.value == "builtin" and app.focused is dns
                and admin.dns_filter_setting() == "dnsmasq" and not calls,
                (app.screen, dns.value, app.focused, calls))
        # esc on the confirm = no as well; esc again closes settings
        await pilot.press("enter"); await pilot.pause(0.4)
        await pilot.press("escape"); await pilot.pause(0.4)
        t.check("esc on confirm: back to settings, unchanged, no restart",
                isinstance(app.screen, SettingsPopup) and admin.dns_filter_setting() == "dnsmasq"
                and not calls, (app.screen, calls))
        await pilot.press("escape"); await pilot.pause(0.3)
        t.check("esc on settings: closed, nothing saved",
                not is_modal(app) and admin.dns_filter_setting() == "dnsmasq" and not calls)
        # y: settings.conf written, gateway restarted with DNS_FILTER=builtin
        sent = []
        real_run = admin.run
        admin.run = lambda cmd: (sent.append(cmd), calls.append(("admin", cmd.description)),
                                 (True, "ok (stub)"))[-1]
        dns = await open_dns()
        await pilot.press("space", "enter"); await pilot.pause(0.4)
        await pilot.press("y"); await pilot.pause(0.8)
        t.check("y: settings.conf says builtin, gateway restarted with DNS_FILTER=builtin",
                admin.dns_filter_setting() == "builtin" and len(sent) == 1
                and sent[0].env == {"DNS_FILTER": "builtin"} and "stop_gateway" in sent[0].argv[-1],
                (admin.dns_filter_setting(), [(c.description, c.env) for c in sent]))
        t.check("settings.conf keeps its comments, one DNS_FILTER line",
                conf.read_text().count("DNS_FILTER=") == 1 and "#   builtin" in conf.read_text())
        # gateway stopped + change: saved, no confirm, no restart
        app._gw_status = "exited"; sent.clear()
        dns = await open_dns()
        await pilot.press("space", "enter"); await pilot.pause(0.4)
        t.check("change while stopped: saved, no confirm, no restart",
                admin.dns_filter_setting() == "dnsmasq" and not sent and not is_modal(app), sent)
        admin.run = real_run

        # ---- checkbox: the focus highlight is ON the [ ] ----
        from tui.screens.create_sandbox import CreateSandboxScreen
        app.push_screen(CreateSandboxScreen()); await pilot.pause(0.4)
        eg = app.screen.query_one("#cs-egress")
        eg.focus(); await pilot.pause(0.2)
        r = eg.render()
        t.check("checkbox renders only the box (no padded label beside it)",
                r.plain == "[x]" and eg.region.width == 3, (r.plain, eg.region))
        st = eg.get_visual_style("toggle--button")
        t.check("focused checkbox: the [x] itself is highlighted",
                st.background is not None and st.bold, st)
        await pilot.press("escape"); await pilot.pause(0.2)
    theme.set_mode("dark")
