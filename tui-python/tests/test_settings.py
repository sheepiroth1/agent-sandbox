"""Settings (S / ⚙), theme switch, ●/○ status, action-bar format, checkbox
focus. Settings go to the harness's temp file, never ~/.config."""
from __future__ import annotations

import json
import logging

from harness import Checker, _rules, is_modal, name_of, no_side_effects, running_app


async def run(t: Checker) -> None:
    logging.disable(logging.WARNING)
    no_side_effects()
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
                tog.value == "dark" and app.focused is tog and acts == "enter: save • space: toggle", acts)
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
