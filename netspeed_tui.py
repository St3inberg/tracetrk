#!/usr/bin/env python3
"""Live terminal GUI for internet speed tests, built on speedtest-cli + rich."""
import argparse
import collections
import json
import re
import socket
import statistics
import subprocess
import sys
import threading
import time
import timeit
from datetime import datetime
from pathlib import Path

import speedtest
from rich.align import Align
from rich.console import Console, Group
from rich.panel import Panel
from rich.table import Table
from rich.live import Live
from rich.text import Text

HISTORY_FILE = Path.home() / ".local" / "share" / "netspeed-tui" / "history.json"
HISTORY_LIMIT = 100
SAMPLE_INTERVAL = 0.1
SPARK_CHARS = "▁▂▃▄▅▆▇█"
BAR_WIDTH = 40

console = Console()
_lock = threading.Lock()
_counter = {"bytes": 0}


# --- Hook into speedtest-cli's transfer threads so we can sample bytes
# transferred in real time, instead of only getting a final average. ---

class LiveDownloader(speedtest.HTTPDownloader):
    def run(self):
        try:
            if (timeit.default_timer() - self.starttime) <= self.timeout:
                f = self._opener(self.request)
                while (not self._shutdown_event.isSet() and
                       (timeit.default_timer() - self.starttime) <= self.timeout):
                    chunk = len(f.read(10240))
                    self.result.append(chunk)
                    if chunk == 0:
                        break
                    with _lock:
                        _counter["bytes"] += chunk
                f.close()
        except IOError:
            pass
        except speedtest.HTTP_ERRORS:
            pass


class LiveUploaderData(speedtest.HTTPUploaderData):
    def read(self, n=10240):
        chunk = super().read(n)
        if chunk:
            with _lock:
                _counter["bytes"] += len(chunk)
        return chunk


speedtest.HTTPDownloader = LiveDownloader
speedtest.HTTPUploaderData = LiveUploaderData


# --- connection type: wifi / ethernet / usb ---

def default_interface():
    try:
        out = subprocess.run(["ip", "route", "get", "1.1.1.1"], capture_output=True, text=True, timeout=2).stdout
        m = re.search(r"\bdev (\S+)", out)
        return m.group(1) if m else None
    except (OSError, subprocess.SubprocessError):
        return None


def usb_link_speed(device_path):
    """Walk up the sysfs USB device chain to find the negotiated link speed (Mbit/s)."""
    for parent in [device_path] + list(device_path.parents):
        speed_file = parent / "speed"
        if speed_file.exists():
            try:
                val = int(speed_file.read_text().strip())
                if val > 0:
                    return val
            except (OSError, ValueError):
                continue
    return None


def classify_usb_speed(mbps):
    if mbps is None:
        return "USB"
    if mbps >= 10000:
        return f"USB {mbps / 1000:g} Gbps SuperSpeed+ — likely USB-C"
    if mbps >= 5000:
        return f"USB {mbps / 1000:g} Gbps SuperSpeed — likely USB-C"
    if mbps >= 480:
        return f"USB {mbps} Mbps Hi-Speed — likely USB-A/micro"
    return f"USB {mbps} Mbps"


def signal_quality(dbm):
    if dbm >= -50:
        return "excellent", "green"
    if dbm >= -60:
        return "good", "green"
    if dbm >= -70:
        return "fair", "yellow"
    return "weak", "red"


def wifi_details(iface):
    details = {}
    try:
        out = subprocess.run(["iw", "dev", iface, "link"], capture_output=True, text=True, timeout=2).stdout
        ssid = re.search(r"SSID: (.+)", out)
        signal = re.search(r"signal: (-?\d+) dBm", out)
        freq = re.search(r"freq: ([\d.]+)", out)
        bitrate = re.search(r"rx bitrate: ([\d.]+) MBit/s", out)
        if ssid:
            details["ssid"] = ssid.group(1).strip()
        if signal:
            details["signal_dbm"] = int(signal.group(1))
        if freq:
            band = "5/6 GHz" if float(freq.group(1)) > 3000 else "2.4 GHz"
            details["band"] = band
        if bitrate:
            details["link_mbps"] = float(bitrate.group(1))
    except (OSError, subprocess.SubprocessError):
        pass
    return details


