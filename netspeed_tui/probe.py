"""Lightweight reachability probes shared by the live-monitoring modes."""
import re
import shutil
import socket
import subprocess
import time

_PING_BIN = shutil.which("ping")
_PING_TIME_RE = re.compile(r"time[=<]([\d.]+) ?ms")


def tcp_ping(host, port, timeout=1.0):
    start = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            pass
        return True, (time.perf_counter() - start) * 1000
    except OSError:
        return False, None


def icmp_ping(host, timeout=1.0):
    """Round-trip time via the system `ping` binary — works without root on Linux,
    unlike a raw ICMP socket. Used for UDP endpoints, where connect() can't confirm
    the remote is actually reachable."""
    if not _PING_BIN:
        return False, None
    try:
        out = subprocess.run(
            [_PING_BIN, "-c", "1", "-W", str(max(1, int(timeout))), host],
            capture_output=True, text=True, timeout=timeout + 1,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return False, None
    m = _PING_TIME_RE.search(out)
    return (True, float(m.group(1))) if m else (False, None)


def ping_rating(ms):
    if ms <= 30:
        return "Great", "green"
    if ms <= 60:
        return "Good", "green"
    if ms <= 100:
        return "Playable", "yellow"
    return "Laggy", "red"
