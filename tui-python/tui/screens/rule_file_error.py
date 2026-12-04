"""A rules file the gateway can't load (e.g. edited by hand).

merge_allowlist refuses the whole allowlist when one line is invalid, so the
rules tables can't list anything — including the bad line, so it can't be
selected and deleted. Instead the table shows a sticky red banner naming the
file and line, with ``x`` to delete that line (after a confirm that shows it):

    global_rules/allowed_domains.d/x.conf:2 can't be loaded: Invalid … 192.168.1.1/1
                                                    x:delete that line
"""
from __future__ import annotations

from rich.markup import escape

from ..controllers import allowlist as al


def report(app, fe: al.FileError, target: str, after) -> None:
    """Show the banner `target` (e.g. "#rules-banner") for `fe`; `after` runs
    once the line is deleted (reload)."""
    from .build_images import ConfirmScreen

    def delete():
        def do():
            try:
                al.remove_line_at(fe.path, fe.line, fe.text)
            except ValueError as e:
                app.show_banner(escape(str(e)), error=True, target=target, sticky=True)
                return
            app.notify(f"deleted {fe.short}")
            after()
        app.push_screen(ConfirmScreen(
            "delete broken line", [fe.text],
            on_confirm=do, header=f"Delete line {fe.line} of {fe.short}?", footer=""))

    actions = [("x", "delete that line", delete)] if fe.text else []
    app.show_banner(f"[b]{escape(fe.short)}[/b] can't be loaded: {escape(fe.message)} "
                    f"— the gateway rejects the rules until it's fixed.",
                    actions, error=True, target=target, sticky=True)
