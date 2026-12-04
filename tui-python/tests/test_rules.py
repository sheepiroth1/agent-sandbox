"""Per-project network rules: bounds, colours, scroll, sort, filter, rule form."""
from __future__ import annotations

from rich.style import Style
from textual import events
from textual.widgets import DataTable

from harness import Checker, focus_rules, goto_tab, is_modal, no_side_effects, running_app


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
    from tui.screens.network_rule_per_project import _CHILD_BG, _PARENT_BG, _SOURCE_COLOR, _rule_key
    from tui.screens.rule_form import RuleForm
    from tui.screens.sort_popup import SortScreen
    from tui.widgets.form import ErrorPanel, IPv4Field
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
                bgs[0] == _PARENT_BG.bgcolor and all(b == _CHILD_BG.bgcolor for b in bgs[1:]))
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

        # ---- sort popup: no "off", space flips, shift+↑/↓ = priority ----
        tb.focus(); await pilot.pause(0.1)
        t.check("headers show direction + priority", [str(tb.columns[c].label) for c in
                ("ENTRY", "SOURCE", "PORTS", "FILE")] == ["ENTRY ▲1", "SOURCE ▲2", "PORTS ▲3", "FILE ▲4"])
        await pilot.press("s"); await pilot.pause(0.3)
        pop = app.screen
        t.check("s opens the sort popup", isinstance(pop, SortScreen))
        acts = str(pop.query_one("ActionPanel").render())
        t.check("sort actions: no ↑/↓select, no esc", acts == "space:asc/desc  shift+↑/↓:priority  r:reset", acts)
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
        t.check("r resets to the default order", tb._sort.columns == ["ENTRY", "SOURCE", "PORTS", "FILE"]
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
        t.check("form actions in keybar style", acts == "enter:create  space:select type", acts)
        await pilot.press(*"example.com"); await pilot.pause(0.3)
        t.check("typing a domain works (was a crash)", form.query_one("#rf-domain").value == "example.com")
        form.query_one("#rf-domain").value = ""; await pilot.pause(0.1)
        await pilot.press("enter"); await pilot.pause(0.3)
        err = form.query_one(ErrorPanel)
        t.check("empty entry -> error panel (no glyphs), form stays open",
                err.display and "enter a domain" in str(err.render()) and "✗" not in str(err.render())
                and app.screen is form, str(err.render()))
        # type dropdown -> ip; address + prefix boxes
        await pilot.press("up"); await pilot.pause(0.1)
        await pilot.press("space"); await pilot.pause(0.3)
        await pilot.press("down", "space"); await pilot.pause(0.3)
        t.check("space-select type = ip", str(form.query_one("#rf-kind").value) == "ip")
        ipf = form.query_one(IPv4Field)
        t.check("ip: address box + prefix box with a faded 32",
                ipf.display and not form.query_one("#rf-domain").display
                and form.query_one("#ip-prefix").placeholder == "32")
        await pilot.press("down"); await pilot.pause(0.2)
        for k in ["1", "0", "full_stop", "0", "full_stop", "0", "full_stop", "7", "slash", "2", "4"]:
            await pilot.press(k); await pilot.pause(0.02)
        await pilot.pause(0.2)
        t.check("typing an address then '/' moves to the prefix", ipf.value == "10.0.0.7/24", ipf.value)
        form.query_one("#ip-prefix").value = ""; await pilot.pause(0.1)
        t.check("empty prefix is NOT written (/32 is display only)", ipf.value == "10.0.0.7", ipf.value)
        form.query_one("#ip-addr").value = "10.0.0.999"; await pilot.pause(0.1)
        await pilot.press("enter"); await pilot.pause(0.3)
        t.check("bad address -> error panel", err.display and "not a valid IPv4" in str(err.render()))
        form.query_one("#ip-addr").value = "10.0.0.7"; await pilot.pause(0.1)
        await pilot.press("enter"); await pilot.pause(0.4)
        t.check("valid -> saved (stubbed) and the form closes",
                ("add_project", tb._project_id, "ip", "10.0.0.7") in calls and not is_modal(app), calls[-2:])
        t.check("focus back on the rules table", app.focused is tb)
