"""Network Rules (Global) and Build & Images tabs."""
from __future__ import annotations

from harness import Checker, focus_table, goto_tab, is_modal, no_side_effects, running_app, timed


def _sorted(seq):
    return all(a <= b for a, b in zip(seq, seq[1:]))


async def run(t: Checker) -> None:
    calls = no_side_effects()
    async with running_app() as (app, pilot):
        # ================= Global =================
        g = await focus_table(app, pilot, "tab-global", "#gr-table")
        gs = app.query_one("GlobalRulesScreen")
        t.check("global: domains first, then IPs", _sorted([r.kind != "domain" for r in gs._rules]))
        t.check("global: domains sorted by ENTRY", _sorted([r.host.lower() for r in gs._rules if r.kind == "domain"]))
        await pilot.press("s"); await pilot.pause(0.3)
        await pilot.press("down", "shift+up"); await pilot.pause(0.2)   # PORTS to the top
        await pilot.press("escape"); await pilot.pause(0.3)
        t.check("global sort popup: PORTS primary", gs._sort.columns[0] == "PORTS", gs._sort.columns)
        t.check("global sort: focus back on the table", app.focused is g)
        t.check("global: domains sorted by PORTS", _sorted([r.ports or "" for r in gs._rules if r.kind == "domain"]))
        gs._sort.reset(); gs.refresh_table(); await pilot.pause(0.2)

        n_all = g.row_count
        await pilot.press("slash"); await pilot.pause(0.2)
        await pilot.press(*"docker", "enter"); await pilot.pause(0.4)
        fb = app.query_one("#gr-filter")
        t.check("global filter bar: criterion + count", fb.display and f"of {n_all} rules" in str(fb.render()))
        await pilot.press("escape"); await pilot.pause(0.3)
        t.check("global: esc clears the filter", not fb.display and g.row_count == n_all)

        # create form has a File row; saving (stubbed) closes it
        await pilot.press("c"); await pilot.pause(0.4)
        form = app.screen
        labels = [str(lbl.render()) for lbl in form.query(".label")]
        t.check("global c opens 'create baseline rule' with a Category row",
                "create baseline rule" in str(form.query_one(".popup-box").border_title)
                and form.query("#rf-category") and labels[-1] == "Category", labels)
        form.query_one("#rf-domain").value = "example.org"
        form.query_one("#rf-ports").value = "443"
        form.query_one("#rf-proto").value = "tcp"; await pilot.pause(0.1)
        await pilot.press("enter"); await pilot.pause(0.4)
        t.check("saved via add_baseline (stubbed) + closed",
                any(c[0] == "add_baseline" and c[3] == "example.org:443/tcp" for c in calls) and not is_modal(app),
                calls[-2:])
        # delete asks first
        g.focus(); await pilot.pause(0.1)
        n = len(calls)
        await pilot.press("d"); await pilot.pause(0.4)
        t.check("global d asks to confirm (it applies to every sandbox)",
                type(app.screen).__name__ == "ConfirmScreen"
                and "every sandbox" in str(app.screen.query_one(".c-header").render()))
        await pilot.press("n"); await pilot.pause(0.3)
        t.check("n: nothing deleted, focus back", len(calls) == n and app.focused is g)
        # centring a far row
        far = len(gs._rules) - 4
        gs.refresh_table(select=gs._rules[far], center=True); await pilot.pause(0.4)
        v = g.scrollable_content_region.height - g.header_height
        mid = g.scroll_y + v / 2
        t.check("global: selecting a rule centres it (or the view is at the end)", g.cursor_row == far and
                (g.scroll_y >= g.max_scroll_y - 1 or abs(far + 0.5 - mid) <= 2), (g.cursor_row, g.scroll_y, v))
        await pilot.press("escape"); await pilot.pause(0.2)
        t.check("global: esc goes to the tab bar", type(app.focused).__name__ == "ContentTabs")

        # ================= Build & Images =================
        el = timed()
        await goto_tab(app, pilot, "tab-build")
        t.check("build: tab switch is fast", el() < 600, f"{el():.0f} ms")
        b = await focus_table(app, pilot, "tab-build", "#bi-table")
        await pilot.pause(0.8)
        names = [str(b.get_row_at(i)[0]) for i in range(b.row_count)]
        t.check("build: sandbox-base is the first root", names and names[0] == "localhost/sandbox-base:latest",
                names[:1])
        t.check("build: harness under sandbox-base with a └─/├─ link",
                any(n.startswith(("└─ localhost/pi:", "├─ localhost/pi:")) for n in names), names)
        t.check("build: project image under its harness (guide + link)",
                any(n.lstrip(" │").startswith(("└─ localhost/pi/", "├─ localhost/pi/")) and
                    n.startswith(("   └─", "   ├─", "│  └─", "│  ├─")) for n in names), names)
        t.check("build: egress-gateway is its own root", "localhost/egress-gateway:latest" in names)
        await pilot.press("t"); await pilot.pause(0.3)
        t.check("build: t (tree/flat) removed", [str(b.get_row_at(i)[0]) for i in range(b.row_count)] == names)
        bs = app.query_one("BuildImagesScreen")
        bs.filter("pi"); await pilot.pause(0.3)
        fb = app.query_one("#bi-filter")
        t.check("build: filter bar", fb.display and '"pi"' in str(fb.render()))
        b.focus(); await pilot.press("escape"); await pilot.pause(0.3)
        t.check("build: esc clears the filter", not fb.display)
        b.focus(); b.move_cursor(row=0); await pilot.pause(0.1)
        await pilot.press("b"); await pilot.pause(0.5)
        scr = app.screen
        t.check("build sandbox-base: confirm lists the child images",
                type(scr).__name__ == "ConfirmScreen" and "localhost/pi:latest" in str(scr.query_one(".c-list").render()))
        acts = str(scr.query_one("ActionPanel").render())
        t.check("confirm actions in keybar style", acts == "y: yes • n: no", acts)
        await pilot.press("y"); await pilot.pause(0.4)
        t.check("confirmed -> build started (stubbed — no real build)",
                ("build", "localhost/sandbox-base:latest", False) in calls, calls[-2:])
        gw_row = next((i for i, n in enumerate(names) if "egress-gateway" in n), None)
        if gw_row is not None:
            b.move_cursor(row=gw_row); await pilot.pause(0.1)
            n = len(calls)
            await pilot.press("r"); await pilot.pause(0.5)
            scr = app.screen
            t.check("rebuild egress gateway: asks to confirm first (nothing built yet)",
                    type(scr).__name__ == "ConfirmScreen" and "egress gateway" in str(
                        scr.query_one(".c-header").render()) and len(calls) == n)
            await pilot.press("n"); await pilot.pause(0.3)
            t.check("n: nothing built", not [c for c in calls[n:] if c[0] == "build"])
            await pilot.press("b"); await pilot.pause(0.5)
            await pilot.press("y"); await pilot.pause(0.6)
            t.check("y: the gateway build starts (stubbed)",
                    ("build", "localhost/egress-gateway:latest", False) in calls, calls[-2:])
            from tui.controllers import images as imgc
            argv = imgc.build_argv("localhost/egress-gateway:latest", True)
            t.check("gateway image builds with image_build/egress/build.sh",
                    argv is not None and argv[-1].endswith("image_build/egress/build.sh"), argv)
        # A per-project image (nothing built on it): b and r ask too.
        proj_row = next((i for i, nm in enumerate(names) if "/pi/" in nm), None)
        t.check("build: a per-project image is listed", proj_row is not None, names)
        if proj_row is not None:
            proj_ref = bs._visible_rows()[proj_row].name
            for key, rebuild in (("b", False), ("r", True)):
                b.focus(); b.move_cursor(row=proj_row); await pilot.pause(0.1)
                n = len(calls)
                await pilot.press(key); await pilot.pause(0.5)
                scr = app.screen
                t.check(f"{key} on a per-project image: asks first, nothing built yet",
                        type(scr).__name__ == "ConfirmScreen" and len(calls) == n
                        and proj_ref in str(scr.query_one(".c-list").render()), type(scr).__name__)
                await pilot.press("n"); await pilot.pause(0.3)
                t.check(f"{key}, then n: nothing built", not [c for c in calls[n:] if c[0] == "build"])
                await pilot.press(key); await pilot.pause(0.5)
                await pilot.press("y"); await pilot.pause(0.4)
                t.check(f"{key}, then y: the project image {'re' if rebuild else ''}build starts (stubbed)",
                        ("build", proj_ref, rebuild) in calls, calls[-2:])
        # a: rebuild this and every child, in order
        b.move_cursor(row=0); await pilot.pause(0.1)
        await pilot.press("a"); await pilot.pause(0.6)
        scr = app.screen
        lst = str(scr.query_one(".c-list").render()) if type(scr).__name__ == "ConfirmScreen" else ""
        t.check("a: confirm lists sandbox-base first, then its children",
                lst.strip().startswith("localhost/sandbox-base:latest") and "localhost/pi:latest" in lst, lst)
        await pilot.press("y"); await pilot.pause(0.4)
        rb = [c for c in calls if c[0] == "rebuild_all"]
        t.check("a: queued rebuild of the tree (stubbed — no real build)",
                rb and rb[-1][1][0] == "localhost/sandbox-base:latest" and len(rb[-1][1]) > 1, rb[-1:])
        await pilot.press("p"); await pilot.pause(0.3)
        t.check("p asks to confirm prune", type(app.screen).__name__ == "ConfirmScreen")
        await pilot.press("y"); await pilot.pause(0.6)
        t.check("confirmed prune runs (stubbed)", ("admin", "prune dangling images") in calls)

        # project image -> correct build args (the earlier build error)
        from tui.controllers import images as imgc
        proj = [r.name for r in imgc.inventory() if r.section == "project"]
        if proj:
            argv = imgc.build_argv(proj[0], False)
            t.check("project image build args use --project=<project id>",
                    argv and any(a.startswith("--project=--") for a in argv), argv)
