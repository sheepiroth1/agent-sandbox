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
    from tui.screens.create_sandbox import CreateSandboxScreen
    from tui.widgets.form import FieldError, PlainCheckbox, SpaceSelect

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
        # The start above reloads the rows: fake "running" on the current one.
        await pilot.pause(0.5)
        row = ml.selected()
        row.status = sbc.RUNNING
        el = timed()
        await pilot.press("space"); await pilot.press("right"); await pilot.pause(0.05)
        t.check("space on a running sandbox stops it — without blocking the UI", el() < 700,
                f"{el():.0f} ms for space + →")
        await pilot.pause(1.8)
        t.check("...stop was called", ("stop", row.profile.project_name) in calls,
                (calls[-4:], str(app.query_one("#msg-bar").render())[:200], app.query_one("#msg-bar").active))
        sbc.stop = real_stop
        app._focus_table(); await pilot.pause(0.3)
        row = ml.selected()

        # ---- s = shell; not running -> inline banner with "space: start it" ----
        real_exec = sbc.exec_argv
        sbc.exec_argv = lambda prof: ["podman", "exec", "-it", "ctr-x", "sh"]
        await pilot.press("s"); await pilot.pause(0.5)
        t.check("s = shell: copies the podman exec command", ("copy", "podman exec -it ctr-x sh") in calls)
        sbc.exec_argv = lambda prof: None
        await pilot.press("s"); await pilot.pause(0.5)
        banner = app.query_one("#msg-bar")
        t.check("s on a stopped sandbox: inline banner (not a toast)", banner.active
                and "isn't running" in str(banner.render()) and "space: start it" in str(banner.render()),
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
        dd = inp.dropdown
        sel = scr.query_one("#cs-harness", SpaceSelect)
        home = str(Path.home())
        t.check("folder placeholder is the home dir", inp.placeholder == home, inp.placeholder)
        await pilot.press("tab"); await pilot.pause(0.3)
        t.check("tab on the empty folder fills the home dir (focus stays)",
                inp.value == home + "/" and app.focused is inp, inp.value)
        repo = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

        async def put(v):
            inp.value = v; await pilot.pause(0.1)
            await pilot.press("end"); await pilot.pause(0.4)

        await put(repo + "/tui")
        opts = [str(dd.get_option_at_index(i).prompt) for i in range(dd.option_count)]
        t.check("folder dropdown lists the matches", dd.is_open
                and {"tui-python/", "tui-go/", "tui-design/"} <= set(opts), opts)
        t.check("ghost text = the common prefix", inp.ghost() == repo + "/tui-", inp.ghost())
        await pilot.press("tab"); await pilot.pause(0.3)
        t.check("tab 1: accepts the ghost text, closes the list, stays in the field",
                inp.value == repo + "/tui-" and not dd.is_open and app.focused is inp, inp.value)
        await pilot.press("p"); await pilot.pause(0.4)
        t.check("typing re-opens the list", dd.is_open, opts)
        await pilot.press("tab"); await pilot.pause(0.3)
        t.check("tab: completes the only match", inp.value == repo + "/tui-python/", inp.value)
        await pilot.press("backspace"); await pilot.pause(0.4)
        t.check("backspace: ghost text hidden + list closed (suppress_ghost)",
                inp.suppress_ghost and inp.ghost() is None and not dd.is_open, (inp.ghost(), dd.is_open))
        await pilot.press("tab"); await pilot.pause(0.3)
        t.check("tab right after erasing moves on (doesn't refill)",
                app.focused is sel and inp.value == repo + "/tui-python", (name_of(app.focused), inp.value))
        await pilot.press("shift+tab"); await pilot.pause(0.4)
        t.check("shift+tab back: whole value selected, list closed, nothing to accept",
                app.focused is inp and not dd.is_open and inp.ghost() is None)
        await pilot.press("end"); await pilot.pause(0.4)
        t.check("end: selection gone -> ghost + list are back", dd.is_open
                and inp.ghost() == repo + "/tui-python/" and not inp.suppress_ghost, inp.ghost())
        await pilot.press("shift+tab"); await pilot.pause(0.2)
        t.check("shift+tab never accepts", inp.value == repo + "/tui-python" and app.focused is not inp)
        inp.focus(); await pilot.pause(0.1)
        await put(repo + "/tui")
        await pilot.press("down"); await pilot.pause(0.2)
        t.check("↓ from the input enters the dropdown", app.focused is dd)
        target = opts.index("tui-python/")
        for _ in range(target):
            await pilot.press("down"); await pilot.pause(0.05)
        await pilot.press("space"); await pilot.pause(0.3)
        t.check("space picks the folder, closes the list, back in the input",
                inp.value == repo + "/tui-python/" and not dd.is_open and app.focused is inp,
                inp.value)
        await pilot.press(*"tu"); await pilot.pause(0.4)
        t.check("can keep typing after picking (list reopens for the new text)",
                inp.value.endswith("tui-python/tu") and dd.is_open, inp.value)
        await put(repo + "/tui-")
        await pilot.press("down"); await pilot.pause(0.2)
        picked = str(dd.get_option_at_index(dd.highlighted).prompt)
        await pilot.press("tab"); await pilot.pause(0.3)
        t.check("tab in the dropdown picks like space", inp.value == repo + "/" + picked
                and not dd.is_open and app.focused is inp, (picked, inp.value))
        await put(repo + "/tui")
        await pilot.press("escape"); await pilot.pause(0.2)
        t.check("esc closes only the dropdown", not dd.is_open and app.screen is scr)
        inp.value = repo; await pilot.pause(0.2)
        dd.close()
        sel.focus(); await pilot.pause(0.2)
        await pilot.press("right"); await pilot.pause(0.2)
        t.check("→ no longer opens the harness list", not sel.expanded)
        await pilot.press("down"); await pilot.pause(0.2)
        t.check("↓ on a closed combo box shows its list", sel.expanded and isinstance(app.focused, SelectOverlay))
        await pilot.press("escape"); await pilot.pause(0.2)
        t.check("esc closes only the list", not sel.expanded and app.screen is scr)
        sel.focus(); await pilot.pause(0.1)
        await pilot.press("up"); await pilot.pause(0.2)
        t.check("↑ on a closed combo box: nothing (no row move)", app.focused is sel and not sel.expanded)
        await pilot.press("space"); await pilot.pause(0.3)
        t.check("space opens the harness list", sel.expanded and isinstance(app.focused, SelectOverlay))
        await pilot.press("space"); await pilot.pause(0.3)
        t.check("space picks + closes", not sel.expanded and app.focused is sel and app.screen is scr)
        await pilot.press("space"); await pilot.pause(0.3)
        await pilot.press("tab"); await pilot.pause(0.3)
        t.check("tab in the open harness list picks + closes, focus stays",
                not sel.expanded and app.focused is sel and app.screen is scr, name_of(app.focused))
        eg = scr.query_one("#cs-egress", PlainCheckbox)
        await pilot.press("tab"); await pilot.pause(0.2)
        t.check("tab -> 'Route via Egress Gateway' [x]", app.focused is eg and str(eg.render()).startswith("[x]"),
                str(eg.render()))
        labels = [str(lbl.render()) for lbl in scr.query(".label")]
        t.check("labels", labels == ["Project folder", "Harness", "Route via Egress Gateway", "Enable IPv6"],
                labels)
        await pilot.press("space"); await pilot.pause(0.2)
        t.check("space toggles to [ ]", eg.value is False)
        await pilot.press("space"); await pilot.pause(0.1)
        actions = str(scr.query_one("ActionPanel").render())
        t.check("action panel in the keybar style",
                actions == "enter: create • space: toggle/select • tab: next • shift+tab: prev", actions)

        # errors: anchored above the field (the standard), nothing moves
        rows_before = [(r.region.y, r.region.height) for r in scr.query(".row")]
        box_before = scr.query_one(".popup-box").region
        fe = scr.query_one(FieldError)
        inp.value = "/nonexistent-dir-xyz"; await pilot.pause(0.2)
        dd.close()
        inp.focus(); await pilot.press("enter"); await pilot.pause(0.4)
        t.check("invalid folder: error box above the folder field (no glyph), form stays open",
                fe.display and "not a directory" in str(fe.render()) and "✗" not in str(fe.render())
                and app.screen is scr and fe.region.y + fe.region.height == inp.region.y
                and fe.region.x == inp.region.x, (str(fe.render()), fe.region, inp.region))
        t.check("...the folder label turns red", inp.parent.has_class("-error"))
        t.check("...nothing in the form moved", [(r.region.y, r.region.height) for r in scr.query(".row")]
                == rows_before and scr.query_one(".popup-box").region == box_before)
        await pilot.press("tab"); await pilot.pause(0.2)
        t.check("moving to another row hides the box (label stays red)",
                not fe.display and inp.parent.has_class("-error"))
        inp.focus(); await pilot.pause(0.1)
        await pilot.press("x"); await pilot.pause(0.2)
        t.check("editing the field clears the error", not fe.display and not inp.parent.has_class("-error"))

        # enter with a list open does nothing (no submit, no pick) + a hint
        inp.focus(); await pilot.pause(0.1)
        await put(repo + "/tui-")
        n_reg = len([c for c in calls if c[0] == "register"])
        await pilot.press("enter"); await pilot.pause(0.4)
        t.check("enter in the folder field with its list open: nothing happens, hint shown",
                inp.value == repo + "/tui-" and dd.is_open and app.screen is scr and fe.display
                and "tab/space: select • esc: close list" in str(fe.render())
                and len([c for c in calls if c[0] == "register"]) == n_reg,
                (inp.value, dd.is_open, str(fe.render())[:80]))
        await pilot.press("down"); await pilot.pause(0.2)
        t.check("...the next key removes the hint", not fe.display and app.focused is dd)
        await pilot.press("enter"); await pilot.pause(0.4)
        t.check("enter inside the folder list: nothing picked, not submitted, list stays",
                inp.value == repo + "/tui-" and dd.is_open and app.focused is dd and app.screen is scr
                and len([c for c in calls if c[0] == "register"]) == n_reg, inp.value)
        # lists stop at their ends
        last = dd.option_count - 1
        for _ in range(dd.option_count + 2):
            await pilot.press("down"); await pilot.pause(0.03)
        t.check("folder list: ↓ stops at the last option (no wrap)", dd.highlighted == last
                or dd.get_option_at_index(dd.highlighted + 1).disabled, dd.highlighted)
        await pilot.press("escape"); await pilot.pause(0.2)
        sel.focus(); await pilot.pause(0.1)
        before = sel.value
        await pilot.press("space"); await pilot.pause(0.3)
        ov = app.focused
        first_hl = ov.highlighted
        for _ in range(ov.option_count + 2):
            await pilot.press("up"); await pilot.pause(0.03)
        t.check("harness list: ↑ stops at the first option (no wrap)", ov.highlighted == 0,
                (first_hl, ov.highlighted))
        for _ in range(ov.option_count + 2):
            await pilot.press("down"); await pilot.pause(0.03)
        t.check("harness list: ↓ stops at the last option", ov.highlighted == ov.option_count - 1,
                ov.highlighted)
        await pilot.press("enter"); await pilot.pause(0.4)
        t.check("enter in the open harness list: nothing (no pick, no submit, list stays)",
                sel.value == before and sel.expanded and app.screen is scr
                and len([c for c in calls if c[0] == "register"]) == n_reg, (before, sel.value))
        await pilot.press("escape"); await pilot.pause(0.3)
        t.check("esc closes the harness list (value unchanged)", not sel.expanded and sel.value == before)

        d = tempfile.mkdtemp(prefix="sbx-ui-test-", dir="/tmp")
        try:
            inp.value = d; await pilot.pause(0.2)
            dd.close()
            n_copy = len([c for c in calls if c[0] == "copy"])
            inp.focus(); await pilot.press("enter"); await pilot.pause(0.6)
            reg = [c for c in calls if c[0] == "register"]
            t.check("create: profile registered (stubbed)", reg and reg[-1][1] == d, reg[-1:])
            t.check("create: nothing copied to the clipboard",
                    len([c for c in calls if c[0] == "copy"]) == n_copy and not is_modal(app))
            t.check("create: focus back on the sandbox list", app.focused is sb, name_of(app.focused))
        finally:
            os.rmdir(d)

        # ---- e = edit sandbox settings ----
        app._focus_table(); await pilot.pause(0.2)
        row = ml.selected()
        await pilot.press("e"); await pilot.pause(0.4)
        scr = app.screen
        t.check("e opens edit sandbox", isinstance(scr, CreateSandboxScreen) and
                "edit sandbox" in str(scr.query_one(".popup-box").border_title))
        t.check("edit: folder shown, not editable", not scr.query("#cs-folder") and
                row.profile.project_path in str(scr.query(".value").first().render()))
        eg = scr.query_one("#cs-egress", PlainCheckbox)
        v6 = scr.query_one("#cs-ipv6", PlainCheckbox)
        t.check("edit: current settings shown", eg.value == (not row.profile.flags.get("bypass_egress", False))
                and v6.value == bool(row.profile.flags.get("ipv6", False)))
        v6.focus(); await pilot.press("space"); await pilot.pause(0.1)
        want6 = v6.value
        await pilot.press("enter"); await pilot.pause(0.5)
        reg = [c for c in calls if c[0] == "register"]
        t.check("edit: saved (stubbed) with the new flags",
                reg and reg[-1][1] == row.profile.project_path and reg[-1][3]["ipv6"] == want6
                and not is_modal(app), reg[-1:])
