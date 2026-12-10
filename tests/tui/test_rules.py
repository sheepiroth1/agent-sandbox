"""Per-project network rules: bounds, colours, scroll, sort, filter, rule form."""
from __future__ import annotations

from rich.style import Style
from textual import events
from textual.widgets import Select, DataTable

from harness import Checker, focus_rules, goto_tab, is_modal, keybar, no_side_effects, running_app


def _view(tbl):
    offs = [0]
    for h in tbl._row_heights:
        offs.append(offs[-1] + h)
    c = tbl.cursor_row
    v = tbl.scrollable_content_region.height - tbl.header_height
    return offs[c], offs[c + 1], int(tbl.scroll_y), int(tbl.scroll_y) + v


async def _wheel(tbl, pilot, n, down=True):
    cls = events.MouseScrollDown if down else events.MouseScrollUp
    for _ in range(n):
        tbl.post_message(cls(tbl, 5, 5, 0, 0, 0, False, False, False, screen_x=5, screen_y=5))
        await pilot.pause(0.15)


async def run(t: Checker) -> None:
    calls = no_side_effects()
    # Seed a project rule in the TEMP rules copy for every sandbox, so the
    # project-rule checks (delete confirm, colours) run whatever the user's
    # real project rules are.
    from harness import _rules
    from tui import state
    for prof in state.load():
        f = _rules["rules_dir"] / "project_rules" / prof.id / "allowed_domains.conf"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text((f.read_text() if f.exists() else "") + "tui-seed.example.com:443\n")
    from tui.screens.network_rule_per_project import _SOURCE_COLOR, _rule_key
    from tui import theme
    from tui.screens.rule_form import RuleForm
    from tui.screens.sort_popup import SortScreen
    from tui.widgets.form import FieldError, IPv4Field
    async with running_app(size=(160, 40)) as (app, pilot):
        tb = await focus_rules(app, pilot)
        multi = [i for i, d in enumerate(tb._row_map) if tb._bounds[d.bound_idx].is_multi]
        t.check("rules loaded with multi-rule bounds", multi, len(tb._row_map))
        if not multi:
            return

        # ---- source colours ----
        cell = {d.rule.source: str(tb.get_row_at(i)[1]) for i, d in enumerate(tb._row_map)}
        t.check("baseline rows use the baseline colour", _SOURCE_COLOR["baseline"] in cell.get("baseline", ""),
                cell.get("baseline"))
        if "project" in cell:
            t.check("project rows use a different colour", _SOURCE_COLOR["project"] in cell["project"],
                    cell["project"])

        # ---- expand: parent keeps its value; backgrounds only when expanded ----
        row = multi[len(multi) // 2]
        parent = tb._row_map[row].rule
        tb.move_cursor(row=row); await pilot.pause(0.2)
        base = Style()
        t.check("collapsed row has no background", tb._get_row_style(row, base).bgcolor is None)
        await pilot.press("space"); await pilot.pause(0.4)
        cur = tb._row_map[tb.cursor_row]
        t.check("expand: the parent row keeps its value", cur.rule is parent, cur.rule.host)
        members = [i for i, d in enumerate(tb._row_map) if d.bound_idx == cur.bound_idx]
        bgs = [tb._get_row_style(i, base).bgcolor for i in members]
        t.check("expanded: parent bg strong, members bg subtle",
                bgs[0] == Style(bgcolor=theme.c("bound_parent_bg")).bgcolor
                and all(b == Style(bgcolor=theme.c("bound_child_bg")).bgcolor for b in bgs[1:]))
        t.check("expanded rows keep their source colour", _SOURCE_COLOR[tb._row_map[members[1]].rule.source]
                in str(tb.get_row_at(members[1])[1]))
        hl = tb._bounds[cur.bound_idx].superset.host.removeprefix("*.")
        t.check("members bold the common suffix", f"[bold]{hl}[/bold]" in str(tb.get_row_at(members[1])[2]))
        await pilot.press("space"); await pilot.pause(0.4)
        t.check("collapse: background gone", tb._get_row_style(tb.cursor_row, base).bgcolor is None)

        # ---- selection kept across reload / navigation ----
        await pilot.press("space"); await pilot.pause(0.3)
        await pilot.press("down"); await pilot.pause(0.2)
        sel = tb._row_map[tb.cursor_row].rule.raw
        tb.refresh_rules(); await pilot.pause(0.3)
        t.check("selection kept after reload", tb._row_map[tb.cursor_row].rule.raw == sel)
        await pilot.press("escape", "down"); await pilot.pause(0.3)
        t.check("selection kept after leaving + re-entering", tb._row_map[tb.cursor_row].rule.raw == sel)
        await goto_tab(app, pilot, "tab-global")
        await goto_tab(app, pilot, "tab-sandboxes")
        t.check("selection kept after a top-tab switch", tb._row_map[tb.cursor_row].rule.raw == sel)
        tb._expanded.clear(); tb._render(); await pilot.pause(0.3)

        # ---- scroll: expand doesn't jump; the wheel continues from where it is ----
        tb.focus(); await pilot.pause(0.1)
        tb.move_cursor(row=row); await pilot.pause(0.2)
        tb.scroll_to(y=max(tb.scroll_y + 4, 0), animate=False, immediate=True); await pilot.pause(0.3)
        await pilot.press("space"); await pilot.pause(0.4)
        v = _view(tb)
        t.check("expand: cursor row stays visible", v[0] >= v[2] and v[1] <= v[3], v)
        y0 = tb.scroll_y
        await _wheel(tb, pilot, 3)
        t.check("wheel after expand scrolls from the current position (not top)", tb.scroll_y > y0,
                (y0, tb.scroll_y))
        y1 = tb.scroll_y
        await _wheel(tb, pilot, 1, down=False)
        t.check("wheel up works", tb.scroll_y < y1)
        y2 = tb.scroll_y
        await pilot.pause(2.5)
        t.check("no background refresh moves the viewport", tb.scroll_y == y2)
        await pilot.press("space"); await pilot.pause(0.4)
        t.check("collapse keeps the viewport", tb.scroll_y == y2, (y2, tb.scroll_y))

        # ---- centre a row (used after create / edit) ----
        far = len(tb._row_map) - 3
        tb._render(keep=(tb._bounds[tb._row_map[far].bound_idx].id, _rule_key(tb._row_map[far].rule)),
                   center=True)
        await pilot.pause(0.4)
        top, bot, s0, s1 = _view(tb)
        mid = (s0 + s1) / 2
        at_end = tb.scroll_y >= tb.max_scroll_y - 1
        t.check("centre: the row is in the middle of the view (or the view is at the end)",
                tb.cursor_row == far and (abs((top + bot) / 2 - mid) <= 2 or at_end), (top, bot, s0, s1))

        # ---- A: expand/collapse all in place; label follows the state ----
        tb._expanded.clear(); tb._render(); await pilot.pause(0.3)
        tb.focus(); await pilot.pause(0.1)
        t.check("keybar says A:expand all while collapsed", "A: expand all" in keybar(app), keybar(app))
        # a row with collapsed multi-bounds above it, scrolled to mid-view
        below = [i for i in range(len(tb._row_map))
                 if sum(1 for j in range(i) if tb._bounds[tb._row_map[j].bound_idx].is_multi) >= 3]
        r0 = below[len(below) // 2]
        tb.move_cursor(row=r0); await pilot.pause(0.2)
        sel_rule = tb._row_map[r0].rule
        off0 = sum(tb._row_heights[:r0]) - int(tb.scroll_y)
        await pilot.press("A"); await pilot.pause(0.5)
        r1 = tb.cursor_row
        off1 = sum(tb._row_heights[:r1]) - int(tb.scroll_y)
        t.check("A expands all in place: same rule selected, same place on screen",
                tb._row_map[r1].rule is sel_rule or tb._row_map[r1].rule.raw == sel_rule.raw
                and off1 == off0, (off0, off1, r0, r1))
        t.check("...and the selected row stays on screen at that spot", off1 == off0, (off0, off1))
        t.check("keybar now says A:collapse all", "A: collapse all" in keybar(app), keybar(app))
        # leave + come back (other sandbox, then back): state kept
        pid = tb._project_id
        others = [r.profile.id for r in app.query_one("MainLayout").sandbox_list._rows
                  if r.profile.id != pid]
        if others:
            tb.set_project(others[0]); await pilot.pause(0.3)
            tb.set_project(pid); await pilot.pause(0.3)
            multi_ids = {b.id for b in tb._bounds if b.is_multi}
            t.check("expanded state kept after switching sandboxes and back",
                    multi_ids and multi_ids <= tb._expanded)
        await pilot.press("A"); await pilot.pause(0.5)
        t.check("A again collapses all (label back)", not tb._expanded and "A: expand all" in keybar(app))

        # ---- sort popup: no "off", space flips, shift+↑/↓ = priority ----
        tb.focus(); await pilot.pause(0.1)
        t.check("headers show direction + priority", [str(tb.columns[c].label) for c in
                ("ENTRY", "SOURCE", "PORTS", "FILE")] == ["ENTRY ▲1", "SOURCE ▲2", "PORTS ▲3", "FILE ▲4"])
        await pilot.press("s"); await pilot.pause(0.3)
        pop = app.screen
        t.check("s opens the sort popup", isinstance(pop, SortScreen))
        acts = str(pop.query_one("ActionPanel").render())
        # Wrapped only between entries (never inside "r: reset").
        t.check("sort actions: no ↑/↓select, no esc; whole entries per line",
                acts.split("\n") == ["space: asc/desc • shift+↑/↓: priority", "r: reset"], acts)
        await pilot.press("down", "down"); await pilot.pause(0.1)      # PORTS
        await pilot.press("space"); await pilot.pause(0.2)
        t.check("space flips PORTS to desc; selection stays on PORTS",
                pop._col == "PORTS" and tb._sort.direction("PORTS") == "desc")
        await pilot.press("shift+up", "shift+up"); await pilot.pause(0.2)
        t.check("shift+↑ raises PORTS to priority 1, selection follows it",
                tb._sort.columns[0] == "PORTS" and pop._col == "PORTS", tb._sort.columns)
        await pilot.press("shift+down"); await pilot.pause(0.2)
        t.check("shift+↓ lowers it again", tb._sort.columns[:2] == ["ENTRY", "PORTS"], tb._sort.columns)
        await pilot.press("shift+up"); await pilot.pause(0.2)
        await pilot.press("escape"); await pilot.pause(0.3)
        t.check("closes back to the table", app.focused is tb)
        sups = [b.superset for b in tb._bounds]
        t.check("bounds ordered PORTS desc, then ENTRY asc", all(
            (a.ports or "") > (b.ports or "") or ((a.ports or "") == (b.ports or "")
                                                 and a.host.lower() <= b.host.lower())
            for a, b in zip(sups, sups[1:])))
        tb.post_message(DataTable.HeaderSelected(tb, tb.columns["FILE"].key, 4, tb.columns["FILE"].label))
        await pilot.pause(0.3)
        t.check("header click: that column becomes primary (asc)",
                tb._sort.columns[0] == "FILE" and tb._sort.direction("FILE") == "asc")
        tb.post_message(DataTable.HeaderSelected(tb, tb.columns["FILE"].key, 4, tb.columns["FILE"].label))
        await pilot.pause(0.3)
        t.check("clicking it again flips it", tb._sort.direction("FILE") == "desc")
        await pilot.press("s", "r", "escape"); await pilot.pause(0.3)
        t.check("r resets to the default order", tb._sort.columns == ["ENTRY", "SOURCE", "PORTS", "FILE", "PROTO"]
                and all(tb._sort.direction(c) == "asc" for c in tb._sort.columns))

        # ---- filter bar + esc clears ----
        total = sum(len(b.members) for b in tb._bounds)
        tb.filter("docker"); await pilot.pause(0.3)
        fb = app.query_one("#rules-filter")
        t.check("filter bar shows criterion + count", fb.display and f"of {total} rules" in str(fb.render()))
        tb.focus(); await pilot.press("escape"); await pilot.pause(0.3)
        t.check("esc clears the filter", not fb.display and app.focused is tb)

        # ---- rule form ----
        await pilot.press("c"); await pilot.pause(0.4)
        form = app.screen
        t.check("c opens 'create rule'", isinstance(form, RuleForm) and "create rule" in str(
            form.query_one(".popup-box").border_title))
        t.check("no overlap line any more", not form.query("#rf-overlap"))
        acts = str(form.query_one("ActionPanel").render())
        t.check("form actions in keybar style", acts == "enter: create • space: select • tab: next • shift+tab: prev", acts)
        await pilot.press(*"example.com"); await pilot.pause(0.3)
        t.check("typing a domain works (was a crash)", form.query_one("#rf-domain").value == "example.com")
        fe = form.query_one(FieldError)
        rows0 = [r.region for r in form.query(".row")]
        await pilot.press("enter"); await pilot.pause(0.4)
        ports = form.query_one("#rf-ports")
        t.check("no ports -> error above Ports (a rule without ports allows nothing)",
                fe.display and "allows nothing" in str(fe.render()) and app.focused is ports
                and fe.region.y + fe.region.height == ports.region.y and fe.region.x == ports.region.x,
                (str(fe.render()), fe.region, ports.region))
        t.check("...the form didn't move", [r.region for r in form.query(".row")] == rows0)
        form.query_one("#rf-domain").value = ""; await pilot.pause(0.1)
        await pilot.press("enter"); await pilot.pause(0.4)
        dom = form.query_one("#rf-domain")
        t.check("empty entry -> error above Entry (no glyphs), focus there, form stays open",
                fe.display and "enter a domain" in str(fe.render()) and "✗" not in str(fe.render())
                and app.focused is dom and app.screen is form, str(fe.render()))
        await pilot.press("x"); await pilot.pause(0.2)
        t.check("typing clears the error", not fe.display)
        dom.value = ""
        # type dropdown -> ip; address + prefix boxes
        await pilot.press("shift+tab"); await pilot.pause(0.1)
        await pilot.press("space"); await pilot.pause(0.3)
        await pilot.press("down", "space"); await pilot.pause(0.3)
        t.check("space-select type = ip", str(form.query_one("#rf-kind").value) == "ip")
        ipf = form.query_one(IPv4Field)
        t.check("ip: address box + prefix box with a faded 32",
                ipf.display and not form.query_one("#rf-domain").display
                and form.query_one("#ip-prefix").placeholder == "32")
        await pilot.press("tab"); await pilot.pause(0.2)
        for k in ["1", "0", "full_stop", "0", "full_stop", "0", "full_stop", "7", "slash", "2", "4"]:
            await pilot.press(k); await pilot.pause(0.02)
        await pilot.pause(0.2)
        t.check("typing an address then '/' moves to the prefix", ipf.value == "10.0.0.7/24", ipf.value)
        form.query_one("#ip-prefix").value = ""; await pilot.pause(0.1)
        t.check("empty prefix is NOT written (/32 is display only)", ipf.value == "10.0.0.7", ipf.value)
        ports.value = "443"
        form.query_one("#ip-addr").value = "10.0.0.999"; await pilot.pause(0.1)
        await pilot.press("enter"); await pilot.pause(0.4)
        t.check("bad address -> error above the address", fe.display and "not a valid IPv4" in str(fe.render())
                and fe.region.y + fe.region.height == ipf.region.y and fe.region.x == ipf.region.x,
                (fe.region, ipf.region))
        form.query_one("#ip-addr").value = "10.0.0.7"; await pilot.pause(0.1)
        # enter with the type list open: does nothing (no pick, no submit) + hint
        kind = form.query_one("#rf-kind")
        kind.focus(); await pilot.press("space"); await pilot.pause(0.3)
        await pilot.press("up"); await pilot.pause(0.1)
        n = len(calls)
        await pilot.press("enter"); await pilot.pause(0.5)
        t.check("enter with the type list open: nothing (list stays, not saved), hint shown",
                kind.expanded and str(kind.value) == "ip" and is_modal(app) and len(calls) == n
                and fe.display and "tab/space: select • esc: close list" in str(fe.render()), (calls[n:], str(fe.render())))
        await pilot.press("escape"); await pilot.pause(0.3)
        t.check("next key removes the hint; esc closes only the list",
                not fe.display and not kind.expanded and is_modal(app))
        proto = form.query_one("#rf-proto")
        t.check("protocol has no default", proto.is_blank(), proto.value)
        await pilot.press("enter"); await pilot.pause(0.4)
        t.check("no protocol -> error above Protocol, not saved",
                fe.display and "choose a protocol" in str(fe.render()) and app.focused is proto
                and is_modal(app), str(fe.render()))
        proto.value = "udp"; await pilot.pause(0.1)
        await pilot.press("enter"); await pilot.pause(0.5)
        t.check("enter with the list closed saves (stubbed) with /udp, form closed",
                ("add_project", tb._project_id, "ip", "10.0.0.7:443/udp") in calls and not is_modal(app),
                calls[-2:])
        t.check("focus back on the rules table", app.focused is tb)

        # ---- delete asks first ----
        pr = next((i for i, d in enumerate(tb._row_map) if d.rule.source == "project"), None)
        if pr is not None:
            tb.move_cursor(row=pr); await pilot.pause(0.1)
            n = len(calls)
            await pilot.press("d"); await pilot.pause(0.4)
            scr = app.screen
            t.check("d asks to confirm, showing the rule", type(scr).__name__ == "ConfirmScreen"
                    and tb._row_map[pr].rule.raw in str(scr.query_one(".c-list").render()))
            await pilot.press("n"); await pilot.pause(0.3)
            t.check("n: nothing deleted", len(calls) == n and app.focused is tb)
            await pilot.press("d"); await pilot.pause(0.3)
            await pilot.press("y"); await pilot.pause(0.4)
            t.check("y: deleted (stubbed)", any(c[0] == "delete_project" for c in calls[n:]), calls[n:])