def ethernet_details(iface):
    details = {}
    try:
        out = subprocess.run(["ethtool", iface], capture_output=True, text=True, timeout=2).stdout
        speed = re.search(r"Speed: (\d+)Mb/s", out)
        duplex = re.search(r"Duplex: (\w+)", out)
        link = re.search(r"Link detected: (yes|no)", out)
        if speed:
            details["link_mbps"] = int(speed.group(1))
        if duplex:
            details["duplex"] = duplex.group(1)
        if link:
            details["link_up"] = link.group(1) == "yes"
    except (OSError, subprocess.SubprocessError):
        pass
    return details


def detect_connection():
    iface = default_interface()
    if not iface:
        return {"iface": None}

    conn = {"iface": iface}
    conn["is_wifi"] = Path(f"/sys/class/net/{iface}/wireless").exists()
    conn["type"] = "WiFi" if conn["is_wifi"] else "Ethernet"

    device_link = Path(f"/sys/class/net/{iface}/device")
    device_real = None
    if device_link.is_symlink():
        try:
            device_real = device_link.resolve()
        except OSError:
            device_real = None

    conn["via_usb"] = bool(device_real and "/usb" in str(device_real))
    if conn["via_usb"]:
        conn["usb_speed_mbps"] = usb_link_speed(device_real)
        conn["usb_label"] = classify_usb_speed(conn["usb_speed_mbps"])

    conn.update(wifi_details(iface) if conn["is_wifi"] else ethernet_details(iface))
    return conn


def connection_summary_text(conn):
    if not conn.get("iface"):
        return Text("connection: unknown", style="dim")

    parts = [Text(conn["type"], style="bold cyan"), Text(f" ({conn['iface']})", style="dim")]

    if conn["is_wifi"]:
        if conn.get("ssid"):
            parts.append(Text(f"  {conn['ssid']}", style="white"))
        if "signal_dbm" in conn:
            label, color = signal_quality(conn["signal_dbm"])
            parts.append(Text(f"  {conn['signal_dbm']} dBm ({label})", style=color))
        if conn.get("band"):
            parts.append(Text(f"  {conn['band']}", style="dim"))
        if conn.get("link_mbps"):
            parts.append(Text(f"  link {conn['link_mbps']:.0f} Mbps", style="dim"))
    else:
        if conn.get("link_up") is False:
            parts.append(Text("  link down", style="red"))
        elif conn.get("link_mbps"):
            parts.append(Text(f"  {conn['link_mbps']} Mbps", style="dim"))
        if conn.get("duplex") and conn["duplex"] != "Unknown!":
            parts.append(Text(f" / {conn['duplex']} duplex", style="dim"))

    if conn.get("via_usb"):
        parts.append(Text(f"  · {conn.get('usb_label', 'USB')}", style="yellow"))

    result = Text("")
    for p in parts:
        result += p
    return result


# --- rendering helpers ---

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


def phase_panel(title, color, active, done, current, peak, samples, final=None):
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


def render(app):
    header = Panel(
        Align.center(Text("NETSPEED", style="bold white") + Text("  surfing mode", style="dim")),
        border_style="grey30",
    )

    conn_panel = Panel(connection_summary_text(app["conn"]), border_style="grey30")

    ping_val = app.get("ping")
    ping_text = Text(f"{ping_val:.0f} ms", style="bold cyan") if ping_val is not None else Text("…", style="dim")
    server = app.get("server")
    server_text = Text(server, style="dim") if server else Text("locating server…", style="dim")
    info_grid = Table.grid()
    info_grid.add_row(Text("ping ", style="grey70"), ping_text, Text("   "), server_text)
    info = Panel(info_grid, border_style="grey30")

    dl = phase_panel("DOWNLOAD", "green", app["dl_active"], app["dl_active"] is False and app.get("dl_final") is not None,
                      app["dl_current"], app["dl_peak"], app["dl_samples"], app.get("dl_final"))
    ul = phase_panel("UPLOAD", "magenta", app["ul_active"], app["ul_active"] is False and app.get("ul_final") is not None,
                      app["ul_current"], app["ul_peak"], app["ul_samples"], app.get("ul_final"))

    footer = Text(app.get("status", ""), style="dim")

    return Group(header, conn_panel, info, dl, ul, footer)


# --- test runner ---

