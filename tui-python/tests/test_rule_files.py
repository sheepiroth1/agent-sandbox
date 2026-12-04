"""Real file writes — against the harness's TEMP copy of network_rules/ and an
empty temp project_mounts/ (never the user's files).

Covers the reported bugs: an ip rule saved into a domains file (edit that
changed the type), and the TUI crashing on delete once a file was broken.
"""
from __future__ import annotations

import logging

from harness import Checker, _AL_WRITES, _rules, _saved, focus_rules, focus_table, goto_tab, \
    is_modal, keybar, no_side_effects, running_app


def _loadable(al) -> bool:
    try:
        al.load_baseline()
        return True
    except ValueError:
        return False


async def run(t: Checker) -> None:
    logging.disable(logging.WARNING)
    calls = no_side_effects()
    from tui import paths
    from tui.controllers import allowlist as al
    from tui.controllers import persist as pc
    for n in _AL_WRITES:            # real writes — the dir is the temp copy
        setattr(al, n, _saved[f"al_{n}"])
    rules = _rules["rules_dir"]
    t.check("writing to a temp copy, not the real rules", str(paths.network_rules_dir()) == str(rules)
            and "/tmp/" in str(rules), rules)
    g_dir = rules / "global_rules"

    async with running_app() as (app, pilot):
        g = await focus_table(app, pilot, "tab-global", "#gr-table")
        gs = app.query_one("GlobalRulesScreen")

        # ---- create ip rule in a new category (the reported input) ----
        await pilot.press("c"); await pilot.pause(0.4)
        f = app.screen
        f.query_one("#rf-kind").value = "ip"; await pilot.pause(0.2)
        f.query_one("#ip-addr").value = "192.168.1.1"
        f.query_one("#ip-prefix").value = "1"
        f.query_one("#rf-ports").value = "443"
        f.query_one("#rf-category").value = "tui_added"; await pilot.pause(0.1)
        await pilot.press("enter"); await pilot.pause(0.6)
        ips = (g_dir / "allowed_ips.d/tui_added.conf").read_text()
        doms = (g_dir / "allowed_domains.d/tui_added.conf").read_text()
        t.check("ip rule lands in allowed_ips.d/tui_added.conf (not the domains file)",
                "192.168.1.1/1:443" in ips and "192.168.1.1" not in doms and not is_modal(app), (ips, doms))
        t.check("everything still loads", _loadable(al))
        cur = gs._rules[g.cursor_row]
        t.check("the new rule is selected", cur.raw == "192.168.1.1/1:443", cur.raw)

        # ---- edit a DOMAIN rule into an IP rule: it moves files (the bug) ----
        al.add_baseline("tui_added", "domain", "edit-me.example.com:443")
        gs.focus_rule("domain", "edit-me.example.com:443", "tui_added"); await pilot.pause(0.4)
        await pilot.press("e"); await pilot.pause(0.4)
        f = app.screen
        f.query_one("#rf-kind").value = "ip"; await pilot.pause(0.2)
        f.query_one("#ip-addr").value = "10.9.8.7"
        await pilot.pause(0.1)
        await pilot.press("enter"); await pilot.pause(0.6)
        ips = (g_dir / "allowed_ips.d/tui_added.conf").read_text()
        doms = (g_dir / "allowed_domains.d/tui_added.conf").read_text()
        t.check("edit domain -> ip: removed from domains, added to ips",
                "edit-me" not in doms and "10.9.8.7:443" in ips and "10.9.8.7" not in doms, (doms, ips))
        t.check("...and everything still loads", _loadable(al))

        # ---- the guard: an unloadable line is never written ----
        before = (g_dir / "allowed_domains.d/tui_added.conf").read_text()
        try:
            al.add_baseline("tui_added", "domain", "192.168.1.1/1:443")
            ok = False
        except ValueError as e:
            ok = "Invalid" in str(e)
        t.check("writing a line the gateway can't load is refused",
                ok and (g_dir / "allowed_domains.d/tui_added.conf").read_text() == before)
        try:
            al.add_baseline("tui_added", "ip", "10.9.8.7:443")
            dup = False
        except ValueError as e:
            dup = "already" in str(e)
        t.check("a duplicate line is refused", dup)

        # ---- delete (confirm) ----
        gs.focus_rule("ip", "192.168.1.1/1:443", "tui_added"); await pilot.pause(0.3)
        at = g.cursor_row
        await pilot.press("d"); await pilot.pause(0.4)
        await pilot.press("y"); await pilot.pause(0.5)
        t.check("delete after confirm removes the line",
                "192.168.1.1" not in (g_dir / "allowed_ips.d/tui_added.conf").read_text())
        t.check("after delete the cursor stays at the same position (not the top)",
                g.cursor_row == min(at, g.row_count - 1) and at > 0, (at, g.cursor_row))
        # Deleting the LAST row: the cursor moves to the new last row.
        al.add_baseline("tui_added", "ip", "255.255.255.254:443")
        gs.refresh_table(); await pilot.pause(0.3)
        g.focus(); g.move_cursor(row=g.row_count - 1); await pilot.pause(0.2)
        last = gs._rules[g.cursor_row]
        await pilot.press("d"); await pilot.pause(0.4)
        await pilot.press("y"); await pilot.pause(0.5)
        t.check("deleting the last row: cursor on the new last row",
                g.cursor_row == g.row_count - 1 and all(r.raw != last.raw for r in gs._rules),
                (last.raw, g.cursor_row, g.row_count))

        # ---- per-project: delete keeps the position too ----
        tb = await focus_rules(app, pilot)
        for host in ("pos-a.example.com", "pos-b.example.com", "pos-c.example.com"):
            al.add_project(tb._project_id, "domain", f"{host}:443")
        tb.refresh_rules_hard(); await pilot.pause(0.4)
        mid = next(i for i, d in enumerate(tb._row_map) if d.rule.host == "pos-b.example.com")
        tb.move_cursor(row=mid); await pilot.pause(0.1)
        await pilot.press("d"); await pilot.pause(0.4)
        await pilot.press("y"); await pilot.pause(0.5)
        t.check("per-project delete: cursor stays at the same position",
                tb.cursor_row == mid and all(d.rule.host != "pos-b.example.com" for d in tb._row_map),
                (mid, tb.cursor_row))
        g = await focus_table(app, pilot, "tab-global", "#gr-table")

        # ---- a file broken by hand: banner + x deletes the line, no crash ----
        bad = g_dir / "allowed_domains.d/tui_added.conf"
        bad.write_text(bad.read_text() + "192.168.1.1/1:443\n")
        gs.refresh_table(); await pilot.pause(0.4)
        banner = app.query_one("#msg-bar")
        t.check("broken file -> sticky red banner naming file:line, no crash",
                banner.active and banner.has_class("-error") and "tui_added.conf:" in str(banner.render())
                and "x: delete that line" in str(banner.render()), str(banner.render()))
        g.focus(); await pilot.press("down"); await pilot.pause(0.2)
        t.check("...it stays when the cursor moves", banner.active)
        await pilot.press("x"); await pilot.pause(0.4)
        scr = app.screen
        t.check("x asks to confirm, showing the line", type(scr).__name__ == "ConfirmScreen"
                and "192.168.1.1/1:443" in str(scr.query_one(".c-list").render()))
        await pilot.press("y"); await pilot.pause(0.6)
        t.check("confirmed: line removed, rules load again, banner gone",
                "192.168.1.1" not in bad.read_text() and _loadable(al) and not banner.active
                and g.row_count > 1, bad.read_text())

        # same in the per-project view
        bad.write_text(bad.read_text() + "192.168.1.1/1:443\n")
        tb = await focus_rules(app, pilot)
        tb.refresh_rules(); await pilot.pause(0.4)
        rb = app.query_one("#msg-bar")
        t.check("per-project view: same banner, empty table, no crash",
                rb.active and "x: delete that line" in str(rb.render()) and not tb._bounds)
        await pilot.press("x"); await pilot.pause(0.4)
        await pilot.press("y"); await pilot.pause(0.6)
        t.check("...x + y fixes it and the rules come back", not rb.active and tb._bounds and _loadable(al))

        # ---- per-project: edit changes type -> moves to allowed_ips.conf ----
        pid = tb._project_id
        al.add_project(pid, "domain", "proj-edit.example.com:443")
        tb.focus_rule("domain", "proj-edit.example.com:443"); await pilot.pause(0.4)
        await pilot.press("e"); await pilot.pause(0.4)
        f = app.screen
        f.query_one("#rf-kind").value = "ip"; await pilot.pause(0.2)
        f.query_one("#ip-addr").value = "10.1.2.3"; await pilot.pause(0.1)
        await pilot.press("enter"); await pilot.pause(0.6)
        pdir = rules / "project_rules" / pid
        pd = (pdir / "allowed_domains.conf").read_text() if (pdir / "allowed_domains.conf").exists() else ""
        pi = (pdir / "allowed_ips.conf").read_text() if (pdir / "allowed_ips.conf").exists() else ""
        t.check("project edit domain -> ip moves allowed_domains.conf -> allowed_ips.conf",
                "proj-edit" not in pd and "10.1.2.3:443" in pi, (pd, pi))

        # ---- Persist ----
        from tui import state
        prof = next(p for p in state.load() if p.id == pid)
        pm = _rules["project_mounts"]
        t.check("persist writes go to the temp project_mounts", str(paths.project_mounts_dir()) == str(pm))
        hdir = pc.project_dir(pid, prof.harness)
        hdir.mkdir(parents=True, exist_ok=True)
        (hdir / pc.REPORT_FILE).write_text("ext-state\tdir\t12\t340\nnotes.json\tfile\t\t\n")
        from tui.screens.main_layout import RightPane
        app.query_one(RightPane).active = "tab-persist"; await pilot.pause(0.4)
        pt = app.query_one("#persist-table"); pt.refresh_entries(); pt.focus(); await pilot.pause(0.3)
        names = [(e.source, e.name) for e in pt._entries]
        t.check("persist: harness defaults + last run's not-kept suggestions",
                ("suggested", "ext-state") in names and any(s == "harness" for s, _ in names), names)
        i = next(i for i, e in enumerate(pt._entries) if e.name == "ext-state")
        pt.move_cursor(row=i); await pilot.pause(0.1)
        await pilot.press("a"); await pilot.pause(0.4)
        conf = pc.project_conf(pid, prof.harness)
        t.check("a adds the suggestion to the project persist.conf",
                conf.exists() and "ext-state/ /opt/pi-agent/ext-state/" in conf.read_text(),
                conf.read_text() if conf.exists() else "-")
        t.check("...it now shows as kept (project)", any(e.source == "project" and e.name == "ext-state"
                                                       for e in pt._entries))
        await pilot.press("c"); await pilot.pause(0.4)
        f = app.screen
        f.query_one("#pf-name").value = "settings.json"; await pilot.pause(0.1)
        f.query_one("#pf-folder").value = False
        await pilot.press("enter"); await pilot.pause(0.4)
        fe = f.query_one("FieldError")
        t.check("forbidden entry refused by the start script's own rules (above the field)",
                fe.display and "not allowed" in str(fe.render()) and app.screen is f, str(fe.render()))
        f.query_one("#pf-name").value = "my-cache"; await pilot.pause(0.1)
        t.check("container path follows the name", f.query_one("#pf-path").value == "/opt/pi-agent/my-cache")
        f.query_one("#pf-folder").value = True
        await pilot.press("enter"); await pilot.pause(0.4)
        t.check("c creates an entry", "my-cache/ /opt/pi-agent/my-cache/" in conf.read_text()
                and not is_modal(app))
        h = next(i for i, e in enumerate(pt._entries) if e.source == "harness")
        pt.focus(); pt.move_cursor(row=h); await pilot.pause(0.1)
        await pilot.press("d"); await pilot.pause(0.3)
        pb = app.query_one("#msg-bar")
        t.check("d on a harness default: banner pointing at the harness file, nothing changed",
                pb.active and "persist.conf" in str(pb.render()) and not is_modal(app))
        await pilot.press("escape"); await pilot.pause(0.2)
        j = next(i for i, e in enumerate(pt._entries) if e.name == "my-cache")
        pt.move_cursor(row=j); await pilot.pause(0.1)
        await pilot.press("d"); await pilot.pause(0.3)
        await pilot.press("y"); await pilot.pause(0.4)
        t.check("d + y removes a project entry", "my-cache" not in conf.read_text()
                and "ext-state" in conf.read_text())
        t.check("persist delete: cursor at the same position (or the last row)",
                pt.cursor_row == min(j, len(pt._entries) - 1), (j, pt.cursor_row, len(pt._entries)))
