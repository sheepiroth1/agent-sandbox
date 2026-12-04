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
        kinds = [r.kind != "domain" for r in gs._rules]
        t.check("global: domains first, then IPs", _sorted(kinds))
        doms = [r.host.lower() for r in gs._rules if r.kind == "domain"]
        t.check("global: domains sorted by ENTRY", _sorted(doms))
        await pilot.press("s"); await pilot.pause(0.3)
        await pilot.press("space", "space", "down", "space"); await pilot.pause(0.2)  # ENTRY off, PORTS asc
        await pilot.press("escape"); await pilot.pause(0.3)
        keys = [(k.column, k.descending) for k in gs._sort.keys]
        t.check("global sort popup: PORTS asc only", keys == [("PORTS", False)], keys)
        t.check("global sort: focus back on the table", app.focused is g)
        doms = [r for r in gs._rules if r.kind == "domain"]
        t.check("global: domains sorted by PORTS", _sorted([r.ports or "" for r in doms]))
        gs._sort.click("ENTRY"); gs.refresh_table(); await pilot.pause(0.2)

        n_all = g.row_count
        await pilot.press("slash"); await pilot.pause(0.2)
        await pilot.press(*"docker", "enter"); await pilot.pause(0.4)
        fb = app.query_one("#gr-filter")
        t.check("global filter bar: criterion + count", fb.display and '"docker"' in str(fb.render())
                and f"of {n_all} rules" in str(fb.render()), str(fb.render()))
        t.check("global filter: focus on the filtered table", app.focused is g)
        await pilot.press("escape"); await pilot.pause(0.3)
        t.check("global: esc clears the filter", not fb.display and g.row_count == n_all)
        await pilot.press("escape"); await pilot.pause(0.2)
        t.check("global: 2nd esc goes to the tab bar", type(app.focused).__name__ == "ContentTabs")

        # ================= Build & Images =================
        el = timed()
        await goto_tab(app, pilot, "tab-build")
        t.check("build: tab switch is fast", el() < 600, f"{el():.0f} ms")
        b = await focus_table(app, pilot, "tab-build", "#bi-table")
        await pilot.pause(0.8)
        names = [str(b.get_row_at(i)[0]) for i in range(b.row_count)]
        bs = app.query_one("BuildImagesScreen")
        pairs = [(r.name, d) for r, d in bs._visible()]
        depth = dict(pairs)
        t.check("build: sandbox-base is the first root", pairs and pairs[0] == ("localhost/sandbox-base:latest", 0),
                pairs[:1])
        t.check("build: egress-gateway is its own root", depth.get("localhost/egress-gateway:latest") == 0, pairs)
        harness_rows = [i for i, (n, d) in enumerate(pairs) if d == 1]
        t.check("build: harness indented under sandbox-base", harness_rows and
                all(names[i].startswith("  localhost/") for i in harness_rows), names)
        proj = [i for i, (n, d) in enumerate(pairs) if d == 2]
        if proj:
            t.check("build: project images indented under their harness",
                    all(names[i].startswith("    localhost/") for i in proj), names)
        await pilot.press("t"); await pilot.pause(0.3)
        flat = [str(b.get_row_at(i)[0]) for i in range(b.row_count)]
        t.check("build: t switches to a flat list", not any(n.startswith(" ") for n in flat), flat)
        await pilot.press("t"); await pilot.pause(0.3)
        bs.filter("pi"); await pilot.pause(0.3)
        fb = app.query_one("#bi-filter")
        t.check("build: filter bar", fb.display and '"pi"' in str(fb.render()), str(fb.render()))
        b.focus(); await pilot.press("escape"); await pilot.pause(0.3)
        t.check("build: esc clears the filter", not fb.display)
        b.focus(); await pilot.pause(0.1)
        await pilot.press("p"); await pilot.pause(0.3)
        t.check("build: p asks to confirm prune", type(app.screen).__name__ == "ConfirmScreen")
        await pilot.press("y"); await pilot.pause(0.6)
        t.check("build: confirmed prune runs (stubbed)", ("admin", "prune dangling images") in calls, calls[-2:])
