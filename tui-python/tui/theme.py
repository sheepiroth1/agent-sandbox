"""Colours: two built-in themes (dark / light) on the Okabe–Ito palette
(designed for colour-blind readers), picked from the terminal's background.

Every colour the TUI uses is a *role* here (``c("running")``), never a
literal in a screen, so both themes stay complete and testable.
tests/unit_theme.py checks WCAG contrast of every role against its theme's
background (text roles >= 4.5:1) and the action-bar order
key > text > separator.

Detection (``detect()``, called once by ``__main__`` before the app starts):
``$AGENT_SANDBOX_THEME`` = dark | light overrides; else the terminal is asked
for its background colour (OSC 11, ``ESC ] 11 ; ? BEL`` ->
``rgb:RRRR/GGGG/BBBB``) with a short timeout; else ``$COLORFGBG``; else dark.

Okabe–Ito: blue #0072B2, vermillion #D55E00, bluish-green #009E73, orange
#E69F00, sky #56B4E9, reddish-purple #CC79A7, yellow #F0E442. Each role uses
the hue, lightened (dark theme) or darkened (light theme) where needed to
reach the contrast target on that background.
"""
from __future__ import annotations

import os
import re
import select
import sys

PALETTES: dict[str, dict[str, str]] = {
    "dark": {
        # surfaces
        "background": "#121212", "surface": "#1e1e1e", "panel": "#2a2a2a",
        "text": "#d0d0d0",           # normal text (action labels too)
        "muted": "#8f8f8f",          # secondary text
        # action bars: key > text > separator
        "key": "#f0e442",            # Okabe yellow, bold
        "sep": "#5c5c5c",            # the • between entries (low, still visible)
        # meanings
        "primary": "#0072b2", "accent": "#56b4e9",
        "running": "#2fb88f",        # bluish-green (lightened)
        "creating": "#e69f00",       # orange
        "stopped": "#f07b3f",        # vermillion (lightened)
        "pending": "#8f8f8f",
        "baseline": "#a8a8a8", "project": "#e69f00",
        "domain": "#56b4e9", "ip": "#cc79a7", "keyword": "#f0e442",
        "error": "#f07b3f", "warning": "#e69f00", "success": "#2fb88f",
        # expanded rule bound (row backgrounds; not blue: the cursor is)
        "bound_parent_bg": "#4b3f8f", "bound_child_bg": "#262044",
    },
    "light": {
        "background": "#fafafa", "surface": "#ffffff", "panel": "#ececec",
        "text": "#444444",
        "muted": "#6b6b6b",
        "key": "#00335c",            # deep Okabe blue, bold
        "sep": "#a8a8a8",
        "primary": "#0072b2", "accent": "#005a8c",
        "running": "#00704f",
        "creating": "#8a5a00",
        "stopped": "#b34700",
        "pending": "#6b6b6b",
        "baseline": "#5c5c5c", "project": "#8a5a00",
        "domain": "#005a8c", "ip": "#9c3f78", "keyword": "#7a5c00",
        "error": "#b34700", "warning": "#8a5a00", "success": "#00704f",
        "bound_parent_bg": "#d9d2f5", "bound_child_bg": "#efebfb",
    },
}

# Roles drawn as text on the background (must reach 4.5:1).
TEXT_ROLES = ("text", "muted", "key", "running", "creating", "stopped", "pending",
              "baseline", "project", "domain", "ip", "keyword", "error", "warning", "success")

MODE = "dark"


def c(role: str) -> str:
    """The active theme's colour for `role`."""
    return PALETTES[MODE][role]


def set_mode(mode: str) -> None:
    global MODE
    MODE = mode if mode in PALETTES else "dark"


# ---- contrast (WCAG 2) ----
def _lin(v: float) -> float:
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def luminance(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def contrast(a: str, b: str) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


# ---- Textual themes ----
def textual_themes():
    from textual.theme import Theme
    out = []
    for mode, p in PALETTES.items():
        out.append(Theme(
            name=f"sandbox-{mode}", dark=mode == "dark",
            primary=p["primary"], secondary=p["accent"], accent=p["warning"],
            warning=p["warning"], error=p["error"], success=p["success"],
            foreground=p["text"], background=p["background"], surface=p["surface"],
            panel=p["panel"]))
    return out


# ---- detection ----
def _from_osc11(timeout: float = 0.15) -> str | None:
    """Ask the terminal for its background (OSC 11). None if it doesn't answer."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return None
    try:
        import termios
        import tty
        fd = os.open("/dev/tty", os.O_RDWR | os.O_NOCTTY)
    except Exception:
        return None
    try:
        old = termios.tcgetattr(fd)
        try:
            tty.setcbreak(fd)
            os.write(fd, b"\033]11;?\007")
            buf = b""
            while True:
                r, _, _ = select.select([fd], [], [], timeout)
                if not r:
                    break
                buf += os.read(fd, 64)
                if buf.endswith((b"\007", b"\033\\")) or len(buf) > 64:
                    break
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)
    except Exception:
        return None
    finally:
        os.close(fd)
    m = re.search(rb"rgb:([0-9a-fA-F]+)/([0-9a-fA-F]+)/([0-9a-fA-F]+)", buf)
    if not m:
        return None
    r, g, b = (int(x[:2], 16) for x in m.groups())
    return "light" if luminance(f"#{r:02x}{g:02x}{b:02x}") > 0.4 else "dark"


def _from_colorfgbg() -> str | None:
    v = os.environ.get("COLORFGBG", "")
    if ";" not in v:
        return None
    bg = v.rsplit(";", 1)[-1]
    if not bg.isdigit():
        return None
    return "light" if int(bg) in (7, 15) else "dark"


def detect() -> str:
    """dark | light — see the module docstring for the order."""
    forced = os.environ.get("AGENT_SANDBOX_THEME", "").strip().lower()
    if forced in PALETTES:
        return forced
    return _from_osc11() or _from_colorfgbg() or "dark"
