"""Clipboard copy helper.

Tries the available system clipboard tool (WSL `clip.exe`, then xclip / xsel /
wl-copy / pbcopy). Returns (ok, tool-or-error-message).
"""
from __future__ import annotations

import shutil
import subprocess


def copy_text(text: str) -> tuple[bool, str]:
    """Copy `text` to the system clipboard. Returns (ok, tool name or message)."""
    candidates: list[tuple[str, list[str]]] = []
    if shutil.which("clip.exe"):
        candidates.append(("clip.exe", ["clip.exe"]))
    if shutil.which("xclip"):
        candidates.append(("xclip", ["xclip", "-selection", "clipboard"]))
    if shutil.which("xsel"):
        candidates.append(("xsel", ["xsel", "--clipboard", "--input"]))
    if shutil.which("wl-copy"):
        candidates.append(("wl-copy", ["wl-copy"]))
    if shutil.which("pbcopy"):
        candidates.append(("pbcopy", ["pbcopy"]))
    for name, argv in candidates:
        try:
            subprocess.run(argv, input=text, text=True, check=True, timeout=5)
            return True, name
        except Exception:
            continue
    return False, "no clipboard tool found (install xclip / wl-copy, or use clip.exe on WSL)"
