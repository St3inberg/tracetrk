"""Background hostname + geolocation lookups for remote endpoints.

Reverse DNS is fully offline. Geolocation calls the free ip-api.com batch
endpoint (no key required) — remote IPs your traffic is already talking to
get sent there to resolve city/country/ISP. Everything is cached to disk so
repeat CDN/game-server IPs resolve instantly on future runs, and lookups run
on a background thread so the live view never blocks on them.
"""
import ipaddress
import json
import socket
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

CACHE_FILE = Path.home() / ".local" / "share" / "tracetrk" / "lookup_cache.json"
CACHE_TTL = 7 * 24 * 3600
GEO_BATCH_URL = "http://ip-api.com/batch?fields=status,countryCode,city,isp,org,query"
GEO_BATCH_SIZE = 100
DNS_TIMEOUT = 1.5

_lock = threading.Lock()
_cache = {}
_inflight = set()


def _load_cache():
    global _cache
    try:
        _cache = json.loads(CACHE_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        _cache = {}


def _save_cache():
    try:
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        CACHE_FILE.write_text(json.dumps(_cache))
    except OSError:
        pass


_load_cache()


def get(ip):
    """Cached {"hostname", "city", "country", "org"} for ip, or None if not resolved yet."""
    with _lock:
        entry = _cache.get(ip)
    return entry if entry and time.time() - entry.get("ts", 0) < CACHE_TTL else None


def _reverse_dns(ip):
    result = {"value": None}

    def work():
        try:
            result["value"] = socket.gethostbyaddr(ip)[0]
        except (socket.herror, socket.gaierror, OSError):
            pass

    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(DNS_TIMEOUT)
    return result["value"]


def _geolocate_batch(ips):
    if not ips:
        return {}
    body = json.dumps(ips).encode()
    req = urllib.request.Request(GEO_BATCH_URL, data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            results = json.loads(resp.read())
    except (urllib.error.URLError, OSError, json.JSONDecodeError, ValueError):
        return {}
    out = {}
    for r in results:
        ip = r.get("query")
        if not ip:
            continue
        if r.get("status") == "success":
            out[ip] = {"city": r.get("city") or None, "country": r.get("countryCode") or None,
                       "org": r.get("isp") or r.get("org") or None}
        else:
            out[ip] = {"city": None, "country": None, "org": None}
    return out


def _worker(ips):
    geo = _geolocate_batch(ips[:GEO_BATCH_SIZE])
    now = time.time()
    for ip in ips:
        entry = geo.get(ip, {"city": None, "country": None, "org": None})
        entry["hostname"] = _reverse_dns(ip)
        entry["ts"] = now
        with _lock:
            _cache[ip] = entry
            _inflight.discard(ip)
    _save_cache()


def resolve(ips):
    """Kick off a background lookup for any of these IPs not already cached or in flight."""
    pending = []
    now = time.time()
    with _lock:
        for ip in ips:
            entry = _cache.get(ip)
            if entry and now - entry.get("ts", 0) < CACHE_TTL:
                continue
            if ip in _inflight:
                continue
            try:
                if ipaddress.ip_address(ip).is_private:
                    _cache[ip] = {"hostname": None, "city": None, "country": None, "org": "LAN", "ts": now}
                    continue
            except ValueError:
                continue
            _inflight.add(ip)
            pending.append(ip)
    if pending:
        threading.Thread(target=_worker, args=(pending,), daemon=True).start()
