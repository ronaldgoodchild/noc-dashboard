"""Where the network connects to: outside addresses from the router, and the country each one is in.

The country comes from a list on this machine (DB-IP "IP to Country Lite", CC BY 4.0), so no address is
sent to a look-up service. Connections are kept in memory only, for one day.
"""
import bisect
import csv
import gzip
import io
import ipaddress
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from array import array
from collections import Counter
from datetime import date, timedelta

LIST_URL = "https://download.db-ip.com/free/dbip-country-lite-{}.csv.gz"
MAX_LIST = 40 * 1024 * 1024         # bytes, packed; the real one is about 5 MB
KEEP = 86400                        # seconds a connection stays on the map
MAX_KEPT = 20000
VPN_PORTS = {3478, 9993, 41641}     # speed and address checks of Tailscale, ZeroTier and calls, not places people visit
EVERYWHERE = {"1.1.1.1", "1.0.0.1"}     # Cloudflare DNS: listed in Australia, answers from the nearest city
QUIET = 600                         # the same connection after this silence counts as a new one


class CountryList:
    """Finds the country of an address in the DB-IP list. Two sorted tables: IPv4, and the top half of IPv6."""

    def __init__(self, path):
        self.path = path            # a function: the data folder can change in tests and in the desktop program
        self._tables, self._stamp, self._lock = {}, None, threading.Lock()

    @staticmethod
    def parse(packed):
        tables = {4: (array("Q"), []), 6: (array("Q"), [])}
        ends = {4: 0, 6: 0}
        with gzip.open(io.BytesIO(packed), "rt", encoding="ascii", newline="") as f:
            for row in csv.reader(f):
                if len(row) < 3 or not re.fullmatch(r"[A-Z]{2}", row[2]):
                    raise ValueError("This is not a DB-IP country list")
                version = 6 if ":" in row[0] else 4
                first, last = (_number(x, version) for x in row[:2])
                starts, codes = tables[version]
                if starts and first > ends[version] and codes[-1] != "ZZ":
                    starts.append(ends[version])        # a hole in the list belongs to nobody
                    codes.append("ZZ")
                if not codes or codes[-1] != row[2]:
                    starts.append(first)
                    codes.append(row[2])
                ends[version] = last + 1
        for version, (starts, codes) in tables.items():
            if not starts or any(a > b for a, b in zip(starts, starts[1:])):
                raise ValueError("The country list is empty or damaged")
            if ends[version] < 2 ** 64:
                starts.append(ends[version])
                codes.append("ZZ")
        return tables

    def _load(self):
        try:
            stamp = os.stat(self.path()).st_mtime_ns
        except OSError:
            stamp = None
        with self._lock:
            if stamp != self._stamp:
                self._stamp, self._tables = stamp, {}
                if stamp is not None:
                    try:
                        with open(self.path(), "rb") as f:
                            self._tables = self.parse(f.read())
                    except (OSError, ValueError, EOFError):
                        self._tables = {}
            return self._tables

    def date(self):
        """The day the list was saved here, or None without a (good) list."""
        return date.fromtimestamp(self._stamp / 1e9).isoformat() if self._load() else None

    def find(self, ip):
        """Two-letter country code, "" when the list does not know."""
        tables = self._load()
        if not tables:
            return ""
        version = 6 if ":" in ip else 4
        starts, codes = tables[version]
        at = bisect.bisect_right(starts, _number(ip, version)) - 1
        return codes[at] if at >= 0 and codes[at] != "ZZ" else ""

    def download(self, opener=urllib.request.urlopen, today=None):
        """Get this month's list (or last month's, on the first days). Only after the administrator asked for it."""
        today = today or date.today()
        months = [today, today.replace(day=1) - timedelta(days=1)]
        for n, month in enumerate(months):
            request = urllib.request.Request(LIST_URL.format(f"{month:%Y-%m}"), headers={"User-Agent": "NOC-Dashboard"})
            try:
                with opener(request, timeout=60) as r:
                    packed = r.read(MAX_LIST + 1)
                break
            except urllib.error.HTTPError as e:
                if e.code != 404 or n:
                    raise ValueError(f"db-ip.com answered with error {e.code}") from None
        if len(packed) > MAX_LIST:
            raise ValueError("The country list is much bigger than expected; not saved")
        try:
            self.parse(packed)
        except (OSError, EOFError, UnicodeDecodeError):
            raise ValueError("The country list is damaged; not saved") from None
        tmp = self.path() + ".tmp"
        with open(tmp, "wb") as f:
            f.write(packed)
        os.replace(tmp, self.path())


