"""Theme contrast (no app): every text role reaches WCAG 4.5:1 on its theme's
background and surface; action bars rank key > text > separator, and the
separator stays visible (>= 1.8:1); expanded-bound rows keep the text
readable. Run: .venv/bin/python tests/unit_theme.py"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "tui-python"))
from tui import theme  # noqa: E402

fails = 0


def check(name, ok, detail=""):
    global fails
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"   [{detail}]" if not ok else ""))
    fails += not ok


for mode, p in theme.PALETTES.items():
    for bg_role in ("background", "surface"):
        bg = p[bg_role]
        for role in theme.TEXT_ROLES:
            cr = theme.contrast(p[role], bg)
            check(f"{mode}: {role} on {bg_role} >= 4.5", cr >= 4.5, f"{cr:.2f}")
        k, tx, sp = (theme.contrast(p[r], bg) for r in ("key", "text", "sep"))
        check(f"{mode}: action bar on {bg_role}: key > text > sep, sep >= 1.8",
              k > tx > sp >= 1.8, f"key {k:.2f} text {tx:.2f} sep {sp:.2f}")
    for bg_role in ("bound_parent_bg", "bound_child_bg"):
        for role in ("text", "baseline", "project"):
            cr = theme.contrast(p[role], p[bg_role])
            check(f"{mode}: {role} on {bg_role} >= 3", cr >= 3, f"{cr:.2f}")
    check(f"{mode}: every role defined in both themes",
          set(p) == set(theme.PALETTES["dark"]), set(p) ^ set(theme.PALETTES["dark"]))

print(f"{'all passed' if not fails else f'{fails} failed'}")
sys.exit(1 if fails else 0)
