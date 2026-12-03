"""Multi-column sort engine for table/tree views.

The engine holds an ordered list of :class:`SortKey` — the first is the primary
sort key, subsequent ones are tie-breakers (true multi-column sort).

* :meth:`SortEngine.click` mimics single-column table sort: clicking a column
  replaces the sort with that one column, toggling direction if it was already
  the sole key.
* :meth:`SortEngine.add` is the multi-column path (shift-click): it promotes a
  column to the front and toggles its direction, keeping the previous keys as
  secondary tie-breakers.

Descending columns are sorted correctly alongside ascending ones via the
:class:`_Reverse` wrapper, so :meth:`key` always returns a plain tuple usable
with ``sorted(..., key=engine.key)``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Generic, TypeVar

T = TypeVar("T")


@dataclass
class SortKey:
    """One column in a multi-column sort."""
    column: str
    descending: bool = False


class _Reverse:
    """Wrap a value so natural comparisons reverse — lets a descending column
    participate in a single ``sorted`` tuple key alongside ascending ones."""
    __slots__ = ("v",)

    def __init__(self, v: object) -> None:
        self.v = v

    def __lt__(self, other: "_Reverse") -> bool:
        return self.v > other.v

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _Reverse) and self.v == other.v


@dataclass
class SortEngine(Generic[T]):
    """Sorts a list of items by one or more columns.

    ``extractors`` maps a column name to a callable ``item -> comparable``.
    The engine's ``keys`` list is ordered primary-first; callers may mutate it
    directly for advanced cases (e.g. restoring a saved sort).
    """
    extractors: dict[str, Callable[[T], object]]
    keys: list[SortKey] = field(default_factory=list)

    # ---- mutations ----
    def click(self, column: str) -> None:
        """Single-column sort (a plain header click). If `column` is already the
        sole sort key, toggle its direction; otherwise replace the sort with
        this one column, ascending."""
        if len(self.keys) == 1 and self.keys[0].column == column:
            self.keys[0].descending = not self.keys[0].descending
        else:
            self.keys = [SortKey(column, False)]

    def add(self, column: str) -> None:
        """Multi-column sort (shift-click). Promote `column` to the primary key;
        if it was already in the sort, toggle its direction, otherwise insert it
        ascending at the front. Existing keys are kept as tie-breakers."""
        existing = next((k for k in self.keys if k.column == column), None)
        if existing is not None:
            self.keys.remove(existing)
            existing.descending = not existing.descending
            self.keys.insert(0, existing)
        else:
            self.keys.insert(0, SortKey(column, False))

    def cycle(self, column: str) -> None:
        """Multi-column toggle used by the sort popup / modifier-click:
        off → asc (appended as the lowest priority) → desc → off."""
        existing = next((k for k in self.keys if k.column == column), None)
        if existing is None:
            self.keys.append(SortKey(column, False))
        elif not existing.descending:
            existing.descending = True
        else:
            self.keys.remove(existing)

    def move(self, column: str, delta: int) -> None:
        """Change a sort column's priority (delta -1 = higher, +1 = lower)."""
        idx = next((i for i, k in enumerate(self.keys) if k.column == column), None)
        if idx is None:
            return
        new = max(0, min(len(self.keys) - 1, idx + delta))
        if new != idx:
            self.keys.insert(new, self.keys.pop(idx))

    def priority(self, column: str) -> int | None:
        """1-based priority of `column`, or None if not sorted on."""
        for i, k in enumerate(self.keys):
            if k.column == column:
                return i + 1
        return None

    def indicator(self, column: str) -> str:
        """Header suffix: ' ▲' / ' ▼', plus the priority number when sorting
        on more than one column (e.g. ' ▲1', ' ▼2'). '' if not sorted."""
        k = next((k for k in self.keys if k.column == column), None)
        if k is None:
            return ""
        arrow = "▼" if k.descending else "▲"
        return f" {arrow}{self.priority(column)}" if len(self.keys) > 1 else f" {arrow}"

    def remove(self, column: str) -> None:
        """Drop a column from the sort entirely."""
        self.keys = [k for k in self.keys if k.column != column]

    def clear(self) -> None:
        self.keys = []

    # ---- queries ----
    @property
    def primary(self) -> SortKey | None:
        return self.keys[0] if self.keys else None

    def direction(self, column: str) -> str | None:
        """'asc' / 'desc' if `column` is in the sort, else None."""
        k = next((k for k in self.keys if k.column == column), None)
        if k is None:
            return None
        return "desc" if k.descending else "asc"

    # ---- apply ----
    def key(self, item: T) -> tuple:
        """Comparison tuple for ``sorted(key=...)``. Empty tuple when no sort is
        active, so the input order is preserved (stable)."""
        if not self.keys:
            return ()
        out: list[object] = []
        for k in self.keys:
            v = self.extractors[k.column](item)
            out.append(_Reverse(v) if k.descending else v)
        return tuple(out)

    def sort(self, items: list[T]) -> list[T]:
        return sorted(items, key=self.key)


def apply_header_labels(table, engine: SortEngine, columns: list[str]) -> None:
    """Show the sort direction (+ priority when multi-column) in a DataTable's
    column headers, e.g. 'ENTRY ▲1'  'PORTS ▼2'."""
    from rich.text import Text
    changed = False
    for col in columns:
        c = table.columns.get(col)
        if c is None:
            continue
        label = col + engine.indicator(col)
        if str(c.label) != label:
            c.label = Text(label)
            changed = True
    if changed:
        table._require_update_dimensions = True
        table.refresh()


def header_click(engine: SortEngine, column: str, modifier: bool) -> None:
    """Header click: plain = single-column sort (toggle asc/desc);
    shift/ctrl-click = add/cycle the column as a lower-priority sort key."""
    if modifier:
        engine.cycle(column)
    else:
        engine.click(column)
