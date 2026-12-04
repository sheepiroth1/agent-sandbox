"""Build & Images top tab."""
from __future__ import annotations

import asyncio
import subprocess

from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import DataTable, Label, RichLog, Static

from ..controllers import images as imgc
from ..widgets.navigable_table import NavigableDataTable
from ..widgets.filter_bar import FilterBar
from ..widgets.popup import Popup


class BuildLogScreen(Popup):
    """Popup that streams one or more build subprocesses in sequence.

    Pass a list of jobs (each an argv). Single build -> one job. "rebuild all
    stale" -> many jobs, run in order. `esc` terminates the current build and
    skips the rest, then closes the popup.
    """

    DEFAULT_CSS = """
    BuildLogScreen { align: center bottom; }
    BuildLogScreen VerticalScroll { width: 90; height: 18; border: round cyan; padding: 0 1; }
    """

    def __init__(self, jobs: list[list[str]], title: str = "BUILD LOG") -> None:
        super().__init__()
        self._jobs = jobs
        self._title = title
        self._proc: asyncio.subprocess.Process | None = None
        self._abort = False

    def compose(self) -> ComposeResult:
        with VerticalScroll() as v:
            v.border_title = self._title
            yield RichLog(id="bl-log")
            yield Static("[dim]esc: cancel / close[/dim]")

    def _write(self, msg: str) -> None:
        try:
            self.query_one("#bl-log", RichLog).write(msg)
        except Exception:
            pass

    def on_mount(self) -> None:
        self.run_worker(self._stream_all(), exclusive=True)

    async def _stream_all(self) -> None:
        total = len(self._jobs)
        for i, argv in enumerate(self._jobs, 1):
            if self._abort:
                self._write("[yellow]cancelled — remaining jobs skipped[/yellow]")
                break
            self._write(f"[b]job {i}/{total}[/b]: " + " ".join(argv))
            try:
                proc = await asyncio.create_subprocess_exec(
                    *argv,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                )
            except Exception as e:
                self._write(f"[red]failed to start: {e}[/red]")
                continue
            self._proc = proc
            assert proc.stdout is not None
            try:
                async for line in proc.stdout:
                    if self._abort:
                        break
                    self._write(line.decode(errors="replace").rstrip())
            except Exception as e:
                self._write(f"[red]stream error: {e}[/red]")
            if self._abort:
                try:
                    proc.terminate()
                except Exception:
                    pass
            await proc.wait()
            if proc.returncode == 0:
                self._write("[dim]ok[/dim]")
            else:
                self._write(f"[red]exit {proc.returncode}[/red]")
            self._proc = None
            if self._abort:
                self._write("[yellow]cancelled — remaining jobs skipped[/yellow]")
                break
        self._write("[dim]done[/dim]")
        try:
            self.app.query_one(BuildImagesScreen).refresh_table()
        except Exception:
            pass

    FIELD_NAV = False  # ↑/↓ scroll the log

    def on_escape(self) -> None:
        # Cancel the running build (and skip the remaining jobs), then close.
        self._abort = True
        proc = self._proc
        if proc is not None and proc.returncode is None:
            try:
                proc.terminate()
            except Exception:
                pass
        self.dismiss()


class ConfirmScreen(Popup):
    """Cascade confirmation: lists affected images, y/n."""

    DEFAULT_CSS = """
    ConfirmScreen { align: center middle; }
    ConfirmScreen VerticalScroll { width: 70; height: auto; max-height: 80%; border: round yellow; padding: 1 2; }
    """

    def __init__(self, title: str, affected: list[str], on_confirm,
                 header: str = "This affects these child images:",
                 footer: str = "They will be marked stale until rebuilt.") -> None:
        super().__init__()
        self._title = title
        self._affected = affected
        self._on_confirm = on_confirm
        self._header = header
        self._footer = footer

    def compose(self) -> ComposeResult:
        with VerticalScroll() as v:
            v.border_title = self._title
            yield Label(self._header)
            for a in self._affected:
                yield Label(f"  - {a}")
            if self._footer:
                yield Label(self._footer)
            yield Label("")
            yield Label("[b]y[/b]: yes    [b]n[/b]/esc: no")

    FIELD_NAV = False

    def on_key(self, event) -> None:
        if event.key == "y":
            self.dismiss()
            self._on_confirm()
        elif event.key == "n":
            self.dismiss()


