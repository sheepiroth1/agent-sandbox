"""Sandbox list actions, create-sandbox form, responsiveness."""
from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

from textual.widgets import DataTable, Input

from harness import Checker, is_modal, name_of, no_side_effects, timed


async def run(t: Checker) -> None:
    calls = no_side_effects()
    t0 = time.perf_counter()
    from textual.widgets._select import SelectOverlay
    from tui.app import AgentSandboxApp
    from tui.controllers import sandbox as sbc
    from tui.screens.create_sandbox import CreateSandboxScreen, FolderDropdown
    from tui.widgets.form import ErrorPanel, PlainCheckbox, SpaceSelect

    app = AgentSandboxApp()
    async with app.run_test(size=(150, 40)) as pilot:
        await pilot.pause(0)
        first = (time.perf_counter() - t0) * 1000
        sb = app.query_one("#sandbox-table", DataTable)
        t.check("first paint < 400 ms, before podman answers", first < 400, f"{first:.0f} ms")
        t.check("first paint shows pending status (·)", sb.row_count and "·" in str(sb.get_row_at(0)[0]))
        await pilot.pause(1.2)
        t.check("status loaded afterwards", "·" not in str(sb.get_row_at(0)[0]))
        t.check("header says NAME", str(sb.columns["project"].label) == "NAME", str(sb.columns["project"].label))

        app._focus_table(); await pilot.pause(0.2)
        ml = app.query_one("MainLayout")
        row = ml.selected()

        # ---- space = start (stopped) / stop (running); enter/x do nothing ----
        n = len(calls)
        await pilot.press("enter", "x"); await pilot.pause(0.4)
        t.check("enter and x no longer start/stop", len(calls) == n, calls[n:])
        row.status = sbc.STOPPED
        await pilot.press("space"); await pilot.pause(0.5)
        t.check("space on a stopped sandbox copies the start command",
                any(c[0] == "copy" and "--harness" in c[1] for c in calls[n:]), calls[n:])
        real_stop = sbc.stop
        sbc.stop = lambda prof: (time.sleep(1.5), calls.append(("stop", prof.project_name)),
                                 (True, ""))[2]
        row.status = sbc.RUNNING
        el = timed()
        await pilot.press("space"); await pilot.press("right"); await pilot.pause(0.05)
        t.check("space on a running sandbox stops it — without blocking the UI", el() < 700,
                f"{el():.0f} ms for space + →")
        await pilot.pause(1.8)
        t.check("...stop was called", ("stop", row.profile.project_name) in calls)
        sbc.stop = real_stop
        app._focus_table(); await pilot.pause(0.3)
        row = ml.selected()

        # ---- s = shell; not running -> inline banner with "space:start it" ----
        real_exec = sbc.exec_argv
        sbc.exec_argv = lambda prof: ["podman", "exec", "-it", "ctr-x", "sh"]
        await pilot.press("s"); await pilot.pause(0.5)
        t.check("s = shell: copies the podman exec command", ("copy", "podman exec -it ctr-x sh") in calls)
        sbc.exec_argv = lambda prof: None
        await pilot.press("s"); await pilot.pause(0.5)
        banner = app.query_one("#sb-banner")
        t.check("s on a stopped sandbox: inline banner (not a toast)", banner.active
                and "isn't running" in str(banner.render()) and "space:start it" in str(banner.render()),
                str(banner.render()))
        sbc.exec_argv = real_exec
        await pilot.press("escape"); await pilot.pause(0.2)
        t.check("esc dismisses the banner", not banner.active and app.focused is sb)

        # ---- d = delete (confirm) ----
        await pilot.press("d"); await pilot.pause(0.3)
        t.check("d opens the delete confirm", type(app.screen).__name__ == "ConfirmScreen")
        await pilot.press("y"); await pilot.pause(0.6)
        t.check("confirmed -> remove called (stubbed)", any(c[0] == "remove" for c in calls))

        # ---- r refreshes BOTH status and gateway ----
        applied = []
        oa, og = app._apply_rows, app._apply_gateway
        app._apply_rows = lambda r: (applied.append("rows"), oa(r))
        app._apply_gateway = lambda g: (applied.append("gw"), og(g))
        app._focus_table(); await pilot.pause(0.1)
        await pilot.press("r"); await pilot.pause(1.2)
        t.check("r refreshes status AND gateway", "rows" in applied and "gw" in applied, applied)
        app._apply_rows, app._apply_gateway = oa, og

        # ---- / filters loaded rows in memory ----
        from tui import podman
        hits = []
        real_containers = podman.containers
        podman.containers = lambda: (hits.append(1), real_containers())[1]
        app._search_in_right = False
        app._handle_search("zzz-no-match"); await pilot.pause(0.1)
        fb = app.query_one("#sb-filter")
        t.check("/ filter: in memory, no podman call", not hits)
        t.check("/ filter: 'no matches' + filter bar", "no matches" in str(sb.get_row_at(0)[1])
                and fb.display and "zzz-no-match" in str(fb.render()))
        app._focus_table(); await pilot.pause(0.1)
        await pilot.press("escape"); await pilot.pause(0.3)
        t.check("esc clears the filter, focus stays", not fb.display and app.focused is sb)
        podman.containers = real_containers

        # ---- create sandbox ----
        app._focus_table(); await pilot.pause(0.2)
        await pilot.press("c"); await pilot.pause(0.4)
        scr = app.screen
        t.check("c opens create sandbox", isinstance(scr, CreateSandboxScreen))
        inp = scr.query_one("#cs-folder", Input)
        home = str(Path.home())
        t.check("folder placeholder is the home dir", inp.placeholder == home, inp.placeholder)
        await pilot.press("tab"); await pilot.pause(0.3)
        t.check("tab on the empty folder fills the home dir", inp.value == home + "/", inp.value)
        repo = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        inp.value = repo + "/tui"; await pilot.pause(0.4)
        dd = scr.query_one(FolderDropdown)
        opts = [str(dd.get_option_at_index(i).prompt) for i in range(dd.option_count)]
        t.check("folder dropdown lists the matches", dd.has_class("-open")
                and {"tui-python/", "tui-go/", "tui-design/"} <= set(opts), opts)
        await pilot.press("down"); await pilot.pause(0.2)
        t.check("↓ from the input enters the dropdown", app.focused is dd)
        target = opts.index("tui-python/")
        for _ in range(target):
            await pilot.press("down"); await pilot.pause(0.05)
        await pilot.press("space"); await pilot.pause(0.3)
        t.check("space picks the folder, closes the list, back in the input",
                inp.value == repo + "/tui-python/" and not dd.has_class("-open") and app.focused is inp,
                inp.value)
        await pilot.press(*"tu"); await pilot.pause(0.3)
        t.check("can keep typing after picking (list reopens for the new text)",
                inp.value.endswith("tui-python/tu") and dd.has_class("-open"), inp.value)
        await pilot.press("escape"); await pilot.pause(0.2)
        t.check("esc closes only the dropdown", not dd.has_class("-open") and app.screen is scr)
        inp.value = repo; await pilot.pause(0.2)
        dd.remove_class("-open")
        sel = scr.query_one("#cs-harness", SpaceSelect)
        await pilot.press("down"); await pilot.pause(0.2)
        t.check("↓ -> harness", app.focused is sel, name_of(app.focused))
        await pilot.press("right"); await pilot.pause(0.2)
        t.check("→ no longer opens the harness list", not sel.expanded)
        await pilot.press("space"); await pilot.pause(0.3)
        t.check("space opens the harness list", sel.expanded and isinstance(app.focused, SelectOverlay))
        await pilot.press("space"); await pilot.pause(0.3)
        t.check("space picks + closes", not sel.expanded and app.focused is sel and app.screen is scr)
        eg = scr.query_one("#cs-egress", PlainCheckbox)
        await pilot.press("down"); await pilot.pause(0.2)
        t.check("↓ -> 'Route via Egress Gateway' [x]", app.focused is eg and str(eg.render()).startswith("[x]"),
                str(eg.render()))
        labels = [str(lbl.render()) for lbl in scr.query(".label")]
        t.check("labels", labels == ["Project folder", "Harness", "Route via Egress Gateway", "Enable IPv6"],
                labels)
        await pilot.press("space"); await pilot.pause(0.2)
        t.check("space toggles to [ ]", eg.value is False)
        await pilot.press("space"); await pilot.pause(0.1)
        actions = str(scr.query_one("ActionPanel").render())
        t.check("action panel in the keybar style", actions == "enter:create  space:toggle/select", actions)
        err = scr.query_one(ErrorPanel)
        inp.value = "/nonexistent-dir-xyz"; await pilot.pause(0.2)
        inp.focus(); await pilot.press("enter"); await pilot.pause(0.3)
        t.check("invalid folder: shown in the error panel (no ✗ glyph), form stays open",
                err.display and "not a directory" in str(err.render()) and "✗" not in str(err.render())
                and app.screen is scr, str(err.render()))
        d = tempfile.mkdtemp(prefix="sbx-ui-test-", dir="/tmp")
        try:
            inp.value = d; await pilot.pause(0.2)
            t.check("typing clears the error", not err.display)
            dd.remove_class("-open")
            inp.focus(); await pilot.press("enter"); await pilot.pause(0.6)
            reg = [c for c in calls if c[0] == "register"]
            t.check("create: profile registered (stubbed)", reg and reg[-1][1] == d, reg[-1:])
            cp = [c for c in calls if c[0] == "copy"]
            t.check("create: start command copied, TUI keeps running",
                    cp and cp[-1][1].startswith(f"cd {d} && ") and app.is_running and not is_modal(app), cp[-1:])
            t.check("create: focus back on the sandbox list", app.focused is sb, name_of(app.focused))
        finally:
            os.rmdir(d)
