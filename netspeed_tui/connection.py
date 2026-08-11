"""Network connection detection: WiFi / Ethernet, with optional USB uplink.

Connection is a small class hierarchy instead of an if/else ladder: each
subclass knows how to probe its own link details and render its own summary.
"""
import re
import subprocess
from abc import ABC, abstractmethod
from pathlib import Path

from rich.text import Text


def _run(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=2).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def default_interface():
    out = _run(["ip", "route", "get", "1.1.1.1"])
    m = re.search(r"\bdev (\S+)", out)
    return m.group(1) if m else None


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


class Connection(ABC):
    """Base class for a detected network connection."""

    type_name = "Unknown"

    def __init__(self, iface):
        self.iface = iface
        self.via_usb = False
        self.usb_label = None

    @abstractmethod
    def probe(self):
        """Fill in connection-specific fields by querying the OS."""

    @abstractmethod
    def summary_text(self) -> Text:
        """Return the one-line Rich summary shown in the connection panel."""

    def history_fields(self):
        return {"connection": self.type_name, "iface": self.iface, "via_usb": self.via_usb}

    def _usb_part(self):
        return Text(f"  · {self.usb_label or 'USB'}", style="yellow") if self.via_usb else None


class WifiConnection(Connection):
    type_name = "WiFi"

    def probe(self):
        out = _run(["iw", "dev", self.iface, "link"])
        ssid = re.search(r"SSID: (.+)", out)
        signal = re.search(r"signal: (-?\d+) dBm", out)
        freq = re.search(r"freq: ([\d.]+)", out)
        bitrate = re.search(r"rx bitrate: ([\d.]+) MBit/s", out)
        self.ssid = ssid.group(1).strip() if ssid else None
        self.signal_dbm = int(signal.group(1)) if signal else None
        self.band = ("5/6 GHz" if float(freq.group(1)) > 3000 else "2.4 GHz") if freq else None
        self.link_mbps = float(bitrate.group(1)) if bitrate else None

    def summary_text(self):
        parts = [Text(self.type_name, style="bold cyan"), Text(f" ({self.iface})", style="dim")]
        if self.ssid:
            parts.append(Text(f"  {self.ssid}", style="white"))
        if self.signal_dbm is not None:
            label, color = signal_quality(self.signal_dbm)
            parts.append(Text(f"  {self.signal_dbm} dBm ({label})", style=color))
        if self.band:
            parts.append(Text(f"  {self.band}", style="dim"))
        if self.link_mbps:
            parts.append(Text(f"  link {self.link_mbps:.0f} Mbps", style="dim"))
        usb = self._usb_part()
        if usb:
            parts.append(usb)
        return sum(parts, Text(""))


class EthernetConnection(Connection):
    type_name = "Ethernet"

    def probe(self):
        out = _run(["ethtool", self.iface])
        speed = re.search(r"Speed: (\d+)Mb/s", out)
        duplex = re.search(r"Duplex: (\w+)", out)
        link = re.search(r"Link detected: (yes|no)", out)
        self.link_mbps = int(speed.group(1)) if speed else None
        self.duplex = duplex.group(1) if duplex else None
        self.link_up = (link.group(1) == "yes") if link else None

    def summary_text(self):
        parts = [Text(self.type_name, style="bold cyan"), Text(f" ({self.iface})", style="dim")]
        if self.link_up is False:
            parts.append(Text("  link down", style="red"))
        elif self.link_mbps:
            parts.append(Text(f"  {self.link_mbps} Mbps", style="dim"))
        if self.duplex and self.duplex != "Unknown!":
            parts.append(Text(f" / {self.duplex} duplex", style="dim"))
        usb = self._usb_part()
        if usb:
            parts.append(usb)
        return sum(parts, Text(""))


class UnknownConnection(Connection):
    type_name = None

    def probe(self):
        pass

    def summary_text(self):
        return Text("connection: unknown", style="dim")

    def history_fields(self):
        return {"connection": None, "iface": None, "via_usb": False}


def detect_connection():
    iface = default_interface()
    if not iface:
        return UnknownConnection(None)

    is_wifi = Path(f"/sys/class/net/{iface}/wireless").exists()
    conn = WifiConnection(iface) if is_wifi else EthernetConnection(iface)
    conn.probe()

    device_link = Path(f"/sys/class/net/{iface}/device")
    device_real = None
    if device_link.is_symlink():
        try:
            device_real = device_link.resolve()
        except OSError:
            device_real = None

    conn.via_usb = bool(device_real and "/usb" in str(device_real))
    if conn.via_usb:
        conn.usb_label = classify_usb_speed(usb_link_speed(device_real))

    return conn
