"""Gateway report: what the gateway says it blocked or why it stopped
(controllers/gateway.py reads a temp gateway_status.json / controller.log the
harness points it at). The top-right status, the blocked icon in the sandbox
list, the gateway popup (`g`) and its log popup (`l`), and the reload when the
report changes. Nothing real is read or written (temp files, podman stubbed)."""
from __future__ import annotations

import json
import logging
import re

from harness import Checker, _rules, no_side_effects, running_app

P = "--tui-test-gw--"


def plain(text) -> str:
    return re.sub(r"\[/?[^\]]*\]", "", str(text))


async def run(t: Checker) -> None:
    logging.disable(logging.WARNING)
    no_side_effects()
    from textual.widgets import RichLog
    from tui import podman, state, theme
    from tui.controllers import gateway as gw_ctl
    from tui.controllers import sandbox as sbc
    from tui.screens.main_layout import MainLayout
    from tui.screens.overlays import GatewayLogScreen, GatewayPopup

    status_file, log_file = _rules["gateway_status"], _rules["gateway_log"]
    t.check("gateway report and log are temp files",
            gw_ctl.status_file() == status_file and gw_ctl.log_file() == log_file)
    status_file.unlink(missing_ok=True)
    log_file.unlink(missing_ok=True)

    def write_report(blocked=None, stopped=None):
        status_file.write_text(json.dumps({"updated": "x", "log": str(log_file),
                                           "blocked_projects": blocked or {},
                                           "stopped": stopped}))

    blocked = {P: {"since": "2026-12-10T23:28:09+0800",
                   "problems": ["dnsmasq for project X exited (rc=2): dnsmasq: failed to create "
                                "listening socket for 10.100.0.1: Address already in use"],
                   "next_step": "To try again: fix the cause, then edit one of the project's "
                                "rule files or start or stop one of its sandboxes."}}
    stopped = {"since": "2026-12-10T23:30:34+0800",
               "problems": ["update failed: [Errno 21] Is a directory: '/host/rules/x.json'"],
               "next_step": "Fix the cause, then start the gateway."}

    # ---- controller: reading the report ----
    t.check("no report -> nothing blocked, not stopped",
            gw_ctl.report() == gw_ctl.Report() and gw_ctl.mtime() == 0.0)
    status_file.write_text("{not json")
    t.check("unreadable report -> empty", gw_ctl.report() == gw_ctl.Report())
    write_report(blocked=blocked)
    r = gw_ctl.report()
    t.check("blocked project read with its problems and next step",
            list(r.blocked) == [P] and r.blocked[P].problems == blocked[P]["problems"]
            and r.blocked[P].next_step.startswith("To try again") and r.stopped is None)
    t.check("no log -> None", gw_ctl.log_tail() is None)

    # ---- sandbox rows: blocked only while the gateway runs ----
    real_containers, real_load = podman.containers, state.load
    prof = state.Profile(id=P, project_path="/tmp/x", project_name="gw_test", harness="pi")
    state.load = lambda: [prof]
    podman.containers = lambda: {"egress-gateway": "running", "gw_test-pi-abc": "running"}
    rows = sbc.list_rows()
    t.check("running sandbox of a blocked project -> blocked (still running)",
            rows[0].blocked and rows[0].status == sbc.RUNNING, rows)
    podman.containers = lambda: {"egress-gateway": "exited", "gw_test-pi-abc": "running"}
    t.check("gateway not running -> not marked blocked", not sbc.list_rows()[0].blocked)
    podman.containers, state.load = real_containers, real_load

    real_state, real_rows = podman.container_state, sbc.list_rows
    gw_state = ["running"]
    podman.container_state = lambda name: gw_state[0]
    # The app's own status refresh: one running sandbox of project P, marked
    # blocked the way list_rows does it (from the report, while the gateway runs).
    sbc.list_rows = lambda: [sbc.SandboxRow(
        profile=prof, status=sbc.RUNNING, container="gw_test-pi-abc",
        blocked=gw_state[0] == "running" and P in gw_ctl.report().blocked)]
    try:
        async with running_app() as (app, pilot):
            gw = app.query_one("#gw")

            # ---- top-right status ----
            status_file.unlink()
            app._refresh_gateway_async(); await pilot.pause(0.4)
            t.check("no report: plain running", plain(gw.render()) == "● gateway: running",
                    plain(gw.render()))
            write_report(blocked=blocked)
            app._check_gateway_report(); await pilot.pause(0.4)
            text = plain(gw.render())
            t.check("report changed -> reloaded: 1 project blocked, g for details",
                    text == "● gateway: running · 1 project blocked (g)", text)
            t.check("blocked: warning colour", gw.has_class("warning") and not gw.has_class("stopped"))

            # ---- sandbox list: blocked icon ----
            sl = app.query_one(MainLayout).sandbox_list
            cell = str(sl.query_one("#sandbox-table").get_row_at(0)[0])
            t.check("blocked sandbox: ⊘ in the error colour",
                    "⊘" in cell and theme.c("error") in cell, cell)

            # ---- gateway popup: why, next step, log ----
            app._focus_table(); await pilot.pause(0.2)
            await pilot.press("g"); await pilot.pause(0.3)
            t.check("g opens the gateway popup", isinstance(app.screen, GatewayPopup))
            box = plain(" ".join(str(s.render()) for s in app.screen.query("Static, Label")))
            t.check("popup: the blocked project by name, its problem and next step",
                    "Blocked" in box and "gw_test" in box and "Address already in use" in box
                    and "To try again" in box, box[:400])
            t.check("popup: the log file", str(log_file) in box)
            acts = str(app.screen.query_one("ActionPanel").render())
            t.check("popup actions end with l: log", acts.endswith("l: log"), acts)

            # ---- l: the log popup ----
            await pilot.press("l"); await pilot.pause(0.4)
            t.check("l opens the gateway log", isinstance(app.screen, GatewayLogScreen))
            lines = [str(x.text) if hasattr(x, "text") else str(x)
                     for x in app.screen.query_one("#gwlog", RichLog).lines]
            t.check("no log file: says so", any("No gateway log yet" in l for l in lines), lines)
            await pilot.press("escape"); await pilot.pause(0.3)
            log_file.write_text("2026-12-10 23:28:09,273 INFO Policy updated\n"
                                "2026-12-10 23:28:10,000 ERROR Project X: cut off: reason\n"
                                "To try again: fix the cause\n"
                                "2026-12-10 23:28:11,000 INFO next\n")
            await pilot.press("g"); await pilot.pause(0.3)
            await pilot.press("l"); await pilot.pause(0.4)
            log = app.screen.query_one("#gwlog", RichLog)
            text = "\n".join(s.text for s in log.lines)
            t.check("the log's lines are shown", "ERROR Project X: cut off" in text
                    and "To try again" in text and text.rstrip().endswith("INFO next"), text)
            err = theme.c("error").lower()
            styled = [s.text for s in log.lines
                      if any(seg.style and seg.style.color and err in str(seg.style.color.name).lower()
                             or (seg.style and err in str(seg.style).lower()) for seg in s)]
            t.check("an ERROR message and its next-step line in the error colour",
                    any("ERROR" in x for x in styled) and any("To try again" in x for x in styled)
                    and not any("INFO next" in x for x in styled), styled)
            await pilot.press("escape"); await pilot.pause(0.3)
            t.check("esc closes the log", not isinstance(app.screen, GatewayLogScreen))

            # ---- stopped by an error ----
            gw_state[0] = "exited"
            write_report(blocked=blocked, stopped=stopped)
            app._check_gateway_report(); await pilot.pause(0.4)
            text = plain(gw.render())
            t.check("stopped by an error: says so, g for details",
                    text == "○ gateway: exited by an error (g)", text)
            t.check("stopped: error colour", gw.has_class("stopped") and not gw.has_class("warning"))
            await pilot.press("g"); await pilot.pause(0.3)
            box = plain(" ".join(str(s.render()) for s in app.screen.query("Static, Label")))
            t.check("popup: why it stopped and the next step; blocked list not shown while stopped",
                    "Stopped by" in box and "Is a directory" in box and "start the gateway" in box
                    and "Blocked" not in box, box[:400])
            await pilot.press("escape"); await pilot.pause(0.2)

            # ---- stopped by the user: no error shown ----
            write_report()
            app._check_gateway_report(); await pilot.pause(0.4)
            t.check("stopped without an error: plain stopped",
                    plain(gw.render()) == "○ gateway: exited", plain(gw.render()))
    finally:
        podman.container_state, sbc.list_rows = real_state, real_rows
        status_file.unlink(missing_ok=True)
        log_file.unlink(missing_ok=True)
