"""Abstract base for TraceTrk's run modes (surfing / gaming / traffic).

Each mode owns its own live state, knows how to render itself as a Rich
renderable, and how to run to completion and report a result — replacing a
run_test()/run_gaming() pair that duplicated the header/panel/save logic.
"""
from abc import ABC, abstractmethod

from rich.align import Align
from rich.panel import Panel
from rich.text import Text

from ..connection import detect_connection
from ..history import save_history


class Mode(ABC):
    name: str
    subtitle: str

    def __init__(self, console, save=True):
        self.console = console
        self.save = save
        self.conn = detect_connection()

    def header(self):
        return Panel(
            Align.center(Text("TRACETRK", style="bold white") + Text(f"  {self.subtitle}", style="dim")),
            border_style="grey30",
        )

    def conn_panel(self):
        return Panel(self.conn.summary_text(), border_style="grey30")

    @abstractmethod
    def render(self):
        """Return the current Rich renderable for this mode."""

    @abstractmethod
    def run(self):
        """Run the mode to completion, print a summary, and return a history dict (or None)."""

    def maybe_save(self, result):
        if self.save and result is not None:
            save_history(result)
        return result
