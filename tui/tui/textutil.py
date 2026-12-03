"""Text-wrapping helpers for DataTable cells.

DataTable does not auto-grow row height for `\\n`; the caller must pass
``height=`` to ``add_row``. These helpers wrap a cell's text to a column width
and report the line count so the row height can be set, preventing truncation.
"""
from __future__ import annotations

import textwrap


def wrap_lines(text: str, width: int) -> list[str]:
    """Wrap ``text`` to ``width`` columns; returns the list of lines."""
    if not text:
        return [""]
    lines = textwrap.wrap(str(text), width=width,
                          break_long_words=True, break_on_hyphens=True)
    return lines if lines else [""]


def wrap_cell(text: str, width: int) -> str:
    """Wrap ``text`` to ``width`` columns, joined with ``\\n``."""
    return "\n".join(wrap_lines(text, width))


def line_count(text: str, width: int) -> int:
    """Number of lines ``text`` occupies at ``width`` (>= 1)."""
    return len(wrap_lines(text, width))
