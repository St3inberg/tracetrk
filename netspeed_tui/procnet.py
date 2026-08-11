"""Enumerate this user's active network connections and the process each
belongs to, by reading /proc directly — no root and no packet capture needed."""
import ipaddress
import os
import socket
from dataclasses import dataclass
from pathlib import Path

_PROC_NET_FILES = {
    ("tcp", socket.AF_INET): "/proc/net/tcp",
    ("tcp", socket.AF_INET6): "/proc/net/tcp6",
    ("udp", socket.AF_INET): "/proc/net/udp",
    ("udp", socket.AF_INET6): "/proc/net/udp6",
}

_TCP_ESTABLISHED = "01"


@dataclass
class Connection:
    proto: str
    remote_ip: str
    remote_port: int
    pid: int
    process: str


def _parse_addr(hexaddr, family):
    ip_hex, port_hex = hexaddr.split(":")
    data = bytes.fromhex(ip_hex)
    if family == socket.AF_INET:
        ip = socket.inet_ntoa(data[::-1])
    else:
        groups = [data[i:i + 4][::-1] for i in range(0, 16, 4)]
        ip = socket.inet_ntop(socket.AF_INET6, b"".join(groups))
    return ip, int(port_hex, 16)


def _read_proc_net(proto, family):
    try:
        lines = Path(_PROC_NET_FILES[(proto, family)]).read_text().splitlines()[1:]
    except OSError:
        return []
    rows = []
    for line in lines:
        fields = line.split()
        if len(fields) < 10:
            continue
        _, remote, state, inode = fields[1], fields[2], fields[3], fields[9]
        if proto == "tcp" and state != _TCP_ESTABLISHED:
            continue
        remote_ip, remote_port = _parse_addr(remote, family)
        if remote_port == 0 or ipaddress.ip_address(remote_ip).is_loopback:
            # Loopback is local IPC, not network traffic — and a fresh probe
            # would hit the ephemeral peer port, not a real listener anyway.
            continue
        rows.append((inode, remote_ip, remote_port, proto))
    return rows


def _inode_to_pid():
    mapping = {}
    for pid_dir in Path("/proc").iterdir():
        if not pid_dir.name.isdigit():
            continue
        try:
            for fd in (pid_dir / "fd").iterdir():
                try:
                    target = os.readlink(fd)
                except OSError:
                    continue
                if target.startswith("socket:["):
                    mapping[target[8:-1]] = int(pid_dir.name)
        except OSError:
            continue
    return mapping


def _process_name(pid):
    try:
        return Path(f"/proc/{pid}/comm").read_text().strip()
    except OSError:
        return "?"


def active_connections():
    """Every established TCP connection and in-use UDP socket, mapped to its owning process."""
    rows = []
    for proto in ("tcp", "udp"):
        for family in (socket.AF_INET, socket.AF_INET6):
            rows.extend(_read_proc_net(proto, family))

    inode_pid = _inode_to_pid()
    name_cache = {}
    conns = []
    for inode, ip, port, proto in rows:
        pid = inode_pid.get(inode)
        if pid is None:
            continue
        if pid not in name_cache:
            name_cache[pid] = _process_name(pid)
        conns.append(Connection(proto=proto, remote_ip=ip, remote_port=port, pid=pid, process=name_cache[pid]))
    return conns


def connections_matching(programs):
    """Active connections whose process name contains any of the given (case-insensitive) substrings."""
    needles = [p.lower() for p in programs]
    return [c for c in active_connections() if any(n in c.process.lower() for n in needles)]


def running_programs():
    """Distinct process names that currently have at least one active connection."""
    return sorted({c.process for c in active_connections()})
