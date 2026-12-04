"""Non-wrapping tab bars.

Textual's ``Tabs`` wraps around: → on the last tab jumps to the first, ← on the
first to the last. Here the ends are hard stops (→ on the last tab and ← on the
first do nothing), optionally with a callback for ← at the first tab (the
right-pane bar uses it to exit to the sandbox list).

Installed per instance (action dispatch uses getattr, so an instance attribute
overrides the class action).
"""
from __future__ import annotations

from textual.widgets import Tab, Tabs


def install_no_wrap(tabs: Tabs, on_first_left=None) -> None:
    cls = type(tabs)
    orig_next, orig_prev = cls.action_next_tab, cls.action_previous_tab

    def _visible() -> list[Tab]:
        return [t for t in tabs.query(Tab) if t.display and not t.disabled]

    def next_tab() -> None:
        ts = _visible()
        if ts and tabs.active_tab is ts[-1]:
            return  # last tab: stop
        orig_next(tabs)

    def previous_tab() -> None:
        ts = _visible()
        if ts and tabs.active_tab is ts[0]:
            if on_first_left is not None:
                on_first_left()
            return  # first tab: stop (or the callback)
        orig_prev(tabs)

    tabs.action_next_tab = next_tab
    tabs.action_previous_tab = previous_tab
