"""Per-project network rules: bounds, expand, colours, scroll, sort, filter, form."""
from __future__ import annotations

from rich.style import Style
from textual import events
from textual.widgets import DataTable, Static

from harness import Checker, focus_rules, goto_tab, is_modal, no_side_effects, running_app


def _visible(tbl):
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
    no_side_effects()
    from tui.screens.network_rule_per_project import (NetworkRules, RuleFormScreen,
                                                      _CHILD_BG, _PARENT_BG)
    from tui.screens.sort_popup import SortScreen
    async with running_app(size=(160, 40)) as (app, pilot):
        tb = await focus_rules(app, pilot)
        multi = [i for i, d in enumerate(tb._row_map) if tb._bounds[d.bound_idx].is_multi]
        t.check("rules loaded with multi-rule bounds", multi, len(tb._row_map))
        if not multi:
            return
        # pick a multi bound in the middle of the list
        row = multi[len(multi) // 2]
        parent = tb._row_map[row].rule
        tb.move_cursor(row=row); await pilot.pause(0.2)

        # ---- expand: the parent keeps its row value; background only when expanded ----
        base = Style()
        t.check("collapsed row has no background", tb._get_row_style(row, base).bgcolor is None)
        await pilot.press("space"); await pilot.pause(0.4)
        cur = tb._row_map[tb.cursor_row]
        t.check("expand: the parent row keeps its value", cur.rule is parent, cur.rule.host)
        members = [i for i, d in enumerate(tb._row_map) if d.bound_idx == cur.bound_idx]
        bgs = [tb._get_row_style(i, base).bgcolor for i in members]
        t.check("expanded: parent bg strong, members bg subtle",
                bgs[0] == _PARENT_BG.bgcolor and all(b == _CHILD_BG.bgcolor for b in bgs[1:]),
                [str(b) for b in bgs])
        after = members[-1] + 1
        if after < len(tb._row_map):
            t.check("row after the bound: no background", tb._get_row_style(after, base).bgcolor is None)
        hl = tb._bounds[cur.bound_idx].superset.host.removeprefix("*.")
        child_cell = str(tb.get_row_at(members[1])[2])
        t.check("members bold the common suffix", f"[bold]{hl}[/bold]" in child_cell, child_cell[:80])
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
        await pilot.press("A"); await pilot.pause(0.3)
        if any(tb._bounds[i].id in tb._expanded for i in range(len(tb._bounds))):
            await pilot.press("A"); await pilot.pause(0.3)   # back to all collapsed
        tb._expanded.clear(); tb._render(); await pilot.pause(0.3)

        # ---- scroll: expand doesn't jump; the wheel continues from where it is ----
        tb.focus(); await pilot.pause(0.1)
        row = multi[len(multi) // 2]
        tb.move_cursor(row=row); await pilot.pause(0.2)
        tb.scroll_to(y=max(tb.scroll_y + 4, 0), animate=False, immediate=True); await pilot.pause(0.3)
        before = _visible(tb)
        await pilot.press("space"); await pilot.pause(0.4)
        after_exp = _visible(tb)
        t.check("expand: cursor row stays visible", after_exp[0] >= after_exp[2] and after_exp[1] <= after_exp[3],
                (before, after_exp))
        y0 = tb.scroll_y
        await _wheel(tb, pilot, 3)
        t.check("wheel after expand scrolls from the current position (not top)",
                tb.scroll_y > y0 and tb.scroll_y >= 3, (y0, tb.scroll_y))
        y1 = tb.scroll_y
        await _wheel(tb, pilot, 1, down=False)
        t.check("wheel up works", tb.scroll_y < y1, (y1, tb.scroll_y))
        y2 = tb.scroll_y
        await pilot.pause(2.5)
        t.check("no background refresh moves the viewport", tb.scroll_y == y2, (y2, tb.scroll_y))
        await pilot.press("space"); await pilot.pause(0.4)
        t.check("collapse keeps the viewport", tb.scroll_y == y2, (y2, tb.scroll_y))

        # ---- sort: popup, multi-column, priority, header indicators ----
        t.check("default sort ENTRY ▲", str(tb.columns["ENTRY"].label) == "ENTRY ▲", str(tb.columns["ENTRY"].label))
        await pilot.press("s"); await pilot.pause(0.3)
        t.check("s opens the sort popup", isinstance(app.screen, SortScreen))
        await pilot.press("down", "down", "space", "space", "plus"); await pilot.pause(0.3)
        keys = [(k.column, k.descending) for k in tb._sort.keys]
        t.check("popup: PORTS desc raised above ENTRY asc", keys == [("PORTS", True), ("ENTRY", False)], keys)
        await pilot.press("escape"); await pilot.pause(0.3)
        t.check("sort popup closes back to the table", app.focused is tb)
        t.check("headers show priority", (str(tb.columns["PORTS"].label), str(tb.columns["ENTRY"].label))
                == ("PORTS ▼1", "ENTRY ▲2"))
        sups = [b.superset for b in tb._bounds]
        t.check("bounds ordered PORTS desc, then ENTRY asc", all(
            (a.ports or "") > (b.ports or "") or ((a.ports or "") == (b.ports or "")
                                                 and a.host.lower() <= b.host.lower())
            for a, b in zip(sups, sups[1:])))
        tb._click_mod = True
        tb.post_message(DataTable.HeaderSelected(tb, tb.columns["FILE"].key, 4, tb.columns["FILE"].label))
        await pilot.pause(0.3)
        t.check("shift/ctrl-click a header adds it as the next key",
                [k.column for k in tb._sort.keys] == ["PORTS", "ENTRY", "FILE"])
        tb._click_mod = False
        tb.post_message(DataTable.HeaderSelected(tb, tb.columns["SOURCE"].key, 1, tb.columns["SOURCE"].label))
        await pilot.pause(0.3)
        t.check("plain header click = single-column sort",
                [(k.column, k.descending) for k in tb._sort.keys] == [("SOURCE", False)])
        await pilot.press("s", "c", "escape"); await pilot.pause(0.3)
        t.check("c clears sorting", tb._sort.keys == [])
        tb._sort.click("ENTRY"); tb._render(); await pilot.pause(0.2)

        # ---- filter bar + esc clears ----
        total = sum(len(b.members) for b in tb._bounds)
        tb.filter("docker"); await pilot.pause(0.3)
        fb = app.query_one("#rules-filter")
        t.check("filter bar shows criterion + count", fb.display and '"docker"' in str(fb.render())
                and f"of {total} rules" in str(fb.render()), str(fb.render()))
        t.check("filtered rows all match", all(any("docker" in r.host for r in tb._bounds[d.bound_idx].members)
                                               for d in tb._row_map))
        tb.focus(); await pilot.pause(0.1)
        await pilot.press("escape"); await pilot.pause(0.3)
        t.check("esc clears the filter, focus stays", not fb.display and app.focused is tb
                and sum(len(b.members) for b in tb._bounds) == total)

        # ---- add form: typing a domain must not crash; overlap preview ----
        await pilot.press("a"); await pilot.pause(0.3)
        await pilot.press(*"example.com"); await pilot.pause(0.4)
        ov = str(app.screen.query_one("#rf-overlap").render())
        t.check("add form: typing a domain works (was a crash)", isinstance(app.screen, RuleFormScreen)
                and ov.startswith("overlap:"), ov)
        app.screen.query_one("#rf-entry").value = "*.docker.com"; await pilot.pause(0.3)
        ov = str(app.screen.query_one("#rf-overlap").render())
        t.check("add form: wildcard overlap detected", "domain" in ov, ov)
        await pilot.press("escape"); await pilot.pause(0.3)
        t.check("esc closes the form without saving", not is_modal(app) and app.focused is tb)

        # ---- editing a baseline row points to the Global tab ----
        msgs = []
        real = app.notify
        app.notify = lambda m, **k: (msgs.append(m), real(m, **k))
        b_row = next(i for i, d in enumerate(tb._row_map) if d.rule.source == "baseline")
        tb.move_cursor(row=b_row); await pilot.pause(0.1)
        await pilot.press("e"); await pilot.pause(0.2)
        app.notify = real
        t.check("baseline edit message", msgs[-1:] == ["edit baseline rules in [b]Network Rules (Global)[/b]"],
                msgs[-1:])
