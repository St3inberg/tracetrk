"""Local JSON history of past speedtest/gaming runs."""
import json
from pathlib import Path

from rich.table import Table
from rich.text import Text

from .display import sparkline

HISTORY_FILE = Path.home() / ".local" / "share" / "netspeed-tui" / "history.json"
HISTORY_LIMIT = 100


def load_history():
    if not HISTORY_FILE.exists():
        return []
    try:
        return json.loads(HISTORY_FILE.read_text())
    except (json.JSONDecodeError, OSError):
        return []


def save_history(result):
    history = load_history()
    history.append(result)
    history = history[-HISTORY_LIMIT:]
    HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    HISTORY_FILE.write_text(json.dumps(history, indent=2))


def conn_label(h):
    if not h.get("connection"):
        return "-"
    label = h["connection"]
    if h.get("iface"):
        label += f" ({h['iface']})"
    if h.get("via_usb"):
        label += " USB"
    return label


def show_history(console):
    history = load_history()
    if not history:
        console.print("[dim]No saved results yet. Run `netspeed` first.[/]")
        return

    surfing = [h for h in history if h.get("mode", "surfing") == "surfing"]
    gaming = [h for h in history if h.get("mode") == "gaming"]

    if surfing:
        table = Table(title="netspeed history — surfing", border_style="grey30")
        table.add_column("when")
        table.add_column("ping (ms)", justify="right")
        table.add_column("down (Mbps)", justify="right", style="green")
        table.add_column("up (Mbps)", justify="right", style="magenta")
        table.add_column("connection")

        for h in surfing[-20:]:
            table.add_row(h["timestamp"], str(h["ping_ms"]), str(h["download_mbps"]), str(h["upload_mbps"]),
                          conn_label(h))

        console.print(table)

        downs = [h["download_mbps"] for h in surfing]
        console.print(Text("download trend: ", style="dim") + Text(sparkline(downs), style="green")
                      + Text(f"  (min {min(downs):.1f} / max {max(downs):.1f} Mbps)", style="dim"))

    if gaming:
        table = Table(title="netspeed history — gaming", border_style="grey30")
        table.add_column("when")
        table.add_column("target")
        table.add_column("avg ping (ms)", justify="right")
        table.add_column("jitter (ms)", justify="right")
        table.add_column("loss %", justify="right")
        table.add_column("connection")

        for h in gaming[-20:]:
            table.add_row(h["timestamp"], h["target"], str(h["avg_ping_ms"]), str(h["jitter_ms"]),
                          str(h["loss_pct"]), conn_label(h))

        console.print(table)
