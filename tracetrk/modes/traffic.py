"""Traffic mode: live delay/loss for whichever real connections your chosen
programs (Steam, a torrent client, ...) currently have open.

Reads active sockets straight from /proc, filters them to processes matching
--program, and probes each remote endpoint on an interval — no root, no
packet capture, just watching where your actual traffic is already going.
"""
import time
from abc import ABC, abstractmethod
from collections import deque
from datetime import datetime

from rich.console import Group
from rich.panel import Panel
from rich.live import Live
from rich.table import Table
from rich.text import Text

from .. import lookup, procnet
from ..display import sparkline
from ..probe import icmp_ping, ping_rating, tcp_ping
from .base import Mode

SCAN_INTERVAL = 2.0
PROBE_INTERVAL = 1.0
STALE_AFTER = 30.0  # drop an endpoint if it hasn't shown up in a scan in this long


class _Endpoint(ABC):
    """One remote address a watched program is talking to. Subclasses know
    how to probe their own protocol, so the mode never has to branch on it."""

    proto: str

    def __init__(self, process, ip, port):
        self.process = process
        self.ip = ip
        self.port = port
        self.samples = deque(maxlen=30)
        self.sent = 0
        self.lost = 0
        self.last_seen = time.perf_counter()

    @abstractmethod
    def probe(self):
        """Send one reachability probe and record the result."""

    def _record(self, ok, ms):
        self.sent += 1
        if ok:
            self.samples.append(ms)
        else:
            self.lost += 1

    @property
    def loss_pct(self):
        return (self.lost / self.sent * 100) if self.sent else 0.0

    @property
    def avg_ms(self):
        return sum(self.samples) / len(self.samples) if self.samples else None


class _TcpEndpoint(_Endpoint):
    proto = "tcp"

    def probe(self):
        self._record(*tcp_ping(self.ip, self.port, timeout=0.7))


class _UdpEndpoint(_Endpoint):
    proto = "udp"

    def probe(self):
        # connect() can't confirm a UDP remote is reachable, so fall back to
        # an ICMP ping of the host as an approximation of the real path.
        self._record(*icmp_ping(self.ip, timeout=0.7))


_ENDPOINT_TYPES = {"tcp": _TcpEndpoint, "udp": _UdpEndpoint}


def _location_text(geo):
    if not geo:
        return "…"
    if geo.get("org") == "LAN":
        return "LAN"
    city, country = geo.get("city"), geo.get("country")
    if city and country:
        return f"{city}, {country}"
    return country or city or "-"


class TrafficMode(Mode):
    name = "traffic"
    subtitle = "traffic mode"

    def __init__(self, console, programs, save=True):
        super().__init__(console, save)
        self.programs = programs
        self.endpoints = {}
        self._last_scan = 0.0
        self._last_probe = 0.0

    def _scan(self):
        self._last_scan = time.perf_counter()
        for c in procnet.connections_matching(self.programs):
            key = (c.proto, c.remote_ip, c.remote_port)
            ep = self.endpoints.get(key)
            if ep is None:
                ep = _ENDPOINT_TYPES[c.proto](c.process, c.remote_ip, c.remote_port)
                self.endpoints[key] = ep
            ep.process = c.process
            ep.last_seen = time.perf_counter()
        lookup.resolve([ep.ip for ep in self.endpoints.values()])

    def _probe(self):
        self._last_probe = time.perf_counter()
        now = time.perf_counter()
        for key, ep in list(self.endpoints.items()):
            if now - ep.last_seen > STALE_AFTER:
                del self.endpoints[key]
                continue
            ep.probe()

    def _tick(self):
        now = time.perf_counter()
        if now - self._last_scan >= SCAN_INTERVAL:
            self._scan()
        if now - self._last_probe >= PROBE_INTERVAL:
            self._probe()

    def render(self):
        if not self.endpoints:
            body = Text(f"watching for connections from: {', '.join(self.programs)}…", style="dim")
        else:
            table = Table.grid(padding=(0, 2))
            table.add_column()
            table.add_column()
            table.add_column()
            table.add_column(max_width=28, overflow="ellipsis")
            table.add_column(max_width=28, overflow="ellipsis")
            table.add_column()
            table.add_column()
            headers = ("process", "proto", "remote", "host", "location", "latency", "loss")
            table.add_row(*(Text(h, style="bold grey70") for h in headers))
            for ep in sorted(self.endpoints.values(), key=lambda e: (e.process, e.ip)):
                if ep.samples:
                    current = ep.samples[-1]
                    _, color = ping_rating(current)
                    latency = Text(f"{current:5.0f} ms  ", style=color) + Text(sparkline(ep.samples), style=color)
                else:
                    latency = Text("…", style="dim")
                loss_color = "green" if ep.loss_pct == 0 else ("yellow" if ep.loss_pct < 2 else "red")
                geo = lookup.get(ep.ip)
                host = Text(geo["hostname"], style="dim") if geo and geo.get("hostname") else Text("…", style="dim")
                location = Text(_location_text(geo), style="dim")
                table.add_row(
                    Text(ep.process), Text(ep.proto), Text(f"{ep.ip}:{ep.port}", style="dim"),
                    host, location, latency, Text(f"{ep.loss_pct:.0f}%", style=loss_color),
                )
            body = table

        panel = Panel(body, title=f"LIVE CONNECTIONS — {', '.join(self.programs)}", border_style="cyan")
        footer = Text("ctrl+C to stop and see summary", style="dim")
        return Group(self.header(), self.conn_panel(), panel, footer)

    def run(self):
        try:
            with Live(console=self.console, refresh_per_second=4, screen=False) as live:
                while True:
                    self._tick()
                    live.update(self.render())
                    time.sleep(0.25)
        except KeyboardInterrupt:
            pass

        if not self.endpoints:
            self.console.print("[dim]no matching connections observed[/]")
            return None

        self.console.print()
        for ep in sorted(self.endpoints.values(), key=lambda e: (e.process, e.ip)):
            avg_text = f"{ep.avg_ms:.0f} ms" if ep.avg_ms is not None else "n/a"
            geo = lookup.get(ep.ip)
            where = geo.get("hostname") if geo and geo.get("hostname") else None
            where = f"{where}  ·  {_location_text(geo)}" if where else _location_text(geo)
            self.console.print(
                f"[bold]{ep.process}[/] {ep.proto} {ep.ip}:{ep.port}  avg {avg_text}  "
                f"loss {ep.loss_pct:.0f}%  [dim]{where}[/]"
            )

        result = {
            "mode": self.name,
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "programs": self.programs,
            "endpoints": [
                {
                    "process": ep.process, "proto": ep.proto, "ip": ep.ip, "port": ep.port,
                    "avg_ms": round(ep.avg_ms, 1) if ep.avg_ms is not None else None,
                    "loss_pct": round(ep.loss_pct, 1),
                    **{k: v for k, v in (lookup.get(ep.ip) or {}).items() if k != "ts"},
                }
                for ep in self.endpoints.values()
            ],
            **self.conn.history_fields(),
        }
        return self.maybe_save(result)
