"""The agent-sandbox TUI app shell."""
from __future__ import annotations

from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Static, TabbedContent, TabPane

from .screens.build_images import BuildImagesScreen
from .screens.main_layout import MainLayout
from .screens.network_rule_global import GlobalRulesScreen
from .widgets.inputline import InputLine
from .widgets.keybar import KeyBar


class TopBar(Horizontal):
    """Title left, gateway status right."""

    DEFAULT_CSS = """
    TopBar { height: 1; }
    TopBar #title { width: 1fr; }
    TopBar #gw { width: auto; color: $success; }
    TopBar #gw.stopped { color: $error; }
    """


class AgentSandboxApp(App):
    """Terminal UI for managing agent sandboxes, allowlists, and images."""

    CSS = """
    Screen { layout: vertical; }
    #top-tabs { height: 1fr; }
    #bottom { height: 2; dock: bottom; }
    #bottom KeyBar { height: 1; }
    #bottom InputLine { height: 1; }
    TabbedContent > Content { height: 1fr; }
    """

    TITLE = "Agent Sandbox"
    BINDINGS = [("q", "quit", "quit"), ("ctrl+c", "quit", "quit")]

    def __init__(self) -> None:
        super().__init__()

    def compose(self) -> ComposeResult:
        with Horizontal(id="topbar"):
            yield Static("[b]Agent Sandbox[/b]", id="title")
            yield Static("gateway: …", id="gw")
        with TabbedContent(id="top-tabs"):
            with TabPane("Sandboxes", id="tab-sandboxes"):
                yield MainLayout()
            with TabPane("Network Rules (global)", id="tab-global"):
                yield GlobalRulesScreen()
            with TabPane("Build & Images", id="tab-build"):
                yield BuildImagesScreen()
        with Vertical(id="bottom"):
            yield KeyBar()
            yield InputLine()

    def on_mount(self) -> None:
        self.query_one("#inputline", InputLine).focus()
        self._refresh_gateway()

    def _refresh_gateway(self) -> None:
        """Set the gateway indicator (M8 wires a real check; M1 stays neutral)."""
        gw = self.query_one("#gw", Static)
        gw.update("gateway: …")
