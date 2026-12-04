"""Multi-column sort engine for the rules tables.

Model: **every column always takes part**, in priority order, each ascending or
descending (default ascending). There is no "off" state — the first column is
the primary sort, the rest are tie-breakers in order. So:

* :meth:`toggle` flips a column's direction (asc <-> desc) without moving it;
* :meth:`move` changes its priority (used by shift+up/down in the sort popup);
* :meth:`promote` is a header click: make the column primary (ascending), or
  flip its direction if it already is;
* :meth:`reset` restores the default order (all ascending).

Descending columns sort correctly next to ascending ones via :class:`_Reverse`,
so :meth:`key` is a plain tuple usable with ``sorted(..., key=engine.key)``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Generic, TypeVar

T = TypeVar("T")


@dataclass
class SortKey:
    column: str
    descending: bool = False


class _Reverse:
    """Reverses natural comparisons (lets a descending column sit in one
    ``sorted`` tuple key alongside ascending ones)."""
    __slots__ = ("v",)

    def __init__(self, v: object) -> None:
        self.v = v

    def __lt__(self, other: "_Reverse") -> bool:
        return self.v > other.v

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _Reverse) and self.v == other.v


@dataclass
class SortEngine(Generic[T]):
    """``extractors``: column -> (item -> comparable), in the DEFAULT priority
    order. All columns are always sorted on."""
    extractors: dict[str, Callable[[T], object]]
    keys: list[SortKey] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.keys:
            self.reset()

    @property
    def columns(self) -> list[str]:
        return [k.column for k in self.keys]

    # ---- mutations ----
    def reset(self) -> None:
        self.keys = [SortKey(c) for c in self.extractors]

    def _get(self, column: str) -> SortKey:
        return next(k for k in self.keys if k.column == column)

    def toggle(self, column: str) -> None:
        k = self._get(column)
        k.descending = not k.descending

    def move(self, column: str, delta: int) -> None:
        """delta -1 = higher priority, +1 = lower."""
        idx = self.columns.index(column)
        new = max(0, min(len(self.keys) - 1, idx + delta))
        if new != idx:
            self.keys.insert(new, self.keys.pop(idx))

    def promote(self, column: str) -> None:
        """Header click: primary ascending, or flip if already primary."""
        if self.keys and self.keys[0].column == column:
            self.keys[0].descending = not self.keys[0].descending
        else:
            k = self._get(column)
            self.keys.remove(k)
            k.descending = False
            self.keys.insert(0, k)

    # ---- queries ----
    def priority(self, column: str) -> int:
        return self.columns.index(column) + 1

    def direction(self, column: str) -> str:
        return "desc" if self._get(column).descending else "asc"

    def indicator(self, column: str) -> str:
        """Header suffix, e.g. ' ▲1' / ' ▼2'."""
        arrow = "▼" if self._get(column).descending else "▲"
        return f" {arrow}{self.priority(column)}"

    # ---- apply ----
    def key(self, item: T) -> tuple:
        return tuple(_Reverse(v) if k.descending else v
                     for k in self.keys
                     for v in (self.extractors[k.column](item),))

    def sort(self, items: list[T]) -> list[T]:
        return sorted(items, key=self.key)


def apply_header_labels(table, engine: SortEngine, columns: list[str]) -> None:
    """Show direction + priority in a DataTable's column headers."""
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
