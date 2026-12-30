"""Command-line entry point for TraceTrk."""
import argparse
import json
import socket
import sys
from datetime import datetime

import speedtest
from rich.console import Console

from . import patch, picker, procnet
from .connection import detect_connection
from .history import save_history, show_history
from .modes import GamingMode, SurfingMode, TrafficMode

patch.install()

console = Console()


def _run_json(no_save):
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
        **conn.history_fields(),
    }
    if not no_save:
        save_history(result)
    print(json.dumps(result, indent=2))


def main():
    parser = argparse.ArgumentParser(
        prog="tracetrk",
        description="Live terminal GUI internet speed test.",
        epilog=(
            "traffic mode: run `tracetrk traffic` with no --program and it re-scans your machine's "
            "live active connections at that exact moment, then opens an arrow-key/space checkbox "
            "menu of every process currently connected to something (Discord, Steam, a browser, a "
            "torrent client, ...). Nothing is cached or preset — close and reopen an app between runs "
            "and the menu reflects that. Selected programs are then probed on an interval and shown "
            "with live latency and packet loss."
        ),
    )
    parser.add_argument("mode", nargs="?", choices=["surfing", "gaming", "traffic", "help"], default="surfing",
                        help="surfing = one-off download/upload/ping test (default). "
                             "gaming = continuous ping/jitter/packet-loss monitor. "
                             "traffic = live delay/loss for your chosen programs' real connections "
                             "(see below). help = show this message.")
    parser.add_argument("--history", action="store_true", help="show saved results instead of running a test")
    parser.add_argument("--no-save", action="store_true", help="don't save this run to history")
    parser.add_argument("--json", action="store_true", help="surfing mode: print raw JSON instead of the GUI")
    parser.add_argument("--target", default="1.1.1.1", help="gaming mode: host to probe (default 1.1.1.1)")
    parser.add_argument("--port", type=int, default=443, help="gaming mode: TCP port to probe (default 443)")
    parser.add_argument("--interval", type=float, default=1.0, help="gaming mode: seconds between probes")
    parser.add_argument("--program", action="append", metavar="NAME",
                        help="traffic mode: process name to watch, e.g. steam (repeatable, or comma-separated). "
                             "omit to pick interactively from currently-connected programs")
    parser.add_argument("--list-programs", action="store_true",
                        help="traffic mode: list processes with active connections, then exit")
    args = parser.parse_args()

    if args.mode == "help":
        parser.print_help()
        return

    if args.history:
        show_history(console)
        return

    if args.mode == "gaming":
        try:
            GamingMode(console, target=args.target, port=args.port, interval=args.interval,
                       save=not args.no_save).run()
        except socket.gaierror as e:
            console.print(f"[red]could not resolve target:[/] {e}")
            sys.exit(1)
        return

    if args.mode == "traffic":
        if args.list_programs:
            names = procnet.running_programs()
            if names:
                console.print("[bold]processes with active connections:[/]")
                for name in names:
                    console.print(f"  {name}")
            else:
                console.print("[dim]no active connections found[/]")
            return

        programs = [name.strip() for group in (args.program or []) for name in group.split(",") if name.strip()]
        if not programs:
            available = procnet.running_programs()
            if not available:
                console.print("[red]no active connections found to pick from — is anything running?[/]")
                sys.exit(1)
            programs = picker.pick_programs(available)
            if not programs:
                console.print("[dim]cancelled[/]")
                return
        TrafficMode(console, programs, save=not args.no_save).run()
        return

    if args.json:
        try:
            _run_json(args.no_save)
        except KeyboardInterrupt:
            console.print("\n[dim]cancelled[/]")
            sys.exit(1)
        except speedtest.SpeedtestException as e:
            console.print(f"[red]speedtest error:[/] {e}")
            sys.exit(1)
        return

    try:
        SurfingMode(console, save=not args.no_save).run()
    except KeyboardInterrupt:
        console.print("\n[dim]cancelled[/]")
        sys.exit(1)
    except speedtest.SpeedtestException as e:
        console.print(f"[red]speedtest error:[/] {e}")
        sys.exit(1)
