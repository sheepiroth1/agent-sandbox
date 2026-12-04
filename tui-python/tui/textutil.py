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


def fit_columns(table, container_width: int, specs) -> None:
    """Set dynamic column widths so the table fills ``container_width``.

    ``specs`` is a list of ``(key, kind, base_width[, weight])`` where kind is
    ``"fixed"`` or ``"dynamic"``. Fixed columns keep their base width; dynamic
    columns share the remaining space, split by weight (default 1). Each
    column's render width is ``width + 2``, so the budget accounts for that.
    """
    n = len(specs)
    fixed = sum(s[2] for s in specs if s[1] == "fixed")
    dyn = [s for s in specs if s[1] == "dynamic"]
    if not dyn:
        return
    budget = container_width - 2 * n - 2
    if budget < 1:
        budget = 1
    dyn_budget = max(budget - fixed, len(dyn) * 6)
    total_weight = sum((s[3] if len(s) > 3 else 1) for s in dyn) or 1
    for s in dyn:
        w = max(int(dyn_budget * (s[3] if len(s) > 3 else 1) / total_weight), 6)
        try:
            col = table.columns.get(s[0])
            if col is not None:
                col.width = w
        except Exception:
            pass


def wrap_ports(text: str, width: int) -> str:
    """Wrap a port spec (``80,443,8000-8100``) to ``width``, breaking after
    commas so a port or range is never split (unless it alone is too wide)."""
    if not text or len(text) <= width:
        return text or ""
    parts = text.split(",")
    lines: list[str] = []
    cur = ""
    for i, p in enumerate(parts):
        piece = p + ("," if i < len(parts) - 1 else "")
        if cur and len(cur) + len(piece) > width:
            lines.append(cur)
            cur = ""
        cur += piece
    if cur:
        lines.append(cur)
    out: list[str] = []
    for ln in lines:
        out.extend(wrap_lines(ln, width) if len(ln) > width else [ln])
    return "\n".join(out)
