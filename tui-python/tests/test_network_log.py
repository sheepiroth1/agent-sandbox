"""Network Log tab: rows from a temp netlog.db (the harness points
controllers/logs.py at it), columns, colours, `-` port, sort, filter, the
"new" badge and tally, and per-project separation. Nothing real is read or
written (temp DB, temp settings)."""
from __future__ import annotations

import logging
import re
import sqlite3
import time

from harness import Checker, _rules, no_side_effects, running_app

SCHEMA = """
CREATE TABLE events (ts INTEGER NOT NULL, project TEXT NOT NULL, host TEXT NOT NULL,
  ip TEXT, port INTEGER, proto TEXT, status TEXT NOT NULL, source TEXT NOT NULL);
CREATE INDEX events_project_ts ON events (project, ts);
"""
P, OTHER = "--tui-test-netlog--", "--tui-test-other--"


def plain(cell) -> str:
    return re.sub(r"\[/?[^\]]*\]", "", str(cell))


def add(db, ts, project, host, port, status, proto="tcp"):
    db.execute("INSERT INTO events VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
               (ts, project, host, None if port is None else "192.0.2.1", port,
                None if port is None else proto,
                status, "test"))


async def run(t: Checker) -> None:
    logging.disable(logging.WARNING)
    no_side_effects()
    from tui import settings, theme
    from tui.controllers import logs
    from tui.screens.main_layout import MainLayout, RightPane
    from tui.screens.network_log import NetworkLog

    path = _rules["netlog_db"]
    t.check("network log reads a temp DB", logs.db_file() == path, logs.db_file())
    path.unlink(missing_ok=True)
    now = int(time.time() * 1000)

    async with running_app() as (app, pilot):
        ml = app.query_one(MainLayout)
        rp = ml.query_one(RightPane)
        nl = ml.query_one(NetworkLog)
        rp.active = "tab-netlog"
        await pilot.pause(0.3)
        nl.set_project(P)
        # The sandbox list's refresh would select the user's real projects.
        nl.set_project = lambda pid: None
        nl.mark_viewed()
        await pilot.pause(0.2)
        tally = str(app.query_one("#nl-tally").render())
        t.check("no database: empty table, a hint in the tally line",
                nl.row_count == 0 and "No network log yet" in tally, tally)

        db = sqlite3.connect(str(path))
        db.executescript(SCHEMA)
        for i in range(21):
            add(db, now - 60_000 + i, P, "api.example.com", 443, "allowed")
        add(db, now - 50_000, P, "blocked.test", None, "blocked")
        add(db, now - 40_000, P, "evil.example.net", 443, "blocked_name")
        for i in range(120):
            add(db, now - 30_000 + i, P, "ports.example.org", 80, "blocked")
        add(db, now - 20_000, OTHER, "other-project.example", 443, "allowed")
        db.commit()

        settings.save(netlog_viewed={})       # never viewed: everything is new
        nl.mark_viewed()
        await pilot.pause(0.3)
        rows = [[plain(c) for c in nl.get_row_at(i)] for i in range(nl.row_count)]
        hosts = [r[1] for r in rows]
        t.check("one row per (host, port, protocol, status), newest first",
                hosts == ["ports.example.org", "evil.example.net", "blocked.test", "api.example.com"],
                hosts)
        t.check("other project's events not shown", "other-project.example" not in hosts)
        by_host = {r[1]: r for r in rows}
        t.check("port and protocol - for a host blocked at DNS", by_host["blocked.test"][2:4] == ["-", "-"],
                by_host["blocked.test"])
        t.check("hits counted, 99+ above 99",
                by_host["api.example.com"][4] == "21" and by_host["ports.example.org"][4] == "99+",
                (by_host["api.example.com"][4], by_host["ports.example.org"][4]))
        t.check("status labels", [by_host[h][5] for h in ("api.example.com", "blocked.test",
                                                          "evil.example.net")]
                == ["allowed", "blocked", "blocked (name)"])
        raw = {plain(nl.get_row_at(i)[1]): str(nl.get_row_at(i)[5]) for i in range(nl.row_count)}
        t.check("allowed green, blocked red",
                theme.c("success") in raw["api.example.com"]
                and theme.c("error") in raw["blocked.test"]
                and theme.c("error") in raw["evil.example.net"], raw)
        date = rows[0][0]
        t.check("date as MM-DD HH:MM", re.fullmatch(r"\d\d-\d\d \d\d:\d\d", date), date)
        tally = plain(app.query_one("#nl-tally").render())
        t.check("tally: new events since the last view, allowed / blocked",
                "143 new" in tally and "21 allowed" in tally and "122 blocked" in tally, tally)
        tab = str(rp.get_tab("tab-netlog").label)
        t.check("no badge while the tab is viewed", tab.strip() == "Network Log", tab)
        t.check("viewing saves the last-viewed time per project",
                settings.load().get("netlog_viewed", {}).get(P, 0) >= now)

        # ---- sort and filter ----
        nl._sort.promote("HOST")
        nl._render()
        await pilot.pause(0.1)
        t.check("header sort: host ascending",
                plain(nl.get_row_at(0)[1]) == "api.example.com", plain(nl.get_row_at(0)[1]))
        t.check("header shows the sort marker", "▲1" in str(nl.columns["HOST"].label),
                nl.columns["HOST"].label)
        nl.filter("example")
        await pilot.pause(0.1)
        fb = str(app.query_one("#netlog-filter").render())
        t.check("/ filter by host substring", nl.row_count == 3 and "3 of 4" in plain(fb),
                (nl.row_count, fb))
        nl.filter("")
        await pilot.pause(0.1)
        t.check("filter cleared", nl.row_count == 4, nl.row_count)

        # ---- badge: new events while another tab is shown ----
        rp.active = "tab-rules"
        await pilot.pause(0.3)
        db.execute("DELETE FROM events")   # badge counts by time, not rows
        for i in range(5):
            add(db, int(time.time() * 1000) + 1000 + i, P, "late.example.com", 443, "allowed")
        db.commit()
        nl.refresh_log()
        await pilot.pause(0.2)
        tab = str(rp.get_tab("tab-netlog").label)
        t.check("badge counts new events: 'Network Log (5)'", tab == "Network Log (5)", tab)
        for i in range(100):
            add(db, int(time.time() * 1000) + 2000 + i, P, "late.example.com", 443, "allowed")
        db.commit()
        nl.refresh_log()
        await pilot.pause(0.2)
        tab = str(rp.get_tab("tab-netlog").label)
        t.check("badge at most 3 characters: '(99+)'", tab == "Network Log (99+)", tab)
        rp.active = "tab-netlog"
        await pilot.pause(0.4)
        tab = str(rp.get_tab("tab-netlog").label)
        t.check("viewing the tab clears the badge", tab.strip() == "Network Log", tab)
        t.check("tally shows what was new at the view",
                "105 new" in plain(app.query_one("#nl-tally").render()),
                plain(app.query_one("#nl-tally").render()))

        # ---- protocol: TCP and UDP to the same host and port are two rows ----
        ts = int(time.time() * 1000) + 5000
        add(db, ts, P, "dns.example.com", 53, "allowed", proto="tcp")
        add(db, ts + 1, P, "dns.example.com", 53, "allowed", proto="udp")
        add(db, ts + 2, P, "dns.example.com", 53, "allowed", proto="udp")
        db.commit()
        nl.refresh_log()
        await pilot.pause(0.2)
        got = sorted((plain(nl.get_row_at(i)[3]), plain(nl.get_row_at(i)[4]))
                     for i in range(nl.row_count) if plain(nl.get_row_at(i)[1]) == "dns.example.com")
        t.check("PROTO column: tcp and udp rows apart", got == [("tcp", "1"), ("udp", "2")], got)

        # ---- keybar ----
        nl.focus()
        await pilot.pause(0.2)
        from harness import keybar
        t.check("keybar: s:sort, no separate filter (/ search is global)",
                "sort" in keybar(app) and "filter" not in keybar(app), keybar(app))
        db.close()