def _order_for_queue(refs: list[str]) -> list[str]:
    """Dependency order: sandbox-base -> harness (:latest) -> project images."""
    return sorted(refs, key=lambda r: (
        0 if "sandbox-base" in r else 1 if r.endswith(":latest") else 2,
        r,
    ))


class BuildImagesScreen(VerticalScroll):
    DEFAULT_CSS = "BuildImagesScreen { padding: 0 1; }"

    BINDINGS = [
        ("b", "build", "build"),
        ("r", "rebuild", "rebuild"),
        ("R", "rebuild_all_stale", "rebuild all stale"),
        ("l", "view_log", "view log"),
        ("t", "toggle_tree", "tree/flat"),
        ("p", "app.image_prune", "prune"),
    ]
    _INDENT = 2  # columns per tree level

    # (key, kind, base_width[, weight]) — IMAGE fills the screen.
    _COL_SPECS = [
        ("IMAGE", "dynamic", 42, 1),
        ("STATE", "fixed", 8),
        ("SIZE", "fixed", 10),
        ("BUILT", "fixed", 14),
        ("SECTION", "fixed", 10),
    ]

    def compose(self) -> ComposeResult:
        yield Static("[b]Build & Images[/b]", id="bi-title")
        table = NavigableDataTable(id="bi-table", cursor_type="row")
        table.add_column("IMAGE", width=42, key="IMAGE")
        table.add_column("STATE", width=8, key="STATE")
        table.add_column("SIZE", width=10, key="SIZE")
        table.add_column("BUILT", width=14, key="BUILT")
        table.add_column("SECTION", width=10, key="SECTION")
        yield FilterBar(noun="images", id="bi-filter")
        yield table

    def on_mount(self) -> None:
        self.refresh_table()
        self._fit_columns()
        # UP/LEFT/RIGHT at an edge return focus to the top tab bar.
        try:
            t = self.query_one("#bi-table", NavigableDataTable)
            t.on_up = lambda: self.app._focus_top_tabs()
            t.on_left = lambda: self.app._focus_top_tabs()
            t.on_right = lambda: self.app._focus_top_tabs()
        except Exception:
            pass

    def _fit_columns(self) -> None:
        from ..textutil import fit_columns
        try:
            t = self.query_one("#bi-table", NavigableDataTable)
        except Exception:
            return
        w = t.size.width or self.size.width
        if not w:
            return
        if w == getattr(self, "_fit_w", None):
            return  # width unchanged (e.g. tab shown/hidden) — nothing to refit
        self._fit_w = w
        fit_columns(t, w, self._COL_SPECS)
        self._render_rows()

    def on_resize(self, event) -> None:
        self._fit_columns()

    def refresh_table(self) -> None:
        """Reload the image inventory off the UI thread (podman is slow), then
        render. Resizes/tab switches only re-render the cached rows."""
        self.run_worker(self._load_worker(), exclusive=True, group="bi-load")

    async def _load_worker(self) -> None:
        loop = asyncio.get_running_loop()
        rows = await loop.run_in_executor(None, imgc.inventory)
        self._rows = rows
        self._render_rows()

    def filter(self, needle: str) -> None:
        """`/` search: show images whose name contains needle."""
        self._needle = needle.lower()
        self._render_rows()
        self.query_one("#bi-table", DataTable).focus()

    def _tree(self) -> bool:
        return getattr(self, "_tree_view", True)

    def action_toggle_tree(self) -> None:
        """`t`: layering tree (default) <-> flat list."""
        self._tree_view = not self._tree()
        self._render_rows()
        self.app.notify("tree view" if self._tree() else "flat view")

    def _visible(self) -> list[tuple]:
        """[(row, depth)] in display order (tree order + depth, or flat)."""
        rows = getattr(self, "_rows", [])
        pairs = imgc.tree_order(rows) if self._tree() else [(r, 0) for r in rows]
        needle = getattr(self, "_needle", "")
        if needle:
            pairs = [(r, d) for r, d in pairs if needle in r.name.lower()]
        return pairs

    def _visible_rows(self) -> list:
        return [r for r, _ in self._visible()]

    def _render_rows(self) -> None:
        from ..textutil import wrap_lines
        table = self.query_one("#bi-table", DataTable)
        cur = table.cursor_row
        table.clear()
        try:
            img_w = table.columns["IMAGE"].width or 42
        except Exception:
            img_w = 42
        visible = self._visible()
        self.query_one("#bi-filter", FilterBar).show(
            getattr(self, "_needle", ""), len(visible), len(getattr(self, "_rows", [])))
        for r, depth in visible:
            # Children are indented under their parent image; long refs wrap
            # (continuation lines keep the indent) instead of being cut off.
            pad = " " * (self._INDENT * depth)
            lines = wrap_lines(r.name, max(img_w - len(pad), 8))
            name = "\n".join(pad + ln for ln in lines)
            state = (
                "[green]current[/green]" if r.state == "current"
                else "[red]stale[/red]" if r.state == "stale"
                else "[red]missing[/red]"
            )
            table.add_row(name, state, r.size, r.built, r.section, height=len(lines))
        if cur is not None and 0 <= cur < table.row_count:
            table.move_cursor(row=cur)

    def _selected(self) -> imgc.ImageRow | None:
        table = self.query_one("#bi-table", DataTable)
        idx = table.cursor_row
        rows = self._visible_rows()
        if idx is None or idx < 0 or idx >= len(rows):
            return None
        return rows[idx]

    def _run_build(self, ref: str, rebuild: bool) -> None:
        argv = imgc.build_argv(ref, rebuild)
        if argv is None:
            self.app.notify("no build command for this image", severity="warning")
            return
        self.app.push_screen(BuildLogScreen([argv], title=f"{'REBUILD' if rebuild else 'BUILD'} - {ref}"))

    def action_build(self) -> None:
        row = self._selected()
        if not row:
            self.app.notify("no image selected", severity="warning")
            return
        self._with_cascade(row.name, rebuild=False)

    def action_rebuild(self) -> None:
        row = self._selected()
        if not row:
            self.app.notify("no image selected", severity="warning")
            return
        self._with_cascade(row.name, rebuild=True)

    def _with_cascade(self, ref: str, rebuild: bool) -> None:
        # The affected-children lookup queries podman — do it off the UI loop.
        def done(affected):
            if affected:
                self.app.push_screen(ConfirmScreen(
                    f"confirm {'rebuild' if rebuild else 'build'} - {ref}",
                    affected,
                    lambda: self._run_build(ref, rebuild),
                ))
            else:
                self._run_build(ref, rebuild)
        self.app.run_bg(lambda: imgc.cascade_affected(ref), done)

    def action_rebuild_all_stale(self) -> None:
        stale = [r.name for r in getattr(self, "_rows", []) if r.state == "stale"]
        if not stale:
            self.app.notify("no stale images", severity="information")
            return
        ordered = _order_for_queue(stale)
        self.app.push_screen(ConfirmScreen(
            "rebuild all stale",
            ordered,
            lambda: self._rebuild_all(ordered),
            header="These stale images will be rebuilt, in order:",
            footer="Each builds in sequence; esc cancels the remainder.",
        ))

    def _rebuild_all(self, refs: list[str]) -> None:
        jobs: list[list[str]] = []
        skipped: list[str] = []
        for ref in refs:
            argv = imgc.build_argv(ref, rebuild=True)
            if argv is None:
                skipped.append(ref)
            else:
                jobs.append(argv)
        if not jobs:
            self.app.notify("no rebuildable stale images", severity="warning")
            return
        if skipped:
            self.app.notify(f"skipped (no build command): {', '.join(skipped)}", severity="warning")
        self.app.push_screen(BuildLogScreen(jobs, title="REBUILD ALL STALE"))

    def action_view_log(self) -> None:
        self.app.notify("run a build (b/r/R) to open the log", severity="information")
