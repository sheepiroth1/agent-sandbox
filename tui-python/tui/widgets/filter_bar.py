"""One-line filter indicator shown directly above a filtered table.

Hidden while no filter is active. When `/` filters a table it shows the
criterion and the match count right where the user is looking:

     FILTER  "docker"  ·  12 of 196 rules  ·  esc clears  ·  / changes

`esc` on a filtered table clears the filter first (App.action_back); a second
`esc` goes back as usual.
"""
from __future__ import annotations

from rich.markup import escape
from textual.widgets import Static


class FilterBar(Static):
    DEFAULT_CSS = """
    FilterBar {
        display: none; height: 1; padding: 0 1;
        background: $warning 25%; color: $text;
    }
    FilterBar.-active { display: block; }
    """

    def __init__(self, noun: str = "rows", **kwargs) -> None:
        super().__init__("", **kwargs)
        self.noun = noun

    def show(self, needle: str, shown: int, total: int) -> None:
        if not needle:
            self.remove_class("-active")
            self.update("")
            return
        self.add_class("-active")
        self.update(f"[b]FILTER[/b]  \"{escape(needle)}\"  ·  "
                    f"[b]{shown}[/b] of {total} {self.noun}  ·  "
                    f"[dim]esc clears  ·  / changes[/dim]")
