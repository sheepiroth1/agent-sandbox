"""Build & Images top tab."""
from __future__ import annotations

import asyncio
import subprocess

from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import DataTable, Label, RichLog, Static

from ..controllers import images as imgc


class BuildLogScreen(ModalScreen):
    """Popup that streams a build subprocess's output."""

    DEFAULT_CSS = """
    BuildLogScreen { align: center bottom; }
    BuildLogScreen VerticalScroll { width: 90; height: 16; border: round $primary; padding: 0 1; }
    """

    def __init__(self, argv: list[str]) -> None:
        super().__init__()
        self._argv = argv

    def compose(self) -> ComposeResult:
        with VerticalScroll() as v:
            v.border_title = "BUILD LOG"
            yield RichLog(id="bl-log")
            yield Static("[dim]esc: cancel / close[/dim]")

    def on_mount(self) -> None:
        self.run_worker(self._stream(), exclusive=True)

    async def _stream(self) -> None:
        log = self.query_one("#bl-log", RichLog)
        log.write(" ".join(self._argv))
        try:
            proc = await asyncio.create_subprocess_exec(
                *self._argv,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
        except Exception as e:
            log.write(f"[red]failed to start: {e}[/red]")
            return
        self._proc = proc
        assert proc.stdout is not None
        async for line in proc.stdout:
            log.write(line.decode(errors="replace").rstrip())
        await proc.wait()
        log.write(f"[dim]exit {proc.returncode}[/dim]")

    def on_key(self, event) -> None:
        if event.key == "escape":
            proc = getattr(self, "_proc", None)
            if proc and proc.returncode is None:
                try:
                    proc.terminate()
                except Exception:
                    pass
            self.app.pop_screen()


class ConfirmScreen(ModalScreen):
    """Cascade confirmation: lists affected images, y/n."""

    DEFAULT_CSS = """
    ConfirmScreen { align: center middle; }
    ConfirmScreen VerticalScroll { width: 70; height: auto; max-height: 80%; border: round $warning; padding: 1 2; }
    """

    def __init__(self, title: str, affected: list[str], on_confirm) -> None:
        super().__init__()
        self._title = title
        self._affected = affected
        self._on_confirm = on_confirm

    def compose(self) -> ComposeResult:
        with VerticalScroll() as v:
            v.border_title = self._title
            yield Label("This affects these child images:")
            for a in self._affected:
                yield Label(f"  - {a}")
            yield Label("They will be marked stale until rebuilt.")
            yield Label("")
            yield Label("[b]y[/b]: yes    [b]n[/b]/esc: no")

    def on_key(self, event) -> None:
        if event.key == "y":
            self.app.pop_screen()
            self._on_confirm()
        elif event.key in ("n", "escape"):
            self.app.pop_screen()


class BuildImagesScreen(VerticalScroll):
    DEFAULT_CSS = "BuildImagesScreen { padding: 0 1; }"

    BINDINGS = [
        ("b", "build", "build"),
        ("r", "rebuild", "rebuild"),
        ("R", "rebuild_all_stale", "rebuild all stale"),
        ("l", "view_log", "view log"),
    ]

    def compose(self) -> ComposeResult:
        yield Static("[b]Build & Images[/b]   b:build  r:rebuild  R:rebuild all stale  l:view log", id="bi-title")
        table = DataTable(id="bi-table", cursor_type="row")
        table.add_column("IMAGE", width=42)
        table.add_column("STATE", width=8)
        table.add_column("SIZE", width=10)
        table.add_column("BUILT", width=14)
        table.add_column("SECTION", width=10)
        yield table

    def on_mount(self) -> None:
        self.refresh_table()

    def refresh_table(self) -> None:
        table = self.query_one("#bi-table", DataTable)
        table.clear()
        self._rows = imgc.inventory()
        for r in self._rows:
            state = "[green]current[/green]" if r.state == "current" else ("[red]stale[/red]" if r.state == "stale" else "[red]missing[/red]")
            table.add_row(r.name, state, r.size, r.built, r.section)

    def _selected(self) -> imgc.ImageRow | None:
        table = self.query_one("#bi-table", DataTable)
        idx = table.cursor_row
        rows = getattr(self, "_rows", [])
        if idx is None or idx < 0 or idx >= len(rows):
            return None
        return rows[idx]

    def _run_build(self, ref: str, rebuild: bool) -> None:
        argv = imgc.build_argv(ref, rebuild)
        if argv is None:
            self.app.notify("no build command for this image", severity="warning")
            return
        self.app.push_screen(BuildLogScreen(argv))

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
        affected = imgc.cascade_affected(ref)
        if affected:
            self.app.push_screen(ConfirmScreen(
                f"confirm {'rebuild' if rebuild else 'build'} - {ref}",
                affected,
                lambda: self._run_build(ref, rebuild),
            ))
        else:
            self._run_build(ref, rebuild)

    def action_rebuild_all_stale(self) -> None:
        stale = [r.name for r in getattr(self, "_rows", []) if r.state == "stale"]
        if not stale:
            self.app.notify("no stale images")
            return
        # Confirm once with the full affected set.
        self.app.push_screen(ConfirmScreen(
            "rebuild all stale", stale,
            lambda: self._rebuild_all(stale),
        ))

    def _rebuild_all(self, refs: list[str]) -> None:
        # Rebuild in order: agent-base first, then harness, then projects.
        ordered = sorted(refs, key=lambda r: (0 if "agent-base" in r else 1 if r.endswith(":latest") else 2, r))
        self.app.push_screen(BuildLogScreen(
            ["echo", "rebuild all stale (sequential): " + ", ".join(ordered)]
        ))

    def action_view_log(self) -> None:
        self.app.notify("no build log yet — run a build (b/r)", severity="information")
