"""Sandbox list actions, create-sandbox form, responsiveness."""
from __future__ import annotations

import os
import tempfile
import time

from textual.widgets import DataTable, Input, Static

from harness import (Checker, focus_rules, is_modal, name_of, no_side_effects,
                     running_app, timed)


async def run(t: Checker) -> None:
    calls = no_side_effects()
    t0 = time.perf_counter()
    from tui.app import AgentSandboxApp
    from tui.screens import create_sandbox as cs
    from tui.screens.create_sandbox import CreateSandboxScreen, HarnessSelect, PlainCheckbox
    from textual.widgets._select import SelectOverlay

    # ---- first paint is instant (profile cache, status pending) ----
    app = AgentSandboxApp()
    async with app.run_test(size=(150, 40)) as pilot:
        await pilot.pause(0)
        first = (time.perf_counter() - t0) * 1000
        sb = app.query_one("#sandbox-table", DataTable)
        icon = str(sb.get_row_at(0)[0]) if sb.row_count else ""
        t.check("first paint < 400 ms, before podman answers", first < 400, f"{first:.0f} ms")
        t.check("first paint shows pending status (·)", "·" in icon, icon)
        await pilot.pause(1.2)
        t.check("status loaded afterwards", "·" not in str(sb.get_row_at(0)[0]), str(sb.get_row_at(0)[0]))

        app._focus_table(); await pilot.pause(0.2)
        # ---- s = shell (exec), copies a podman exec command ----
        from tui.controllers import sandbox as sbc
        row = app.query_one("MainLayout").selected()
        real_exec = sbc.exec_argv
        sbc.exec_argv = lambda prof: ["podman", "exec", "-it", "ctr-x", "sh"]
        await pilot.press("s"); await pilot.pause(0.5)
        sbc.exec_argv = real_exec
        t.check("s = shell: copies the podman exec command",
                ("copy", "podman exec -it ctr-x sh") in calls, calls[-2:])
        n = len(calls)
        await pilot.press("e"); await pilot.pause(0.4)
        t.check("e no longer execs on the sandbox list", len(calls) == n and not is_modal(app), calls[n:])

        # ---- enter = start (copies start command) ----
        if row and row.status != sbc.RUNNING:
            await pilot.press("enter"); await pilot.pause(0.5)
            t.check("enter = start: copies the start command",
                    any(c[0] == "copy" and "--harness" in c[1] for c in calls[n:]), calls[n:])

        # ---- stop runs in the background (UI stays responsive) ----
        real_stop = sbc.stop
        sbc.stop = lambda prof: (time.sleep(1.5), (True, "stopped (slow stub)"))[1]
        el = timed()
        await pilot.press("x"); await pilot.press("right"); await pilot.pause(0.05)
        t.check("stop doesn't block the UI", el() < 700, f"{el():.0f} ms for x + →")
        await pilot.pause(1.8)
        sbc.stop = real_stop
        app._focus_table(); await pilot.pause(0.2)

        # ---- d = delete (confirm, y -> remove) ----
        await pilot.press("d"); await pilot.pause(0.3)
        t.check("d opens the delete confirm", type(app.screen).__name__ == "ConfirmScreen")
        await pilot.press("y"); await pilot.pause(0.6)
        t.check("confirmed -> remove called (stubbed)", any(c[0] == "remove" for c in calls), calls[-2:])
        # ---- c = clean stale instances (confirm) ----
        app._focus_table(); await pilot.pause(0.2)
        await pilot.press("c"); await pilot.pause(0.3)
        t.check("c opens the clean confirm", type(app.screen).__name__ == "ConfirmScreen")
        await pilot.press("y"); await pilot.pause(0.6)
        t.check("confirmed -> gc_instances run (stubbed)",
                ("admin", "clean stale agent instances") in calls, calls[-2:])

        # ---- r refreshes BOTH status and gateway (separate worker groups) ----
        applied = []
        oa, og = app._apply_rows, app._apply_gateway
        app._apply_rows = lambda r: (applied.append("rows"), oa(r))
        app._apply_gateway = lambda g: (applied.append("gw"), og(g))
        app._focus_table(); await pilot.pause(0.1)
        await pilot.press("r"); await pilot.pause(1.2)
        t.check("r refreshes status AND gateway", "rows" in applied and "gw" in applied, applied)
        app._apply_rows, app._apply_gateway = oa, og

        # ---- / on the sandbox list filters loaded rows (no podman) ----
        from tui import podman
        hits = []
        real_containers = podman.containers
        podman.containers = lambda: (hits.append(1), real_containers())[1]
        app._search_in_right = False
        app._handle_search("zzz-no-match"); await pilot.pause(0.1)
        fb = app.query_one("#sb-filter")
        t.check("/ filter: in memory, no podman call", not hits)
        t.check("/ filter: shows 'no matches' + filter bar", "no matches" in str(sb.get_row_at(0)[1])
                and fb.display and "zzz-no-match" in str(fb.render()), str(fb.render()))
        app._focus_table(); await pilot.pause(0.1)
        await pilot.press("escape"); await pilot.pause(0.3)
        t.check("esc clears the filter, focus stays", not fb.display and app.focused is sb)
        podman.containers = real_containers

        # ---- create sandbox form ----
        app._focus_table(); await pilot.pause(0.2)
        await pilot.press("a"); await pilot.pause(0.4)
        scr = app.screen
        t.check("a opens create sandbox", isinstance(scr, CreateSandboxScreen))
        inp = scr.query_one("#cs-folder", Input)
        base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # repo root
        partial = os.path.join(base, "tui-py")
        await pilot.press(*partial); await pilot.pause(0.4)
        t.check("folder: inline completion offered", inp._suggestion == os.path.join(base, "tui-python") + "/",
                inp._suggestion)
        await pilot.press("tab"); await pilot.pause(0.2)
        t.check("folder: tab accepts it (focus stays)", inp.value.endswith("tui-python/") and app.focused is inp,
                inp.value)
        inp.value = base + "/tui"; await pilot.pause(0.3)
        st = scr.query_one("#cs-status", Static)
        t.check("folder: matching folders on the status line",
                all(n in str(st.render()) for n in ("tui-python/", "tui-go/", "tui-design/")),
                str(st.render())[:80])
        sel = scr.query_one("#cs-harness", HarnessSelect)
        await pilot.press("down"); await pilot.pause(0.2)
        t.check("↓ -> harness", app.focused is sel, name_of(app.focused))
        await pilot.press("right"); await pilot.pause(0.3)
        t.check("→ opens the harness list", sel.expanded and isinstance(app.focused, SelectOverlay))
        await pilot.press("left"); await pilot.pause(0.3)
        t.check("← chooses + closes, stays in the form", not sel.expanded and app.focused is sel
                and app.screen is scr)
        cb = scr.query_one("#cs-egress", PlainCheckbox)
        await pilot.press("down"); await pilot.pause(0.2)
        t.check("↓ -> egress checkbox, rendered [x]", app.focused is cb and str(cb.render()).startswith("[x]"),
                str(cb.render())[:6])
        await pilot.press("space"); await pilot.pause(0.2)
        t.check("space toggles to [ ]", cb.value is False and str(cb.render()).startswith("[ ]"))
        await pilot.press("space"); await pilot.pause(0.1)
        await pilot.press("up", "up"); await pilot.pause(0.2)
        t.check("↑↑ -> back to the folder", app.focused is inp)
        # error inline on the status line
        inp.value = "/nonexistent-dir-xyz"; await pilot.pause(0.2)
        await pilot.press("enter"); await pilot.pause(0.3)
        t.check("invalid folder: inline error, form stays open", st.has_class("error")
                and "not a directory" in str(st.render()) and app.screen is scr, str(st.render())[:60])
        d = tempfile.mkdtemp(prefix="sbx-ui-test-", dir="/tmp")
        try:
            inp.value = d; await pilot.pause(0.2)
            t.check("typing clears the error", not st.has_class("error"))
            await pilot.press("enter"); await pilot.pause(0.6)
            reg = [c for c in calls if c[0] == "register"]
            t.check("create: profile registered (stubbed)", reg and reg[-1][1] == d, reg[-1:])
            cp = [c for c in calls if c[0] == "copy"]
            t.check("create: start command copied, TUI keeps running",
                    cp and cp[-1][1].startswith(f"cd {d} && ") and "--harness" in cp[-1][1]
                    and app.is_running and not is_modal(app), cp[-1:])
            t.check("create: focus back on the sandbox list", app.focused is sb, name_of(app.focused))
        finally:
            os.rmdir(d)
