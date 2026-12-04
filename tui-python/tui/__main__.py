"""Entry point for the `agent-sandbox` console script."""
from __future__ import annotations

import argparse
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="agent-sandbox",
        description="Terminal UI for managing agent sandboxes, allowlists, and images.",
    )
    parser.add_argument(
        "--no-color", action="store_true", help="disable color (textual --no-color)."
    )
    args, extra = parser.parse_known_args(argv)

    # Import lazily so --help is fast and import errors are surfaced cleanly.
    from .app import AgentSandboxApp
    from . import state, theme

    # Before Textual owns the terminal: ask it for its background (OSC 11).
    from . import settings
    theme.set_mode(settings.load().get("theme") or theme.detect())

    app = AgentSandboxApp()
    app.run()
    # If the app wrote a handover (start/exec), signal the wrapper to run it
    # in the foreground and then relaunch the TUI.
    if state.HANDOVER_FILE.exists():
        return state.HANDOVER_EXIT_CODE
    return 0


if __name__ == "__main__":
    sys.exit(main())