def measure_phase(app, key, fn):
    global _counter
    with _lock:
        _counter["bytes"] = 0
    app[f"{key}_active"] = True
    app[f"{key}_current"] = 0.0
    app[f"{key}_peak"] = 0.0
    app[f"{key}_samples"] = collections.deque(maxlen=60)

    result_box = {}

    def worker():
        result_box["value"] = fn()

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    last_bytes, last_time = 0, time.perf_counter()
    raw = collections.deque(maxlen=4)  # smooths bursty thread scheduling noise
    while t.is_alive():
        time.sleep(SAMPLE_INTERVAL)
        now = time.perf_counter()
        with _lock:
            total = _counter["bytes"]
        dt = now - last_time
        raw.append(((total - last_bytes) * 8 / 1_000_000) / dt if dt > 0 else 0.0)
        last_bytes, last_time = total, now
        mbps = sum(raw) / len(raw)
        app[f"{key}_current"] = mbps
        app[f"{key}_peak"] = max(app[f"{key}_peak"], mbps)
        app[f"{key}_samples"].append(mbps)
        yield
    t.join()
    app[f"{key}_active"] = False
    app[f"{key}_final"] = result_box["value"] / 1_000_000


def streaming_verdict(download_mbps):
    if download_mbps >= 25:
        return "great for 4K streaming / large downloads"
    if download_mbps >= 15:
        return "solid for 1080p streaming, video calls"
    if download_mbps >= 5:
        return "fine for SD streaming, browsing"
    return "may struggle with video streaming"


def run_test(save=True):
    app = {
        "dl_active": False, "dl_current": 0.0, "dl_peak": 0.0, "dl_samples": collections.deque(),
        "ul_active": False, "ul_current": 0.0, "ul_peak": 0.0, "ul_samples": collections.deque(),
        "status": "starting…",
        "conn": detect_connection(),
    }

    with Live(render(app), console=console, refresh_per_second=15, screen=False) as live:
        app["status"] = "finding best server…"
        live.update(render(app))
        st = speedtest.Speedtest()
        st.get_best_server()
        app["ping"] = st.results.ping
        app["server"] = f"{st.results.server.get('sponsor', '?')} — {st.results.server.get('name', '?')}"
        live.update(render(app))

        app["status"] = "measuring download…"
        for _ in measure_phase(app, "dl", st.download):
            live.update(render(app))
        live.update(render(app))

        app["status"] = "measuring upload…"
        for _ in measure_phase(app, "ul", st.upload):
            live.update(render(app))

        app["status"] = "done"
        live.update(render(app))

    result = {
        "mode": "surfing",
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "ping_ms": round(st.results.ping, 1),
        "download_mbps": round(app["dl_final"], 2),
        "upload_mbps": round(app["ul_final"], 2),
        "server": app["server"],
        "connection": app["conn"].get("type"),
        "iface": app["conn"].get("iface"),
        "via_usb": app["conn"].get("via_usb", False),
    }

    console.print(
        f"\n[bold]ping[/] {result['ping_ms']} ms   "
        f"[bold green]down[/] {result['download_mbps']} Mbps   "
        f"[bold magenta]up[/] {result['upload_mbps']} Mbps"
    )
    console.print(f"[dim]{streaming_verdict(result['download_mbps'])}[/]")

    if save:
        save_history(result)

    return result


# --- gaming mode: continuous latency / jitter / packet-loss monitor ---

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


def render_gaming(conn, target, samples, sent, lost, started):
    header = Panel(
        Align.center(Text("NETSPEED", style="bold white") + Text("  gaming mode", style="dim")),
        border_style="grey30",
    )
    conn_panel = Panel(connection_summary_text(conn), border_style="grey30")

    elapsed = time.perf_counter() - started
    loss_pct = (lost / sent * 100) if sent else 0.0

    if samples:
        current = samples[-1]
        rating, color = ping_rating(current)
        avg = statistics.mean(samples)
        jitter = statistics.pstdev(samples) if len(samples) > 1 else 0.0
        best, worst = min(samples), max(samples)
        body = Table.grid(padding=(0, 1))
        body.add_row(Text(f"{current:6.1f}", style=f"bold {color}"), Text("ms", style=color),
                     Text(f"  {rating}", style=f"bold {color}"))
        body.add_row(Text(sparkline(samples), style=color))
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
        Text(f"{loss_pct:.1f}% loss", style=f"bold {loss_color}") + Text(f"   ({lost}/{sent} probes)", style="dim"),
        title="PACKET LOSS", border_style=loss_color,
    )

    ping_panel = Panel(body, title=f"PING → {target}", border_style="cyan")
    footer = Text(f"{elapsed:0.0f}s elapsed · ctrl+C to stop and see summary", style="dim")

    return Group(header, conn_panel, ping_panel, loss_panel, footer)


