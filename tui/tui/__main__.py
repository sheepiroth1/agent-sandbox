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

    app = AgentSandboxApp()
    textual_args = []
    if args.no_color:
        textual_args.append("--no-color")
    # Textual's run() does not take extra argv; ignore `extra` beyond help.
    return app.run()


if __name__ == "__main__":
    sys.exit(main())
