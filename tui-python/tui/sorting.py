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
