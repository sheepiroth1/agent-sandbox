"""Navigation, focus, key scoping, keybar, popups, banners."""
from __future__ import annotations

from textual.widgets import DataTable, Static, TabbedContent

from harness import (Checker, focus_rules, focus_table, goto_tab, is_modal, keybar,
                     name_of, no_side_effects, running_app)


async def run(t: Checker) -> None:
    calls = no_side_effects()
    async with running_app() as (app, pilot):
        top = app.query_one("#top-tabs", TabbedContent)
        from tui.screens.main_layout import RightPane
        rp = app.query_one(RightPane)
        sb = app.query_one("#sandbox-table", DataTable)

        # ---- keybar per focus ----
        app._focus_table(); await pilot.pause(0.2)
        t.check("keybar: sandbox list", keybar(app) ==
                "c: create • e: edit • d: delete • space: start/stop • s: shell • i: info", keybar(app))
        common = str(app.query_one("#kb-common", Static).render())
        t.check("keybar: global commands on line 2 (f5: refresh is global)",
                common == "ctrl-c: exit • /: search • f5: refresh • g: gateway • S: settings • esc: back",
                common)

        # ---- f5: refresh only the active tab ----
        from tui.screens.build_images import BuildImagesScreen
        from tui.screens.network_rule_global import GlobalRulesScreen
        from tui.screens.network_rule_per_project import NetworkRules
        hits = []
        stubs = {
            "status": (app, "_refresh_status"),
            "rules": (app.query_one(NetworkRules), "refresh_rules"),
            "global": (app.query_one(GlobalRulesScreen), "refresh_table"),
            "images": (app.query_one(BuildImagesScreen), "refresh_table"),
        }
        saved = {k: getattr(o, m) for k, (o, m) in stubs.items()}
        for k, (o, m) in stubs.items():
            setattr(o, m, (lambda k: lambda *a, **kw: hits.append(k))(k))
        msgs = []
        real_notify = app.notify
        app.notify = lambda m, **kw: msgs.append(str(m))
        # (Switching tabs reloads the new tab by itself, so count after it.)
        rp.active = "tab-rules"; app._focus_table(); await pilot.pause(0.3)
        hits.clear()
        await pilot.press("f5"); await pilot.pause(0.2)
        t.check("f5 in the sandbox list: the sandbox list only, 'refreshed sandboxes'",
                hits == ["status"] and msgs[-1:] == ["refreshed sandboxes"], (hits, msgs[-1:]))
        app.query_one(NetworkRules).focus(); await pilot.pause(0.2)
        hits.clear()
        await pilot.press("f5"); await pilot.pause(0.2)
        t.check("f5 in Network Rules (right pane): that sub-tab only, 'refreshed network rules'",
                hits == ["rules"] and msgs[-1:] == ["refreshed network rules"], (hits, msgs[-1:]))
        rp.active = "tab-netlog"; await pilot.pause(0.2)
        app.query_one("#nl-table").focus(); await pilot.pause(0.2)
        hits.clear()
        await pilot.press("f5"); await pilot.pause(0.2)
        t.check("f5 in Network Log: that sub-tab only, 'refreshed network log'",
                hits == [] and msgs[-1:] == ["refreshed network log"], (hits, msgs[-1:]))
        app.query_one("#nl-table").focus(); await pilot.press("up"); await pilot.pause(0.2)
        t.check("f5 on the right-pane tab bar: the active sub-tab",
                (await pilot.press("f5"), await pilot.pause(0.2), msgs[-1:])[2] == ["refreshed network log"],
                msgs[-1:])

        # A new tab needs nothing but refresh_view() on its widget.
        from textual.widgets import TabPane

        class NewTab(Static, can_focus=True):
            def refresh_view(self) -> str:
                hits.append("new tab")
                return "new tab"
        await rp.add_pane(TabPane("New", NewTab("new", id="new-tab-widget"), id="tab-new"))
        rp.active = "tab-new"; await pilot.pause(0.2)
        app.query_one("#new-tab-widget").focus(); await pilot.pause(0.2)
        hits.clear()
        await pilot.press("f5"); await pilot.pause(0.2)
        t.check("f5 in a newly added tab: refreshes it with no other change",
                hits == ["new tab"] and msgs[-1:] == ["refreshed new tab"], (hits, msgs[-1:]))
        await rp.remove_pane("tab-new"); rp.active = "tab-netlog"; await pilot.pause(0.2)

        await goto_tab(app, pilot, "tab-build"); app.query_one("#bi-table").focus(); await pilot.pause(0.3)
        hits.clear()
        await pilot.press("f5"); await pilot.pause(0.2)
        t.check("f5 on Build & Images: images only", hits == ["images"] and msgs[-1:] == ["refreshed images"],
                (hits, msgs[-1:]))
        await goto_tab(app, pilot, "tab-global"); await pilot.pause(0.3)
        hits.clear()
        await pilot.press("f5"); await pilot.pause(0.2)
        t.check("f5 on Network Rules (Global): global rules only",
                hits == ["global"] and msgs[-1:] == ["refreshed global rules"], (hits, msgs[-1:]))
        app.notify = real_notify
        await goto_tab(app, pilot, "tab-sandboxes"); app._focus_table(); await pilot.pause(0.3)
        hits.clear()
        await pilot.press("r"); await pilot.pause(0.2)
        t.check("r no longer refreshes", hits == [], hits)
        for k, (o, m) in stubs.items():
            setattr(o, m, saved[k])
        rp.active = "tab-netlog"; await pilot.pause(0.2)
        await focus_rules(app, pilot)
        t.check("keybar: rules", keybar(app) ==
                "c: create • e: edit • d: delete • space: expand • A: expand all • s: sort", keybar(app))
        app._focus_right_pane(); await pilot.pause(0.2)
        t.check("keybar: right tab bar has no hint", keybar(app) == "", repr(keybar(app)))
        app._focus_top_tabs(); await pilot.pause(0.2)
        t.check("keybar: top tab bar has no hint", keybar(app) == "", repr(keybar(app)))
        await focus_table(app, pilot, "tab-global", "#gr-table")
        t.check("keybar: global", keybar(app) == "c: create • e: edit • d: delete • s: sort", keybar(app))
        await focus_table(app, pilot, "tab-build", "#bi-table")
        t.check("keybar: build", keybar(app) ==
                "b: build • r: rebuild • a: rebuild+children • R: rebuild-stale • p: prune • l: log", keybar(app))
        await goto_tab(app, pilot, "tab-sandboxes")
        rp.active = "tab-config"; await pilot.pause(0.3)
        app.query_one("#config-table").focus(); await pilot.pause(0.2)
        t.check("keybar: config", keybar(app) == "d: undo", keybar(app))
        await goto_tab(app, pilot, "tab-sandboxes")
        rp.active = "tab-netlog"; app._focus_right_pane(); await pilot.pause(0.2)
        await pilot.press("left"); await pilot.pause(0.3)
        t.check("keybar: shown after ← from Network Log", "space: start/stop" in keybar(app), keybar(app))
        t.check("no panel titles above the tables", not app.query("#gr-title") and not app.query("#bi-title"))

        # ---- per-tab key scoping ----
        await focus_table(app, pilot, "tab-global", "#gr-table")
        n = len(calls)
        await pilot.press("x", "p", "a"); await pilot.pause(0.3)
        t.check("scoping: other tabs' keys / old keys do nothing on Global",
                len(calls) == n and not is_modal(app), calls[n:])
        await focus_rules(app, pilot)
        await pilot.press("n"); await pilot.pause(0.3)
        t.check("scoping: n does nothing in the rules pane", not is_modal(app), type(app.screen).__name__)
        await pilot.press("a"); await pilot.pause(0.3)
        t.check("a is no longer create (c is)", not is_modal(app), type(app.screen).__name__)
        await pilot.press("colon"); await pilot.pause(0.3)
        t.check("':' command line is gone", not is_modal(app))

        # ---- selection kept when leaving / re-entering ----
        g = await focus_table(app, pilot, "tab-global", "#gr-table")
        g.move_cursor(row=5); await pilot.pause(0.1)
        await pilot.press("escape"); await pilot.pause(0.2)
        await pilot.press("right", "left", "down"); await pilot.pause(0.4)
        t.check("selection kept: global", app.focused is g and g.cursor_row == 5, g.cursor_row)
        b = await focus_table(app, pilot, "tab-build", "#bi-table")
        if b.row_count > 2:
            b.move_cursor(row=2); await pilot.pause(0.1)
            await pilot.press("escape", "left", "right", "down"); await pilot.pause(0.4)
            t.check("selection kept: build", b.cursor_row == 2, b.cursor_row)
        from tui.screens.mounts import MountsTable
        await goto_tab(app, pilot, "tab-sandboxes")
        rp.active = "tab-mounts"; await pilot.pause(0.3)
        m = app.query_one(MountsTable)
        if m.row_count > 2:
            m.focus(); m.move_cursor(row=2); await pilot.pause(0.1)
            await pilot.press("escape", "down"); await pilot.pause(0.3)
            t.check("selection kept: mounts", m.cursor_row == 2, m.cursor_row)

        # ---- tab bars don't wrap ----
        await goto_tab(app, pilot, "tab-sandboxes")
        app._focus_top_tabs(); await pilot.pause(0.1)
        await pilot.press("left"); await pilot.pause(0.2)
        t.check("tabs: ← on first top tab stays", top.active == "tab-sandboxes", top.active)
        await pilot.press("right", "right", "right", "right"); await pilot.pause(0.3)
        t.check("tabs: → on last top tab stays", top.active == "tab-build", top.active)
        await goto_tab(app, pilot, "tab-sandboxes")
        rp.active = "tab-config"; app._focus_right_pane(); await pilot.pause(0.2)
        await pilot.press("right", "right"); await pilot.pause(0.2)
        t.check("tabs: → on last sub-tab (Config) stays", rp.active == "tab-config", rp.active)
        await pilot.press("left", "left", "left", "left"); await pilot.pause(0.3)
        t.check("tabs: ← on first sub-tab exits to the sandbox list", app.focused is sb, name_of(app.focused))

        # ---- every popup: esc returns to the same widget + tab ----
        async def esc_probe(label, focus_fn, keys, tab):
            await focus_fn(); await pilot.pause(0.2)
            before = app.focused
            await pilot.press(*keys); await pilot.pause(0.5)
            opened, ok_open = type(app.screen).__name__, is_modal(app)
            await pilot.press("escape"); await pilot.pause(0.4)
            ok = ok_open and not is_modal(app) and app.focused is before and top.active == tab
            t.check(f"esc: {label} -> same focus + tab", ok,
                    f"{opened}: {name_of(before)} -> {name_of(app.focused)} tab={top.active}")
            while is_modal(app):
                await pilot.press("escape"); await pilot.pause(0.2)

        async def f_sb():
            await goto_tab(app, pilot, "tab-sandboxes"); app._focus_table()

        async def f_rules():
            await focus_rules(app, pilot)

        async def f_glob():
            await focus_table(app, pilot, "tab-global", "#gr-table")

        async def f_build():
            b = await focus_table(app, pilot, "tab-build", "#bi-table")
            b.move_cursor(row=0)   # sandbox-base: has children -> confirm popup

        for label, fn, keys, tab in [
            ("info (i)", f_sb, ["i"], "tab-sandboxes"),
            ("create sandbox (c)", f_sb, ["c"], "tab-sandboxes"),
            ("delete confirm (d)", f_sb, ["d"], "tab-sandboxes"),
            ("search (/)", f_sb, ["slash"], "tab-sandboxes"),
            ("help (?)", f_sb, ["question_mark"], "tab-sandboxes"),
            ("gateway (g) from sandboxes", f_sb, ["g"], "tab-sandboxes"),
            ("edit sandbox (e)", f_sb, ["e"], "tab-sandboxes"),
            ("rule create (c)", f_rules, ["c"], "tab-sandboxes"),
            ("rule sort (s)", f_rules, ["s"], "tab-sandboxes"),
            ("rule search (/)", f_rules, ["slash"], "tab-sandboxes"),
            ("global create (c)", f_glob, ["c"], "tab-global"),
            ("global edit (e)", f_glob, ["e"], "tab-global"),
            ("global sort (s)", f_glob, ["s"], "tab-global"),
            ("gateway (g) from global", f_glob, ["g"], "tab-global"),
            ("build confirm (b)", f_build, ["b"], "tab-build"),
            ("prune confirm (p)", f_build, ["p"], "tab-build"),
        ]:
            await esc_probe(label, fn, keys, tab)
        t.check("no state-changing call was made by any popup", not [c for c in calls
                if c[0] in ("stop", "remove", "admin", "register", "build", "rebuild_all")
                or c[0].startswith(("add_", "edit_", "delete_"))], calls)

        # ---- forms: tab / shift+tab move; ↑/↓ never move between fields ----
        await focus_rules(app, pilot)
        await pilot.press("c"); await pilot.pause(0.3)
        ids = [app.focused.id]
        await pilot.press("down"); await pilot.pause(0.1); ids.append(app.focused.id)
        await pilot.press("up"); await pilot.pause(0.1); ids.append(app.focused.id)
        t.check("form: ↑/↓ in a single-line field do nothing", ids == ["rf-domain"] * 3, ids)
        await pilot.press("tab"); await pilot.pause(0.1); ids = [app.focused.id]
        await pilot.press("shift+tab", "shift+tab"); await pilot.pause(0.1); ids.append(app.focused.id)
        t.check("form: tab next, shift+tab previous", ids == ["rf-ports", "rf-kind"], ids)
        app.screen.set_focus(None); await pilot.pause(0.1)
        await pilot.press("tab"); await pilot.pause(0.2)
        t.check("form: tab with nothing focused focuses the first field", getattr(app.focused, "id", None) == "rf-kind",
                name_of(app.focused))
        seen = []
        for _ in range(5):     # Entry, Ports, Protocol, Type, Entry again
            await pilot.press("tab"); await pilot.pause(0.1); seen.append(getattr(app.focused, "id", None))
        t.check("form: tab cycles only through the fields (wraps to the first)",
                seen[-1] == seen[0] and None not in seen, seen)
        await pilot.press("escape"); await pilot.pause(0.3)
        t.check("keybar intact after closing a popup", keybar(app).startswith("c: create • e: edit"), keybar(app))

        # ---- gateway popup actions (incl. the crashed-sandbox clean-up) ----
        await goto_tab(app, pilot, "tab-sandboxes"); app._focus_table(); await pilot.pause(0.2)
        from tui.screens.overlays import GatewayPopup
        gw_static = app.query_one("#gw")

        async def open_gateway(status):
            # The popup reads the status from the top bar: set it, then press g.
            app._apply_gateway(status); await pilot.pause(0.1)
            await pilot.press("g"); await pilot.pause(0.3)

        await open_gateway("running")
        t.check("g opens the gateway popup", isinstance(app.screen, GatewayPopup))
        acts = str(app.screen.query_one("ActionPanel").render())
        t.check("running: s toggles to stop (standard style)",
                acts == "s: stop • r: restart • c: clean up crashed • l: log", acts)
        box = app.screen.query_one(".popup-box")
        t.check("gateway popup has the standard width", box.outer_size.width == 80, box.outer_size)
        await pilot.press("s"); await pilot.pause(0.3)
        t.check("gateway stop asks for confirmation", type(app.screen).__name__ == "ConfirmScreen")
        await pilot.press("y"); await pilot.pause(0.6)
        t.check("confirmed -> gateway stop runs (stubbed)", ("admin", "gateway stop") in calls, calls[-3:])
        t.check("focus back on the sandbox list", app.focused is sb, name_of(app.focused))
        await open_gateway("stopped")
        acts = str(app.screen.query_one("ActionPanel").render())
        t.check("stopped: s toggles to start", acts.startswith("s: start • r: restart"), acts)
        await pilot.press("s"); await pilot.pause(0.6)
        t.check("gateway start runs without confirm", ("admin", "gateway start") in calls, calls[-2:])
        await pilot.press("g"); await pilot.pause(0.3)
        await pilot.press("c"); await pilot.pause(0.3)
        t.check("gateway c = clean up crashed sandboxes (confirm)", type(app.screen).__name__ == "ConfirmScreen")
        acts = str(app.screen.query_one("ActionPanel").render())
        t.check("confirm actions standard", acts == "y: yes • n: no", acts)
        await pilot.press("y"); await pilot.pause(0.6)
        t.check("confirmed -> gc_instances runs (stubbed)", ("admin", "clean up crashed sandboxes") in calls)

        # ---- inline banner instead of a toast for disallowed actions ----
        tb = await focus_rules(app, pilot)
        b_row = next(i for i, d in enumerate(tb._row_map) if d.rule.source == "baseline")
        tb.move_cursor(row=b_row); await pilot.pause(0.1)
        rule = tb._row_map[b_row].rule
        await pilot.press("e"); await pilot.pause(0.3)
        banner = app.query_one("#msg-bar")
        t.check("editing a baseline rule shows the inline banner", banner.active
                and "Network Rules (Global)" in str(banner.render()) and "o: open it there" in str(banner.render()),
                str(banner.render()))
        await pilot.press("escape"); await pilot.pause(0.2)
        t.check("esc dismisses the banner (focus stays)", not banner.active and app.focused is tb)
        await pilot.press("e"); await pilot.pause(0.2)
        await pilot.press("down"); await pilot.pause(0.2)
        t.check("moving the cursor dismisses the banner", not banner.active)
        tb.move_cursor(row=b_row); await pilot.pause(0.1)
        await pilot.press("d"); await pilot.pause(0.2)
        t.check("deleting a baseline rule: banner, nothing deleted", banner.active
                and not [c for c in calls if c[0] == "delete_project"])
        await pilot.press("o"); await pilot.pause(0.6)
        g = app.query_one("#gr-table", DataTable)
        gs = app.query_one("GlobalRulesScreen")
        cur = gs._rules[g.cursor_row] if g.cursor_row is not None else None
        t.check("o: opens Network Rules (Global) with that rule selected", top.active == "tab-global"
                and app.focused is g and cur is not None and cur.raw == rule.raw, (top.active, cur and cur.raw))
        t.check("...and the banner is gone", not banner.active)
