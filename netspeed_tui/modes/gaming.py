"""Gaming mode: continuous latency / jitter / packet-loss monitor."""
import collections
import socket
import statistics
import time
from datetime import datetime

from rich.align import Align
from rich.console import Group
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from ..display import sparkline
from .base import Mode


def tcp_ping(host, port, timeout=1.0):
    start = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            pass
        return True, (time.perf_counter() - start) * 1000
    except OSError:
        return False, None


def ping_rating(ms):
    if ms <= 30:
        return "Great", "green"
    if ms <= 60:
        return "Good", "green"
    if ms <= 100:
        return "Playable", "yellow"
    return "Laggy", "red"


class GamingMode(Mode):
    name = "gaming"
    subtitle = "gaming mode"

    def __init__(self, console, target="1.1.1.1", port=443, interval=1.0, save=True):
        super().__init__(console, save)
        self.target = target
        self.port = port
        self.interval = interval
        self.samples = collections.deque(maxlen=90)
        self.sent = 0
        self.lost = 0
        self.started = time.perf_counter()

    def render(self):
        elapsed = time.perf_counter() - self.started
        loss_pct = (self.lost / self.sent * 100) if self.sent else 0.0

        if self.samples:
            current = self.samples[-1]
            rating, color = ping_rating(current)
            avg = statistics.mean(self.samples)
            jitter = statistics.pstdev(self.samples) if len(self.samples) > 1 else 0.0
            best, worst = min(self.samples), max(self.samples)
            body = Table.grid(padding=(0, 1))
            body.add_row(Text(f"{current:6.1f}", style=f"bold {color}"), Text("ms", style=color),
                         Text(f"  {rating}", style=f"bold {color}"))
            body.add_row(Text(sparkline(self.samples), style=color))
            stats = Table.grid(padding=(0, 2))
            stats.add_row(
                Text(f"avg {avg:.0f} ms", style="dim"),
                Text(f"jitter {jitter:.1f} ms", style="dim"),
                Text(f"best {best:.0f} / worst {worst:.0f} ms", style="dim"),
            )
            body.add_row(stats)
        else:
            body = Align.center(Text("connecting…", style="dim"), vertical="middle")

        loss_color = "green" if loss_pct == 0 else ("yellow" if loss_pct < 2 else "red")
        loss_panel = Panel(
            Text(f"{loss_pct:.1f}% loss", style=f"bold {loss_color}")
            + Text(f"   ({self.lost}/{self.sent} probes)", style="dim"),
            title="PACKET LOSS", border_style=loss_color,
        )

        ping_panel = Panel(body, title=f"PING → {self.target}:{self.port}", border_style="cyan")
        footer = Text(f"{elapsed:0.0f}s elapsed · ctrl+C to stop and see summary", style="dim")

        return Group(self.header(), self.conn_panel(), ping_panel, loss_panel, footer)

    def run(self):
        try:
            with Live(console=self.console, refresh_per_second=8, screen=False) as live:
                while True:
                    loop_start = time.perf_counter()
                    ok, ms = tcp_ping(self.target, self.port)
                    self.sent += 1
                    if ok:
                        self.samples.append(ms)
                    else:
                        self.lost += 1
                    live.update(self.render())
                    time.sleep(max(0.0, self.interval - (time.perf_counter() - loop_start)))
        except KeyboardInterrupt:
            pass

        if not self.samples:
            self.console.print("[dim]no samples collected[/]")
            return None

        avg = statistics.mean(self.samples)
        jitter = statistics.pstdev(self.samples) if len(self.samples) > 1 else 0.0
        loss_pct = (self.lost / self.sent * 100) if self.sent else 0.0
        rating, color = ping_rating(avg)

        self.console.print(
            f"\n[bold]avg ping[/] {avg:.1f} ms   [bold]jitter[/] {jitter:.1f} ms   "
            f"[bold]loss[/] {loss_pct:.1f}%   [{color}]{rating}[/]"
        )

        result = {
            "mode": self.name,
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "target": f"{self.target}:{self.port}",
            "avg_ping_ms": round(avg, 1),
            "jitter_ms": round(jitter, 1),
            "loss_pct": round(loss_pct, 1),
            **self.conn.history_fields(),
        }
        return self.maybe_save(result)