def _number(ip, version):
    raw = socket.inet_pton(socket.AF_INET6 if version == 6 else socket.AF_INET, ip)
    return int.from_bytes(raw[:8], "big")


# ─── Connections of the router ───────────────────────────────────────────────

def _outside(ip):
    return ip.is_global and not ip.is_multicast


def parse_connections(lines):
    """Lines of /proc/net/nf_conntrack as [(device, outside address, port, came from outside)].

    A line holds the connection twice: as it was started, and as the answer comes back:
      ipv4 2 tcp 6 431999 ESTABLISHED src=192.168.1.5 dst=203.0.113.9 sport=5000 dport=443 src=203.0.113.9 dst=...
    """
    found, six = [], []
    for line in lines:
        src, dst = re.findall(r"\bsrc=(\S+)", line), re.findall(r"\bdst=(\S+)", line)
        port = re.search(r"\bdport=(\d+)", line)
        try:
            a, b = ipaddress.ip_address(src[0]), ipaddress.ip_address(dst[0])
            back = ipaddress.ip_address(src[1]) if len(src) > 1 else None
        except (ValueError, IndexError):
            continue
        port = int(port[1]) if port else 0
        if a.version == 6:
            if _outside(a) and _outside(b):
                six.append((a, b, port))
        elif a.is_private and _outside(b):
            found.append((str(a), str(b), port, False))
        # A port that is open to the internet: the router hands it to a device, so another address answers.
        # The router's own tries to reach a private address (Tailscale does that) are answered by that address itself.
        elif _outside(a) and back and back.is_private and back != b:
            found.append((str(back), str(a), port, True))
    if six:
        # Every device has a public IPv6 address: the network most connections start from is home
        block = lambda ip: int(ip) >> 72                    # noqa: E731  (a /56)
        home = Counter(block(a) for a, _b, _p in six).most_common(1)[0][0]
        for a, b, port in six:
            if (block(a) == home) != (block(b) == home):
                found.append((str(a), str(b), port, False) if block(a) == home else (str(b), str(a), port, True))
    return found


class Places:
    """The connections of the last day."""

    def __init__(self, countries):
        self.countries = countries
        self.kept = {}              # (device, outside address) -> {"port", "in", "began", "last"}

    def add(self, connections, now=None):
        now = time.time() if now is None else now
        for device, outside, port, inward in connections:
            old = self.kept.get((device, outside))
            began = old["began"] if old and now - old["last"] < QUIET else now
            self.kept[(device, outside)] = {"port": port, "in": inward, "began": began, "last": now}
        self.kept = {k: v for k, v in self.kept.items() if now - v["last"] < KEEP}
        if len(self.kept) > MAX_KEPT:
            newest = sorted(self.kept.items(), key=lambda x: -x[1]["last"])[:MAX_KEPT]
            self.kept = dict(newest)

    def view(self, sites=None, limit=300):
        sites, by_country, rows = sites or {}, {False: {}, True: {}}, []
        for (device, outside), c in self.kept.items():
            code = "" if outside in EVERYWHERE else self.countries.find(outside)
            vpn = c["port"] in VPN_PORTS
            rows.append({"device": device, "ip": outside, "site": sites.get(outside, ""), "country": code,
                         "port": c["port"], "in": c["in"], "vpn": vpn, "began": int(c["began"]), "last": int(c["last"])})
            for places in ([by_country[True]] + ([] if vpn else [by_country[False]])) if code else []:
                p = places.setdefault(code, {"country": code, "addresses": set(), "devices": set(), "began": 0, "last": 0})
                p["addresses"].add(outside)
                p["devices"].add(device)
                p["began"], p["last"] = max(p["began"], int(c["began"])), max(p["last"], int(c["last"]))
        every, browsing = (sorted(({**p, "addresses": len(p["addresses"]), "devices": len(p["devices"])} for p in x.values()),
                                  key=lambda p: -p["began"]) for x in (by_country[True], by_country[False]))
        return {"list": self.countries.date(), "total": len(rows),
                "unknown": len({r["ip"] for r in rows if not r["country"]}),
                "places": every, "browsing": browsing,
                "recent": sorted(rows, key=lambda r: -r["began"])[:limit]}


def parse_route(output):
    """The addresses in the output of traceroute or tracert, in order."""
    hops = []
    for line in output.splitlines():
        if not re.match(r"\s*\d+\s", line):
            continue
        ip = re.search(r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.])|(?<![\w:.])[0-9a-fA-F]{1,4}:[0-9a-fA-F:]*:[0-9a-fA-F]*", line)
        try:
            hops.append(str(ipaddress.ip_address(ip[0])) if ip else "")
        except ValueError:
            hops.append("")
    return hops
