"""User settings of the TUI (``~/.config/agent-sandbox/settings.json``).

    {"theme": "dark" | "light"}

A saved theme wins over the detected one (tui/theme.py: OSC 11 etc.); with
no setting the theme is detected. Written atomically.
"""
from __future__ import annotations

import json
import os

from . import state

FILE = state.CONFIG_DIR / "settings.json"


def load() -> dict:
    try:
        data = json.loads(FILE.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save(**values) -> dict:
    data = {**load(), **values}
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_name(f".{FILE.name}.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    os.replace(tmp, FILE)
    return data
