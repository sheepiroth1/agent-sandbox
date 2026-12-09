"""Build & Images top tab: image inventory as the layering tree + builds."""
from __future__ import annotations

import asyncio

from rich.markup import escape
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import DataTable, RichLog, Static

from .. import theme
from ..controllers import images as imgc
from ..widgets.filter_bar import FilterBar
from ..widgets.form import ActionPanel, ErrorPanel
from ..widgets.navigable_table import NavigableDataTable
from ..widgets.popup import Popup


class BuildLogScreen(Popup):
    """Streams one or more builds in sequence (one job per argv; "rebuild all
    stale" = many). A failed job is reported in the error panel (exit code +
    the last output line). Action panel: ``esc:cancel build`` while running,
    ``space/enter/esc:close`` once done. ``done_hint``: shown after success
    (e.g. restart the gateway to use its new image)."""

    FIELD_NAV = False  # ↑/↓ scroll the log
    DEFAULT_CSS = """
    BuildLogScreen .popup-box { width: 100; height: 80%; }
    BuildLogScreen #bl-log { height: 1fr; border: none; }
    BuildLogScreen #bl-status { height: auto; margin-top: 1; }
    """

    def __init__(self, jobs: list[list[str]], title: str = "build", done_hint: str = "") -> None:
        super().__init__()
        self._done_hint = done_hint
        self._jobs = jobs
        self._title = title
        self._proc: asyncio.subprocess.Process | None = None
        self._abort = False
        self._done = False

    def compose(self) -> ComposeResult:
        with Vertical(classes="popup-box") as v:
            v.border_title = self._title
            yield RichLog(id="bl-log", wrap=True, markup=False)
            yield Static("", id="bl-status")
            yield ErrorPanel(id="bl-error")
            yield ActionPanel(("esc", "cancel build"), id="bl-actions")

    def _write(self, msg: str) -> None:
        try:
            self.query_one("#bl-log", RichLog).write(msg)
        except Exception:
            pass

    def _status(self, msg: str) -> None:
        self.query_one("#bl-status", Static).update(msg)

    def on_mount(self) -> None:
        self.run_worker(self._stream_all(), exclusive=True)

    async def _stream_all(self) -> None:
        total = len(self._jobs)
        failures: list[str] = []
        for i, argv in enumerate(self._jobs, 1):
            if self._abort:
                break
            self._status(f"building {i} of {total}…")
            self._write(f"$ {' '.join(argv)}")
            last = ""
            try:
                proc = await asyncio.create_subprocess_exec(
                    *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
            except Exception as e:
                failures.append(f"job {i} couldn't start: {e}")
                continue
            self._proc = proc
            assert proc.stdout is not None
            try:
                async for line in proc.stdout:
                    if self._abort:
                        break
                    text = line.decode(errors="replace").rstrip()
                    if text.strip():
                        last = text.strip()
                    self._write(text)
            except Exception as e:
                failures.append(f"job {i}: output stream error: {e}")
            if self._abort:
                try:
                    proc.terminate()
                except Exception:
                    pass
            await proc.wait()
            self._proc = None
            if proc.returncode != 0 and not self._abort:
                failures.append(f"job {i} of {total} failed (exit {proc.returncode})"
                                + (f": {last}" if last else ""))
        self._done = True
        if self._abort:
            self._status("cancelled — remaining jobs skipped")
        elif failures:
            self._status(f"finished with {len(failures)} failure(s)")
            self.query_one(ErrorPanel).show("\n".join(failures))
        else:
            self._status(f"[{theme.c('success')}]done — {total} build(s) succeeded[/]"
                         + (f"\n{self._done_hint}" if self._done_hint else ""))
        self.query_one("#bl-actions", ActionPanel).set_pairs(("space/enter/esc", "close"))
        try:
            self.app.query_one(BuildImagesScreen).refresh_table()
        except Exception:
            pass

    def submit(self) -> None:
        if self._done:           # enter: close once finished
            self.dismiss()

    def on_key(self, event) -> None:
        if event.key == "space" and self._done:
            event.stop()
            self.dismiss()
            return
        super().on_key(event)

    def on_escape(self) -> None:
        # Running: cancel the build (and skip the remaining jobs). Done: close.
        if not self._done:
            self._abort = True
            proc = self._proc
            if proc is not None and proc.returncode is None:
                try:
                    proc.terminate()
                except Exception:
                    pass
        self.dismiss()


class ConfirmScreen(Popup):
    """Yes/no confirmation, optionally listing affected items (e.g. the child
    images a rebuild invalidates)."""

    FIELD_NAV = False
    DEFAULT_CSS = """
    ConfirmScreen .popup-box { width: 76; border: round $warning; }
    ConfirmScreen .c-header { margin-bottom: 1; }
    ConfirmScreen .c-list { margin-bottom: 1; color: $text-muted; }
    ConfirmScreen .c-footer { margin-bottom: 1; color: $text-muted; }
    """

    def __init__(self, title: str, affected: list[str], on_confirm,
                 header: str = "This affects these child images:",
                 footer: str = "They will be marked stale until rebuilt.",
                 on_cancel=None) -> None:
        super().__init__()
        self._title = title
        self._affected = affected
        self._on_confirm = on_confirm
        self._on_cancel = on_cancel  # n or esc
        self._header = header
        self._footer = footer

    def compose(self) -> ComposeResult:
        with Vertical(classes="popup-box") as v:
            v.border_title = self._title
            if self._header:
                yield Static(escape(self._header), classes="c-header")
            if self._affected:
                yield Static("\n".join(f"  {escape(a)}" for a in self._affected), classes="c-list")
            if self._footer and self._affected:
                yield Static(escape(self._footer), classes="c-footer")
            yield ActionPanel(("y", "yes"), ("n", "no"))

    def on_key(self, event) -> None:
        if event.key == "y":
            event.stop()
            self.dismiss()
            self._on_confirm()
        elif event.key == "n":
            event.stop()
            self.on_escape()

    def on_escape(self) -> None:
        self.dismiss()
        if self._on_cancel is not None:
            self._on_cancel()


def _order_for_queue(refs: list[str]) -> list[str]:
    """Dependency order: sandbox-base -> harness (:latest) -> project images."""
    return sorted(refs, key=lambda r: (
        0 if "sandbox-base" in r else 1 if r.endswith(":latest") else 2,
        r,
    ))


class BuildImagesScreen(Vertical):
    DEFAULT_CSS = "BuildImagesScreen { padding: 0 1; }"

    BINDINGS = [
        ("b", "build", "build"),
        ("r", "rebuild", "rebuild"),
        ("a", "rebuild_tree", "rebuild this and all children"),
        ("R", "rebuild_all_stale", "rebuild all stale"),
        ("l", "view_log", "view log"),
        ("p", "app.image_prune", "prune"),
    ]

    # (key, kind, base_width[, weight]) — IMAGE fills the screen.
    _COL_SPECS = [
        ("IMAGE", "dynamic", 42, 1),
        ("STATE", "fixed", 8),
        ("SIZE", "fixed", 10),
        ("BUILT", "fixed", 14),
        ("SECTION", "fixed", 10),
    ]

    def compose(self) -> ComposeResult:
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

    def refresh_view(self) -> str:
        """F5 (App.action_refresh)."""
        self.refresh_table()
        return "images"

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

    def _visible(self) -> list[tuple]:
        """[(row, connector_prefix, continuation_prefix)] in tree order."""
        rows = getattr(self, "_rows", [])
        pairs = imgc.tree_order(rows)
        needle = getattr(self, "_needle", "")
        prefixed = _tree_prefixes(pairs)
        if needle:
            prefixed = [x for x in prefixed if needle in x[0].name.lower()]
        return prefixed

    def _visible_rows(self) -> list:
        return [r for r, _, _ in self._visible()]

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
        for r, pre, cont in visible:
            # Parent-child links drawn with box characters; long refs wrap and
            # continuation lines keep the tree guide.
            lines = wrap_lines(r.name, max(img_w - len(pre), 8))
            name = "\n".join((pre if i == 0 else cont) + ln for i, ln in enumerate(lines))
            name = escape(name)
            state = (
                f"[{theme.c('success')}]current[/]" if r.state == "current"
                else f"[{theme.c('error')}]stale[/]" if r.state == "stale"
                else f"[{theme.c('error')}]missing[/]"
            )
            table.add_row(name, state, r.size, r.built, r.section, height=len(lines))
        if cur is not None and table.row_count:
            # Same position after a prune / rebuild, or the last row.
            table.move_cursor(row=min(cur, table.row_count - 1))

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
            self.app.show_banner(
                f"{escape(ref)} isn't built from here — no project folder under "
                f"{imgc.REPO_ROOT / 'image_build' / 'project_layer'} produces it.")
            return
        hint = ("A running gateway keeps the old image until it restarts: g, then r."
                if ref == imgc.GATEWAY else "")
        self.app.push_screen(BuildLogScreen([argv], title=f"{'rebuild' if rebuild else 'build'} — {ref}",
                                            done_hint=hint))

    def action_build(self) -> None:
        row = self._selected()
        if not row:
            self.app.show_banner("No image selected.")
            return
        self._confirm_build(row.name, rebuild=False)

    def action_rebuild(self) -> None:
        row = self._selected()
        if not row:
            self.app.show_banner("No image selected.")
            return
        self._confirm_build(row.name, rebuild=True)

    def _confirm_build(self, ref: str, rebuild: bool) -> None:
        """Every build / rebuild asks once, then runs:
        - the egress gateway: a warning (every sandbox's traffic goes through it);
        - an image other images are built on: the list of those (they become stale);
        - any other image (e.g. a per-project image): a plain confirmation."""
        verb = "rebuild" if rebuild else "build"
        go = lambda: self._run_build(ref, rebuild)  # noqa: E731
        if ref == imgc.GATEWAY:
            self.app.push_screen(ConfirmScreen(
                f"{verb} egress gateway", [], go,
                header=f"{verb.capitalize()} the egress gateway image? A running gateway "
                       "keeps the old image until it restarts (g, then r).", footer=""))
            return

        # The affected-children lookup queries podman — do it off the UI loop.
        def done(affected):
            if affected:
                self.app.push_screen(ConfirmScreen(f"{verb} {ref}", affected, go))
            else:
                how = " without the build cache" if rebuild else ""
                self.app.push_screen(ConfirmScreen(
                    f"{verb} image", [ref], go,
                    header=f"{verb.capitalize()} this image{how}?", footer=""))
        self.app.run_bg(lambda: imgc.cascade_affected(ref), done)

    def action_rebuild_tree(self) -> None:
        """a: rebuild the selected image, then every image built on it
        (harness images, then their project images), in dependency order."""
        row = self._selected()
        if not row:
            self.app.show_banner("No image selected.")
            return
        ref = row.name

        def done(affected):
            ordered = [ref] + [r for r in _order_for_queue(affected or []) if r != ref]
            self.app.push_screen(ConfirmScreen(
                f"rebuild {ref} and its children",
                ordered,
                lambda: self._rebuild_all(ordered, title=f"rebuild tree - {ref}"),
                header="These images will be rebuilt, in order:",
                footer="Each builds in sequence; esc cancels the remainder.",
            ))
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

    def _rebuild_all(self, refs: list[str], title: str = "rebuild all stale") -> None:
        jobs: list[list[str]] = []
        skipped: list[str] = []
        for ref in refs:
            argv = imgc.build_argv(ref, rebuild=True)
            if argv is None:
                skipped.append(ref)
            else:
                jobs.append(argv)
        if not jobs:
            self.app.show_banner("None of these images can be rebuilt from here.")
            return
        if skipped:
            self.app.show_banner(f"Skipped (not built from here): {escape(', '.join(skipped))}")
        self.app.push_screen(BuildLogScreen(jobs, title=title))

    def action_view_log(self) -> None:
        self.app.notify("run a build (b/r/R) to open the log", severity="information")


def _tree_prefixes(pairs: list[tuple]) -> list[tuple]:
    """[(row, depth)] in tree order -> [(row, prefix, continuation)] with box
    characters:  ├─ child   └─ last child   │  guide for an ancestor that
    has more children below."""
    out = []
    n = len(pairs)
    for i, (r, d) in enumerate(pairs):
        if d == 0:
            out.append((r, "", ""))
            continue

        def has_next_sibling(level: int, start: int) -> bool:
            for j in range(start + 1, n):
                dj = pairs[j][1]
                if dj < level:
                    return False
                if dj == level:
                    return True
            return False

        guides = ""
        for level in range(1, d):
            # the ancestor at `level` for row i: last row before i with depth == level
            anc = max(j for j in range(i) if pairs[j][1] == level)
            guides += "│  " if has_next_sibling(level, anc) else "   "
        last = not has_next_sibling(d, i)
        out.append((r, guides + ("└─ " if last else "├─ "),
                    guides + ("   " if last else "│  ")))
    return out
