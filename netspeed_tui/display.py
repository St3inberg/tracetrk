"""Shared Rich rendering primitives used by every mode."""
from rich.align import Align
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

SPARK_CHARS = "▁▂▃▄▅▆▇█"
BAR_WIDTH = 40


def sparkline(samples):
    if not samples:
        return ""
    lo, hi = min(samples), max(samples)
    span = hi - lo or 1.0
    return "".join(
        SPARK_CHARS[min(len(SPARK_CHARS) - 1, int((s - lo) / span * (len(SPARK_CHARS) - 1)))]
        for s in samples
    )


def gauge_bar(value, scale, color):
    filled = int(BAR_WIDTH * min(value / scale, 1.0)) if scale else 0
    return Text("█" * filled, style=color) + Text("░" * (BAR_WIDTH - filled), style="grey23")


def phase_panel(title, color, active, current, peak, samples, final=None):
    if final is not None:
        body = Table.grid(padding=(0, 1))
        body.add_row(Text(f"{final:6.1f}", style=f"bold {color}"), Text("Mbps", style=color))
        body.add_row(gauge_bar(final, max(final * 1.15, 1.0), color))
        body.add_row(Text(sparkline(samples), style=color))
        subtitle = "done"
    elif active:
        scale = max(peak * 1.2, 5.0)
        body = Table.grid(padding=(0, 1))
        body.add_row(Text(f"{current:6.1f}", style=f"bold {color}"), Text("Mbps", style="dim"))
        body.add_row(gauge_bar(current, scale, color))
        body.add_row(Text(sparkline(samples), style=color))
        subtitle = "measuring…"
    else:
        body = Align.center(Text("waiting…", style="dim"), vertical="middle")
        subtitle = "queued"
    return Panel(body, title=title, subtitle=subtitle, border_style=color if (active or final) else "grey30")
