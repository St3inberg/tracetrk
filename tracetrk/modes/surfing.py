"""Surfing mode: one-off download/upload/ping test."""
import collections
import threading
import time
from datetime import datetime

import speedtest
from rich.console import Group
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from .. import patch
from ..display import phase_panel
from .base import Mode

SAMPLE_INTERVAL = 0.1


def streaming_verdict(download_mbps):
    if download_mbps >= 25:
        return "great for 4K streaming / large downloads"
    if download_mbps >= 15:
        return "solid for 1080p streaming, video calls"
    if download_mbps >= 5:
        return "fine for SD streaming, browsing"
    return "may struggle with video streaming"


class SurfingMode(Mode):
    name = "surfing"
    subtitle = "surfing mode"

    def __init__(self, console, save=True):
        super().__init__(console, save)
        self.status = "starting…"
        self.ping = None
        self.server = None
        for key in ("dl", "ul"):
            setattr(self, f"{key}_active", False)
            setattr(self, f"{key}_current", 0.0)
            setattr(self, f"{key}_peak", 0.0)
            setattr(self, f"{key}_samples", collections.deque())
            setattr(self, f"{key}_final", None)

    def render(self):
        ping_text = Text(f"{self.ping:.0f} ms", style="bold cyan") if self.ping is not None else Text("…", style="dim")
        server_text = Text(self.server, style="dim") if self.server else Text("locating server…", style="dim")
        info_grid = Table.grid()
        info_grid.add_row(Text("ping ", style="grey70"), ping_text, Text("   "), server_text)
        info = Panel(info_grid, border_style="grey30")

        dl = phase_panel("DOWNLOAD", "green", self.dl_active, self.dl_current, self.dl_peak,
                          self.dl_samples, self.dl_final)
        ul = phase_panel("UPLOAD", "magenta", self.ul_active, self.ul_current, self.ul_peak,
                          self.ul_samples, self.ul_final)

        footer = Text(self.status, style="dim")
        return Group(self.header(), self.conn_panel(), info, dl, ul, footer)

    def _measure_phase(self, key, fn):
        patch.reset()
        setattr(self, f"{key}_active", True)
        setattr(self, f"{key}_current", 0.0)
        setattr(self, f"{key}_peak", 0.0)
        setattr(self, f"{key}_samples", collections.deque(maxlen=60))

        result_box = {}

        def worker():
            try:
                result_box["value"] = fn()
            except BaseException as e:  # surfaced in the main thread below
                result_box["error"] = e

        t = threading.Thread(target=worker, daemon=True)
        t.start()
        last_bytes, last_time = 0, time.perf_counter()
        raw = collections.deque(maxlen=4)  # smooths bursty thread scheduling noise
        while t.is_alive():
            time.sleep(SAMPLE_INTERVAL)
            now = time.perf_counter()
            total = patch.total_bytes()
            dt = now - last_time
            raw.append(((total - last_bytes) * 8 / 1_000_000) / dt if dt > 0 else 0.0)
            last_bytes, last_time = total, now
            mbps = sum(raw) / len(raw)
            setattr(self, f"{key}_current", mbps)
            setattr(self, f"{key}_peak", max(getattr(self, f"{key}_peak"), mbps))
            getattr(self, f"{key}_samples").append(mbps)
            yield
        t.join()
        setattr(self, f"{key}_active", False)
        if "error" in result_box:
            raise result_box["error"]
        setattr(self, f"{key}_final", result_box["value"] / 1_000_000)

    def run(self):
        with Live(self.render(), console=self.console, refresh_per_second=15, screen=False) as live:
            self.status = "finding best server…"
            live.update(self.render())
            st = speedtest.Speedtest()
            st.get_best_server()
            self.ping = st.results.ping
            self.server = f"{st.results.server.get('sponsor', '?')} — {st.results.server.get('name', '?')}"
            live.update(self.render())

            self.status = "measuring download…"
            for _ in self._measure_phase("dl", st.download):
                live.update(self.render())
            live.update(self.render())

            self.status = "measuring upload…"
            for _ in self._measure_phase("ul", st.upload):
                live.update(self.render())

            self.status = "done"
            live.update(self.render())

        result = {
            "mode": self.name,
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "ping_ms": round(self.ping, 1),
            "download_mbps": round(self.dl_final, 2),
            "upload_mbps": round(self.ul_final, 2),
            "server": self.server,
            **self.conn.history_fields(),
        }

        self.console.print(
            f"\n[bold]ping[/] {result['ping_ms']} ms   "
            f"[bold green]down[/] {result['download_mbps']} Mbps   "
            f"[bold magenta]up[/] {result['upload_mbps']} Mbps"
        )
        self.console.print(f"[dim]{streaming_verdict(result['download_mbps'])}[/]")

        return self.maybe_save(result)
