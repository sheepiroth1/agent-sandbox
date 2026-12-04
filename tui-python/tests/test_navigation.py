"""Navigation, focus, key scoping, keybar, popups."""
from __future__ import annotations

from textual.widgets import DataTable, Input, Static, TabbedContent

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
                "a:add  d:delete  enter:start  x:stop  s:shell  i:info  c:clean  r:refresh", keybar(app))
        common = str(app.query_one("#kb-common", Static).render())
        t.check("keybar: global commands on line 2 (no ::cmd)",
                common == "ctrl-c:exit  /:search  g:gateway  esc:back", common)
        await focus_rules(app, pilot)
        t.check("keybar: rules", keybar(app) ==
                "a:add  e:edit  d:delete  space:expand  A:expand all  s:sort", keybar(app))
        app._focus_right_pane(); await pilot.pause(0.2)
        t.check("keybar: right tab bar has no hint", keybar(app) == "", repr(keybar(app)))
        app._focus_top_tabs(); await pilot.pause(0.2)
        t.check("keybar: top tab bar has no hint", keybar(app) == "", repr(keybar(app)))
        await focus_table(app, pilot, "tab-global", "#gr-table")
        t.check("keybar: global", keybar(app) == "a:add  e:edit  d:delete  s:sort", keybar(app))
        await focus_table(app, pilot, "tab-build", "#bi-table")
        t.check("keybar: build", keybar(app) ==
                "b:build  r:rebuild  R:rebuild-all  p:prune  l:log  t:tree/flat", keybar(app))
        # returning from Network Log via ← restores the sandbox keybar
        await goto_tab(app, pilot, "tab-sandboxes")
        rp.active = "tab-netlog"; app._focus_right_pane(); await pilot.pause(0.2)
        await pilot.press("left"); await pilot.pause(0.3)
        t.check("keybar: shown after ← from Network Log", "x:stop" in keybar(app), keybar(app))

        # ---- per-tab key scoping ----
        await focus_table(app, pilot, "tab-global", "#gr-table")
        n = len(calls)
        await pilot.press("x", "c", "p"); await pilot.pause(0.3)
        t.check("scoping: sandbox/build keys don't fire on Global", len(calls) == n and not is_modal(app),
                calls[n:])
        await focus_rules(app, pilot)
        await pilot.press("n"); await pilot.pause(0.3)
        t.check("scoping: n does nothing in the rules pane", not is_modal(app), type(app.screen).__name__)
        await pilot.press("colon"); await pilot.pause(0.3)
        t.check("':' command line is gone", not is_modal(app), type(app.screen).__name__)

        # ---- selection kept when leaving / re-entering ----
        g = await focus_table(app, pilot, "tab-global", "#gr-table")
        g.move_cursor(row=5); await pilot.pause(0.1)
        await pilot.press("escape"); await pilot.pause(0.2)          # -> top tab bar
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
        rp.active = "tab-mounts"; app._focus_right_pane(); await pilot.pause(0.2)
        await pilot.press("right", "right"); await pilot.pause(0.2)
        t.check("tabs: → on last sub-tab stays", rp.active == "tab-mounts", rp.active)
        await pilot.press("left", "left", "left"); await pilot.pause(0.3)
        t.check("tabs: ← on first sub-tab exits to the sandbox list", app.focused is sb, name_of(app.focused))

        # ---- every popup: esc returns to the same widget + tab ----
        async def esc_probe(label, focus_fn, keys, tab):
            await focus_fn(); await pilot.pause(0.2)
            before = app.focused
            await pilot.press(*keys); await pilot.pause(0.5)
            opened = type(app.screen).__name__
            ok_open = is_modal(app)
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
            await focus_table(app, pilot, "tab-build", "#bi-table")

        for label, fn, keys, tab in [
            ("info (i)", f_sb, ["i"], "tab-sandboxes"),
            ("create (a)", f_sb, ["a"], "tab-sandboxes"),
            ("delete confirm (d)", f_sb, ["d"], "tab-sandboxes"),
            ("clean confirm (c)", f_sb, ["c"], "tab-sandboxes"),
            ("search (/)", f_sb, ["slash"], "tab-sandboxes"),
            ("help (?)", f_sb, ["question_mark"], "tab-sandboxes"),
            ("gateway (g) from sandboxes", f_sb, ["g"], "tab-sandboxes"),
            ("rule add (a)", f_rules, ["a"], "tab-sandboxes"),
            ("rule sort (s)", f_rules, ["s"], "tab-sandboxes"),
            ("rule search (/)", f_rules, ["slash"], "tab-sandboxes"),
            ("global add (a)", f_glob, ["a"], "tab-global"),
            ("global edit (e)", f_glob, ["e"], "tab-global"),
            ("global sort (s)", f_glob, ["s"], "tab-global"),
            ("gateway (g) from global", f_glob, ["g"], "tab-global"),
            ("build confirm (b)", f_build, ["b"], "tab-build"),
            ("prune confirm (p)", f_build, ["p"], "tab-build"),
        ]:
            await esc_probe(label, fn, keys, tab)
        t.check("no state-changing call was made by any popup", not [c for c in calls
                if c[0] in ("stop", "remove", "admin", "register")], calls)

        # ---- forms: ↑/↓ move between fields ----
        await focus_rules(app, pilot)
        await pilot.press("a"); await pilot.pause(0.3)
        ids = [app.focused.id]
        await pilot.press("down"); await pilot.pause(0.1); ids.append(app.focused.id)
        await pilot.press("up", "up"); await pilot.pause(0.1); ids.append(app.focused.id)
        t.check("form: ↓/↑ move between fields", ids == ["rf-entry", "rf-ports", "rf-kind"], ids)
        await pilot.press("escape"); await pilot.pause(0.3)
        await focus_table(app, pilot, "tab-global", "#gr-table")
        await pilot.press("a"); await pilot.pause(0.3)
        ids = [app.focused.id]
        await pilot.press("down", "down"); await pilot.pause(0.1); ids.append(app.focused.id)
        t.check("global form: ↓ moves between fields", ids == ["grf-entry", "grf-category"], ids)
        await pilot.press("escape"); await pilot.pause(0.3)

        # ---- keybar not clobbered by a popup ----
        await focus_rules(app, pilot)
        await pilot.press("a"); await pilot.pause(0.3)
        await pilot.press("escape"); await pilot.pause(0.3)
        t.check("keybar intact after closing a popup", keybar(app).startswith("a:add  e:edit"), keybar(app))

        # ---- gateway popup actions ----
        await goto_tab(app, pilot, "tab-sandboxes"); app._focus_table(); await pilot.pause(0.2)
        await pilot.press("g"); await pilot.pause(0.3)
        t.check("g opens the gateway popup", type(app.screen).__name__ == "GatewayPopup")
        await pilot.press("x"); await pilot.pause(0.3)
        t.check("gateway stop asks for confirmation", type(app.screen).__name__ == "ConfirmScreen")
        await pilot.press("y"); await pilot.pause(0.6)
        t.check("confirmed -> runs the gateway stop command (stubbed)",
                ("admin", "gateway stop") in calls, calls[-3:])
        t.check("focus back on the sandbox list", app.focused is sb, name_of(app.focused))
        await pilot.press("g"); await pilot.pause(0.3)
        await pilot.press("s"); await pilot.pause(0.6)
        t.check("gateway start runs without confirm", ("admin", "gateway start") in calls, calls[-2:])
