"""Inputs and messages: two-step tab / ghost text / auto dropdown (Category,
IP prefix, persist path), TUI-side port checks, wrapped PORTS, the message
line vs toasts, build log close, egress build, copy-pasteable paths.

Rule writes are stubbed (no_side_effects); the rules shown come from the
harness's temp copy of network_rules/.
"""
from __future__ import annotations

import logging
from pathlib import Path

from harness import Checker, _rules, focus_table, goto_tab, is_modal, name_of, \
    no_side_effects, running_app


async def run(t: Checker) -> None:
    logging.disable(logging.WARNING)
    calls = no_side_effects()
    from tui import paths
    from tui.controllers import images as imgc
    from tui.screens.build_images import BuildLogScreen
    from tui.screens.rule_form import RuleForm
    from tui.textutil import wrap_ports
    from tui.widgets.form import check_ports

    # ---- pure helpers ----
    home = str(Path.home())
    t.check("paths.shown: home as ~, absolute", paths.shown(home + "/agent-sandbox/x.conf")
            == "~/agent-sandbox/x.conf" and paths.shown("/etc/hosts") == "/etc/hosts")
    t.check("paths.shown: a relative path becomes absolute",
            paths.shown("rel/x").startswith(("~/", "/")) and paths.shown("rel/x").endswith("/rel/x"))
    msgs = {s: check_ports(s) for s in ("aa", "443", "80,443", "8000-8100", "70000", "90-80",
                                        "80,,443", "", "1-a")}
    t.check("check_ports: valid specs pass", msgs["443"] is None and msgs["80,443"] is None
            and msgs["8000-8100"] is None, msgs)
    t.check("check_ports: plain words, never a Python error",
            all(m and "invalid literal" not in m for s, m in msgs.items()
                if s not in ("443", "80,443", "8000-8100")) and "65535" in msgs["70000"]
            and "backwards" in msgs["90-80"] and "between commas" in msgs["80,,443"], msgs)
    from tui.widgets.form import check_domain
    dm = {d: check_domain(d) for d in ("tui_add.com", "example.com", "*.example.com", "bücher.de",
                                       "http://x.com", "x.com:443", "a..b.com", "-x.com", "x.*.com", "*")}
    t.check("check_domain: valid domains pass (incl. wildcard, IDN)",
            dm["example.com"] is None and dm["*.example.com"] is None and dm["bücher.de"] is None, dm)
    t.check("check_domain: tui_add.com -> plain English (underscore), with a fix",
            "underscore" in dm["tui_add.com"] and "tui-add.com" in dm["tui_add.com"]
            and "internationalized" not in dm["tui_add.com"], dm["tui_add.com"])
    t.check("check_domain: other mistakes explained plainly",
            all(dm[k] for k in ("http://x.com", "x.com:443", "a..b.com", "-x.com", "x.*.com", "*"))
            and "Ports" in dm["x.com:443"] and "http://" in dm["http://x.com"], dm)
    w = wrap_ports("80,443,88-1111,8000-8100", 10)
    t.check("wrap_ports breaks after commas, never inside a range",
            w.split("\n") == ["80,443,", "88-1111,", "8000-8100"], w)
    argv = imgc.build_argv(imgc.GATEWAY, rebuild=True)
    t.check("egress gateway builds with image_build/egress/build.sh",
            argv is not None and argv[-1].endswith("image_build/egress/build.sh"), argv)

    # A long-ports baseline rule in the temp copy (like test-tui-add.com).
    g_file = _rules["rules_dir"] / "global_rules" / "allowed_domains.conf"
    g_file.write_text(g_file.read_text() + "tui-wrap-test.example.com:80,8443,9000-9100,10000-10100,20000\n")
    # Two categories sharing a prefix (temp copy).
    d_dir = _rules["rules_dir"] / "global_rules" / "allowed_domains.d"
    (d_dir / "zz_added.conf").write_text("zz-edit.example.com:443\n")
    (d_dir / "zz_added_more.conf").write_text("zz-more.example.com:443\n")

    async with running_app(notifications=True) as (app, pilot):
        # ---- PORTS wraps (global table) ----
        g = await focus_table(app, pilot, "tab-global", "#gr-table")
        gs = app.query_one("GlobalRulesScreen")
        i = next(i for i, r in enumerate(gs._rules) if r.host == "tui-wrap-test.example.com")
        cell = str(g.get_row_at(i)[1])
        import re as _re
        plain = _re.sub(r"\[/?[^\]]*\]", "", cell)
        t.check("PORTS isn't cut off: wraps onto more lines (global)",
                "\n" in plain and "".join(ln.strip() for ln in plain.split("\n"))
                == "80,8443,9000-9100,10000-10100,20000", repr(plain))

        # ---- Category: ghost text + dropdown ----
        await pilot.press("c"); await pilot.pause(0.4)
        f = app.screen
        cat = f.query_one("#rf-category")
        dd = cat.dropdown
        names = sorted({c.name for k in ("domain", "ip")
                        for c in __import__("tui.controllers.allowlist", fromlist=["x"])
                        .baseline_category_files(k) if c.name})
        f.query_one("#rf-domain").value = "x.example.com"
        ports = f.query_one("#rf-ports")
        ports.focus(); await pilot.pause(0.1)
        await pilot.press("tab"); await pilot.pause(0.4)
        t.check("tab from Ports -> Category; empty: no list until ↓",
                app.focused is cat and not dd.is_open, (name_of(app.focused), dd.is_open))
        t.check("descriptive placeholder is never filled (no ghost on empty Category)",
                cat.ghost() is None)
        first = names[0]
        await pilot.press(first[0]); await pilot.pause(0.4)
        t.check("typing filters the dropdown + ghost text completes",
                dd.is_open and cat.ghost() is not None and cat.ghost().lower().startswith(first[0].lower()),
                (cat.value, cat.ghost()))
        g1 = cat.ghost()
        await pilot.press("tab"); await pilot.pause(0.3)
        t.check("tab accepts the ghost text, stays in Category", cat.value == g1 and app.focused is cat
                and not dd.is_open, cat.value)
        await pilot.press("shift+tab"); await pilot.pause(0.2)
        await pilot.press("tab"); await pilot.pause(0.4)
        t.check("entering Category again selects all; list closed while all is selected",
                app.focused is cat and not cat.selection.is_empty and not dd.is_open)
        await pilot.press("home"); await pilot.pause(0.4)
        t.check("exact category value: nothing else starts with it -> no list",
                not dd.is_open, (cat.value, dd.is_open))
        cat.value = first[:3]; await pilot.pause(0.1)
        await pilot.press("shift+tab", "tab"); await pilot.pause(0.3)
        await pilot.press("home"); await pilot.pause(0.4)
        t.check("home (selection gone) opens the list of matches", dd.is_open, (cat.value, dd.is_open))
        await pilot.press("escape"); await pilot.pause(0.2)
        t.check("esc closes only the dropdown", not dd.is_open and app.screen is f)
        cat.value = ""; await pilot.pause(0.3)
        t.check("empty field: no list by itself", not dd.is_open)
        await pilot.press("down"); await pilot.pause(0.3)
        t.check("↓ on the empty field shows the full list (focus stays in the field)",
                dd.is_open and app.focused is cat and dd.option_count >= min(len(names), 8))
        n = len(calls)
        fe0 = f.query_one("FieldError")
        await pilot.press("enter"); await pilot.pause(0.4)
        t.check("Category (not the top row): enter with its list open does nothing + hint above it",
                dd.is_open and app.screen is f and len(calls) == n and fe0.display
                and "tab/space: select • esc: close list" in str(fe0.render())
                and fe0.border_title == "note" and fe0.has_class("-note")
                and fe0.region.y + fe0.region.height <= cat.region.y,
                (fe0.region, cat.region, dd.is_open, app.screen is f, calls[n:], str(fe0.render())[:60], name_of(app.focused)))
        await pilot.press("down"); await pilot.pause(0.2)
        t.check("second ↓ enters the list (and the hint is gone)",
                app.focused is dd and dd.highlighted == 0 and not fe0.display)
        await pilot.press("down"); await pilot.pause(0.1)
        t.check("↓ traverses the list", dd.highlighted == 1)
        await pilot.press("up", "up"); await pilot.pause(0.2)
        t.check("↑ at the top goes back to the field (only within the list)", app.focused is cat)
        await pilot.press("escape"); await pilot.pause(0.2)

        # ---- ports: letters can't be typed; bad spec in plain words ----
        ports.focus(); ports.value = ""; await pilot.pause(0.1)
        await pilot.press("a", "a", "4", "4", "3"); await pilot.pause(0.2)
        t.check("ports: letters can't be typed", ports.value == "443", ports.value)
        ports.value = "70000"; await pilot.pause(0.1)
        await pilot.press("enter"); await pilot.pause(0.4)
        fe = f.query_one("FieldError")
        t.check("bad port -> plain message under Ports",
                fe.display and "65535" in str(fe.render()) and "invalid literal" not in str(fe.render()),
                str(fe.render()))
        ports.value = "443"

        # ---- IP prefix: tab in the empty prefix fills 32 ----
        f.query_one("#rf-kind").value = "ip"; await pilot.pause(0.2)
        f.query_one("#ip-addr").value = "10.1.2.3"
        pre = f.query_one("#ip-prefix")
        pre.focus(); await pilot.pause(0.1)
        await pilot.press("tab"); await pilot.pause(0.2)
        t.check("tab in the empty IP prefix fills 32 (its placeholder)", pre.value == "32"
                and app.focused is pre, pre.value)
        await pilot.press("tab"); await pilot.pause(0.2)
        t.check("second tab moves on", app.focused is not pre, name_of(app.focused))
        await pilot.press("escape"); await pilot.pause(0.3)
        t.check("form closed with esc, nothing saved",
                not is_modal(app) and not [c for c in calls if c[0].startswith("add_")])

        # ---- message line: errors / warnings there, confirmations as toasts ----
        bar = app.query_one("#msg-bar")
        app.notify("tui-test error", severity="error"); await pilot.pause(0.2)
        t.check("notify(error) -> red message line above the keybar (not a toast)",
                bar.active and bar.has_class("-error") and "tui-test error" in str(bar.render())
                and not any("tui-test error" in str(n.message) for n in app._notifications), str(bar.render()))
        t.check("message line sits directly above the keybar",
                bar.region.y + bar.region.height == app.query_one("KeyBar").region.y,
                (bar.region, app.query_one("KeyBar").region))
        await pilot.press("escape"); await pilot.pause(0.2)
        t.check("esc dismisses it", not bar.active)
        app.notify("tui-test warning", severity="warning"); await pilot.pause(0.2)
        t.check("notify(warning) -> yellow message line", bar.active and not bar.has_class("-error"))
        await pilot.press("escape"); await pilot.pause(0.2)
        app.notify("tui-test done"); await pilot.pause(0.2)
        t.check("notify(information) stays a toast", not bar.active
                and any("tui-test done" in str(n.message) for n in app._notifications))
        app.show_banner("sticky tui-test", error=True, target="#gr-banner", sticky=True)
        await pilot.pause(0.2)
        await goto_tab(app, pilot, "tab-build"); await pilot.pause(0.3)
        t.check("sticky message about the global table hides on another tab",
                not bar.display or bar.has_class("-away"))
        await goto_tab(app, pilot, "tab-global"); await pilot.pause(0.3)
        t.check("...and is back with its table", bar.active and not bar.has_class("-away"))
        bar.hide(); await pilot.pause(0.1)

        # ---- edit a baseline rule in category zz_added: the list holds only
        #      categories starting with it (the reported bug) ----
        gs.refresh_table(); await pilot.pause(0.3)
        gs.focus_rule("domain", "zz-edit.example.com:443", "zz_added"); await pilot.pause(0.4)
        g.focus(); await pilot.pause(0.1)
        await pilot.press("e"); await pilot.pause(0.4)
        f = app.screen
        cat = f.query_one("#rf-category")
        cat.focus(); await pilot.pause(0.2)
        await pilot.press("end"); await pilot.pause(0.4)
        opts = [str(cat.dropdown.get_option_at_index(i).prompt) for i in range(cat.dropdown.option_count)]
        t.check("edit (category zz_added): list = only names starting with zz_added",
                cat.value == "zz_added" and opts == ["zz_added_more"], (cat.value, opts))
        await pilot.press("escape"); await pilot.pause(0.2)
        await pilot.press("escape"); await pilot.pause(0.3)

        # ---- build log: close panel once done (a harmless `true` job) ----
        app.push_screen(BuildLogScreen([["true"]], title="tui-test")); await pilot.pause(1.0)
        bl = app.screen
        acts = str(bl.query_one("#bl-actions").render())
        t.check("build log done: action panel says space/enter/esc:close",
                acts == "space/enter/esc: close", acts)
        await pilot.press("space"); await pilot.pause(0.3)
        t.check("space closes the finished build log", not isinstance(app.screen, BuildLogScreen))

    # ---- persist path: tab fills /opt/pi-agent/ ----
    from tui import reuse
    from tui.screens.persist import PersistForm
    async with running_app() as (app, pilot):
        app.push_screen(PersistForm(lambda *a: None)); await pilot.pause(0.4)
        pp = app.screen.query_one("#pf-path")
        pp.focus(); await pilot.pause(0.1)
        await pilot.press("tab"); await pilot.pause(0.2)
        t.check("persist: tab in the empty path fills its placeholder",
                pp.value == reuse.CONTAINER_AGENT_DIR + "/" and app.focused is pp, pp.value)
        await pilot.press("escape"); await pilot.pause(0.2)

        # ---- folder: ↓ on the empty field lists the home folders ----
        from tui.screens.create_sandbox import CreateSandboxScreen
        app.push_screen(CreateSandboxScreen()); await pilot.pause(0.4)
        fi = app.screen.query_one("#cs-folder")
        await pilot.press("down"); await pilot.pause(0.3)
        fills = list(fi.dropdown._fills.values())
        t.check("folder: ↓ on the empty field lists the home folders",
                fi.dropdown.is_open and fills and all(v.startswith(home + "/") for v in fills), fills[:3])
        await pilot.press("escape", "escape"); await pilot.pause(0.3)

    # ---- sandbox list / build table: a row vanishes -> same position ----
    async with running_app() as (app, pilot):
        ml = app.query_one("MainLayout")
        sl = ml.sandbox_list
        rows = list(sl._rows)
        sb = app.query_one("#sandbox-table")
        if len(rows) >= 3:
            app._focus_table(); sb.move_cursor(row=1); await pilot.pause(0.1)
            sl.render_rows(rows[:1] + rows[2:]); await pilot.pause(0.2)
            t.check("sandbox deleted: cursor stays at the same position", sb.cursor_row == 1, sb.cursor_row)
            sb.move_cursor(row=len(rows) - 2); await pilot.pause(0.1)
            sl.render_rows(rows[:1] + rows[2:-1]); await pilot.pause(0.2)
            t.check("last sandbox deleted: cursor on the new last row",
                    sb.cursor_row == len(rows) - 3, sb.cursor_row)
        else:
            t.check("sandbox delete position (needs 3+ sandboxes): skipped", True)
        b = await focus_table(app, pilot, "tab-build", "#bi-table")
        bs = app.query_one("BuildImagesScreen")
        await pilot.pause(1.0)
        imgs = list(getattr(bs, "_rows", []))
        if len(imgs) >= 2:
            b.move_cursor(row=b.row_count - 1); await pilot.pause(0.1)
            bs._rows = imgs[:-1]; bs._render_rows(); await pilot.pause(0.2)
            t.check("build table: last image gone -> cursor on the new last row (not the top)",
                    b.cursor_row == b.row_count - 1 and b.row_count > 1, (b.cursor_row, b.row_count))