def run_gaming(target="1.1.1.1", port=443, interval=1.0, save=True):
    conn = detect_connection()
    samples = collections.deque(maxlen=90)
    sent, lost = 0, 0
    started = time.perf_counter()

    try:
        with Live(console=console, refresh_per_second=8, screen=False) as live:
            while True:
                loop_start = time.perf_counter()
                ok, ms = tcp_ping(target, port)
                sent += 1
                if ok:
                    samples.append(ms)
                else:
                    lost += 1
                live.update(render_gaming(conn, f"{target}:{port}", samples, sent, lost, started))
                time.sleep(max(0.0, interval - (time.perf_counter() - loop_start)))
    except KeyboardInterrupt:
        pass

    if not samples:
        console.print("[dim]no samples collected[/]")
        return

    avg = statistics.mean(samples)
    jitter = statistics.pstdev(samples) if len(samples) > 1 else 0.0
    loss_pct = (lost / sent * 100) if sent else 0.0
    rating, color = ping_rating(avg)

    console.print(
        f"\n[bold]avg ping[/] {avg:.1f} ms   [bold]jitter[/] {jitter:.1f} ms   "
        f"[bold]loss[/] {loss_pct:.1f}%   [{color}]{rating}[/]"
    )

    if save:
        save_history({
            "mode": "gaming",
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "target": f"{target}:{port}",
            "avg_ping_ms": round(avg, 1),
            "jitter_ms": round(jitter, 1),
            "loss_pct": round(loss_pct, 1),
            "connection": conn.get("type"),
            "iface": conn.get("iface"),
            "via_usb": conn.get("via_usb", False),
        })


# --- history ---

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


def show_history():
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


def main():
    parser = argparse.ArgumentParser(prog="netspeed", description="Live terminal GUI internet speed test.")
    parser.add_argument("mode", nargs="?", choices=["surfing", "gaming"], default="surfing",
                        help="surfing = one-off download/upload/ping test (default). "
                             "gaming = continuous ping/jitter/packet-loss monitor.")
    parser.add_argument("--history", action="store_true", help="show saved results instead of running a test")
    parser.add_argument("--no-save", action="store_true", help="don't save this run to history")
    parser.add_argument("--json", action="store_true", help="surfing mode: print raw JSON instead of the GUI")
    parser.add_argument("--target", default="1.1.1.1", help="gaming mode: host to probe (default 1.1.1.1)")
    parser.add_argument("--port", type=int, default=443, help="gaming mode: TCP port to probe (default 443)")
    parser.add_argument("--interval", type=float, default=1.0, help="gaming mode: seconds between probes")
    args = parser.parse_args()

    if args.history:
        show_history()
        return

    if args.mode == "gaming":
        try:
            run_gaming(target=args.target, port=args.port, interval=args.interval, save=not args.no_save)
        except socket.gaierror as e:
            console.print(f"[red]could not resolve target:[/] {e}")
            sys.exit(1)
        return

    if args.json:
        st = speedtest.Speedtest()
        st.get_best_server()
        st.download()
        st.upload()
        conn = detect_connection()
        result = {
            "mode": "surfing",
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "ping_ms": round(st.results.ping, 1),
            "download_mbps": round(st.results.download / 1_000_000, 2),
            "upload_mbps": round(st.results.upload / 1_000_000, 2),
            "server": f"{st.results.server.get('sponsor', '?')} — {st.results.server.get('name', '?')}",
            "connection": conn.get("type"),
            "iface": conn.get("iface"),
            "via_usb": conn.get("via_usb", False),
        }
        if not args.no_save:
            save_history(result)
        print(json.dumps(result, indent=2))
        return

    try:
        run_test(save=not args.no_save)
    except KeyboardInterrupt:
        console.print("\n[dim]cancelled[/]")
        sys.exit(1)
    except speedtest.SpeedtestException as e:
        console.print(f"[red]speedtest error:[/] {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
